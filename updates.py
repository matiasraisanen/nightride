import glob
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

import urllib3

# Help > Check for updates: asks GitHub for the newest release. Drafts and pre-releases don't count.
# The stand-alone builds can also download and install it, when the user chooses Update.
RELEASES_URL = "https://api.github.com/repos/matiasraisanen/nightride/releases/latest"
# Downloads are taken only from the project's own releases
DOWNLOAD_PREFIX = "https://github.com/matiasraisanen/nightride/releases/download/"
TIMEOUT_SECONDS = 10
# No download answers slower than this between two pieces
DOWNLOAD_READ_SECONDS = 30
# The builds are 25 to 40 MB. Anything far bigger isn't one.
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
# The release's file for each kind of stand-alone build
DOWNLOADS = {"linux": "nightride-linux-x86_64", "windows": "nightride-setup.exe"}
# Where the Windows installer is downloaded to, in the temp folder
INSTALLER_FOLDER = "nightride-update"
# The new Linux program is downloaded next to the old one under this name, plus some random letters
PARTIAL_PREFIX = ".nightride-update-"


class UpdateError(Exception):
    # Why checking or updating didn't work, in words for the dialog
    pass


class UpdateCheckError(UpdateError):
    pass


class UpdateCancelled(UpdateError):
    # The user closed the dialog during the download
    pass


def parse_version(text):
    # "v2.1.0" or "2.1" => (2, 1, 0). None if text doesn't start with a version.
    match = re.match(r"v?(\d+(?:\.\d+)*)", text.strip())
    if not match:
        return None
    numbers = [int(n) for n in match.group(1).split(".")]
    # 2.1 is the same as 2.1.0
    return tuple(numbers + [0] * (3 - len(numbers)))


def is_newer(latest, current):
    latest, current = parse_version(latest), parse_version(current)
    return latest is not None and current is not None and latest > current


def latest_release(current_version):
    # Returns (version, address of the release's page, its downloads) of the newest release on
    # GitHub. Raises UpdateCheckError if it can't be found out.
    http = urllib3.PoolManager(timeout=urllib3.Timeout(TIMEOUT_SECONDS), retries=False)
    try:
        response = http.request(
            "GET",
            RELEASES_URL,
            # GitHub wants a User-Agent naming the program
            headers={"Accept": "application/vnd.github+json", "User-Agent": f"nightride/{current_version}"},
        )
    except urllib3.exceptions.HTTPError as e:
        raise UpdateCheckError("Could not reach GitHub") from e
    if response.status == 404:
        raise UpdateCheckError("GitHub has no releases yet")
    if response.status in (403, 429):
        # Without signing in, GitHub allows 60 requests an hour from one address
        raise UpdateCheckError("GitHub says to try again later")
    if response.status != 200:
        raise UpdateCheckError(f"GitHub answered with error {response.status}")
    try:
        release = json.loads(response.data)
        tag, url = release["tag_name"], release["html_url"]
    except (ValueError, KeyError, TypeError) as e:
        raise UpdateCheckError("GitHub's answer didn't make sense") from e
    if parse_version(tag) is None:
        raise UpdateCheckError(f"The newest release, {tag}, has no version number")
    # The page is opened in the browser, so only GitHub's own
    if not isinstance(url, str) or not url.startswith("https://github.com/"):
        raise UpdateCheckError("GitHub's answer didn't make sense")
    return tag.lstrip("v"), url, release_downloads(release)


def release_downloads(release):
    # The release's files that the player can install: name => address, size and SHA-256 checksum.
    # A file without all three, or from somewhere else, is left out.
    downloads = {}
    assets = release.get("assets") if isinstance(release, dict) else None
    for asset in assets if isinstance(assets, list) else []:
        try:
            name, url, digest, size = asset["name"], asset["browser_download_url"], asset["digest"], asset["size"]
        except (KeyError, TypeError):
            continue
        if (
            name in DOWNLOADS.values()
            and isinstance(url, str)
            and url.startswith(DOWNLOAD_PREFIX)
            and isinstance(digest, str)
            and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
            and isinstance(size, int)
            and not isinstance(size, bool)
            and 0 < size <= MAX_DOWNLOAD_BYTES
        ):
            downloads[name] = {"url": url, "sha256": digest.split(":")[1], "size": size}
    return downloads


def install_kind():
    # Which stand-alone build this is, "linux" or "windows". None if it's neither: run from source
    # or installed with uv, which update in their own ways.
    if not getattr(sys, "frozen", False):
        return None
    if sys.platform == "win32":
        # Only a copy put there by the installer can be updated by the installer
        uninstaller = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "unins000.exe")
        return "windows" if os.path.isfile(uninstaller) else None
    return "linux" if sys.platform.startswith("linux") else None


def find_download(downloads):
    # The download for this copy of the player, or None if it can't update itself
    return downloads.get(DOWNLOADS.get(install_kind()))


def download(item, file, current_version, progress, cancelled):
    # Writes the download to file, an open binary file. progress is called with the bytes so far.
    # Stops with UpdateCancelled soon after cancelled() turns true. The result must have the size
    # and checksum GitHub listed, or UpdateError is raised.
    http = urllib3.PoolManager(
        timeout=urllib3.Timeout(connect=TIMEOUT_SECONDS, read=DOWNLOAD_READ_SECONDS),
        # GitHub redirects downloads to its file servers
        retries=urllib3.Retry(total=None, connect=0, read=0, status=0, other=0, redirect=3),
    )
    checksum = hashlib.sha256()
    done = 0
    response = None
    try:
        response = http.request(
            "GET", item["url"], headers={"User-Agent": f"nightride/{current_version}"}, preload_content=False
        )
        if response.status != 200:
            raise UpdateError(f"GitHub answered with error {response.status}")
        for chunk in response.stream(64 * 1024):
            if cancelled():
                raise UpdateCancelled("Cancelled")
            done += len(chunk)
            if done > item["size"]:
                raise UpdateError("The download is bigger than it should be")
            file.write(chunk)
            checksum.update(chunk)
            progress(done)
    except urllib3.exceptions.HTTPError as e:
        raise UpdateError("The download failed") from e
    except OSError as e:
        raise UpdateError("Could not save the download") from e
    finally:
        if response is not None:
            response.release_conn()
        http.clear()
    if done != item["size"] or checksum.hexdigest() != item["sha256"]:
        raise UpdateError("The download is damaged")


def own_environment():
    # The environment for starting another copy of the program from a stand-alone build. The
    # build points the library path at its own unpacked files, which the other copy must not use.
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if original is not None:
            env["LD_LIBRARY_PATH"] = original
        # Tells PyInstaller's starter that this is a new program, not a part of the running one
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def program_path():
    # The file of the running Linux build, also when it was started through a link
    return os.path.realpath(sys.executable)


def install_linux(item, version, current_version, progress, cancelled):
    # Downloads the new program and puts it in place of the running one. The running one carries
    # on from memory until it is restarted. Raises UpdateError, and then nothing has changed.
    program = program_path()
    folder = os.path.dirname(program)
    if not os.access(folder, os.W_OK):
        raise UpdateError(f"Can't write to {folder}")
    try:
        # In the same folder, so the swap at the end is one step that can't stop halfway
        handle, new = tempfile.mkstemp(prefix=PARTIAL_PREFIX, dir=folder)
    except OSError as e:
        raise UpdateError(f"Can't write to {folder}") from e
    try:
        with os.fdopen(handle, "wb") as file:
            download(item, file, current_version, progress, cancelled)
        try:
            os.chmod(new, stat.S_IMODE(os.stat(program).st_mode) | stat.S_IXUSR)
        except OSError as e:
            raise UpdateError("Could not save the download") from e
        check_runs(new, version)
        if cancelled():
            raise UpdateCancelled("Cancelled")
        try:
            os.replace(new, program)
        except OSError as e:
            raise UpdateError(f"Could not replace {program}") from e
    except BaseException:
        try:
            os.unlink(new)
        except OSError:
            pass
        raise


def check_runs(program, version):
    # A build made for a newer Linux than this one doesn't start. Found out before it replaces the
    # one that works.
    try:
        result = subprocess.run(
            [program, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=own_environment(),
            timeout=60,
        )
        works = result.returncode == 0 and result.stdout.decode(errors="replace").split()[-1:] == [version]
    except (OSError, subprocess.SubprocessError):
        works = False
    if not works:
        raise UpdateError(f"Version {version} doesn't run on this computer")


def restart():
    # Replaces this program with a new start of it, with the same options. Call it last, after the
    # interface and the audio have shut down. Linux only.
    sys.stdout.flush()
    os.execve(sys.executable, [sys.executable] + sys.argv[1:], own_environment())


def installer_folder():
    return os.path.join(tempfile.gettempdir(), INSTALLER_FOLDER)


def download_installer(item, current_version, progress, cancelled):
    # Downloads the Windows installer and returns where it is. Raises UpdateError.
    folder = installer_folder()
    path = os.path.join(folder, DOWNLOADS["windows"])
    try:
        os.makedirs(folder, exist_ok=True)
        with open(path, "wb") as file:
            download(item, file, current_version, progress, cancelled)
    except OSError as e:
        raise UpdateError("Could not save the download") from e
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    return path


def run_installer(path):
    # Starts the Windows installer on its own. It shows its progress but asks nothing, installs
    # where the player is installed now, and starts the player again. Call it last: it can't
    # replace the files of a player that is still running.
    subprocess.Popen(
        [path, "/SILENT", "/NORESTART", "/RELAUNCH=1"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
    )


def clean_up():
    # Removes what earlier updates left behind: the Windows installer, and downloads that were cut
    # short by the player being closed. Called at startup. Never raises.
    try:
        kind = install_kind()
        if kind == "windows":
            # Fails while the installer is still running. The next start gets it.
            shutil.rmtree(installer_folder(), ignore_errors=True)
        elif kind == "linux":
            pattern = os.path.join(glob.escape(os.path.dirname(program_path())), PARTIAL_PREFIX + "*")
            for path in glob.glob(pattern):
                os.unlink(path)
    except OSError:
        pass
