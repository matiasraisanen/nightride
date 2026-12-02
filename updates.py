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
import time
import urllib.parse

import urllib3

# Help > Check for updates: asks GitHub for the newest release. Drafts and pre-releases don't count.
# The stand-alone builds can also download and install it, when the user chooses Update.
# This page redirects to the newest release's page, which has the version in its address. It is
# asked instead of GitHub's API, which allows only 60 requests an hour from one address.
LATEST_URL = "https://github.com/matiasraisanen/nightride/releases/latest"
RELEASE_PAGE_PREFIX = "https://github.com/matiasraisanen/nightride/releases/tag/"
# The API is asked only for a newer release's files, by a build that can install them
API_RELEASE_URL = "https://api.github.com/repos/matiasraisanen/nightride/releases/tags/"
# Downloads are taken only from the project's own releases
DOWNLOAD_PREFIX = "https://github.com/matiasraisanen/nightride/releases/download/"
TIMEOUT_SECONDS = 10
# A download that sends nothing for this many seconds has failed
DOWNLOAD_READ_SECONDS = 30
# The builds are tens of MB. Anything far bigger isn't one.
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
# The release's file for each kind of stand-alone build
DOWNLOADS = {"linux": "nightride-linux-x86_64", "windows": "nightride-setup.exe"}
# Where the Windows installer is downloaded to, in the temp folder
INSTALLER_FOLDER = "nightride-update"
# The new Linux program is downloaded next to the old one under this name, plus some random letters
PARTIAL_PREFIX = ".nightride-update-"
# Downloads older than this are leftovers. A newer one may belong to another running player.
LEFTOVER_SECONDS = 60 * 60


# An IPv4 or IPv6 address in GitHub's message
ADDRESS = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Fa-f:])")


class UpdateError(Exception):
    # Why checking or updating didn't work, in words for the dialog
    pass


class UpdateCheckError(UpdateError):
    # detail is for the log: what GitHub answered, when it did
    def __init__(self, message, detail=None):
        super().__init__(message)
        self.detail = detail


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


def answer_detail(response):
    # GitHub's answer in one line for the log: the status, its message and the request limit
    try:
        message = json.loads(response.data)["message"]
    except (ValueError, KeyError, TypeError):
        message = response.data.decode("utf-8", "replace").strip()
        # A whole web page says nothing in a log
        if message.startswith("<"):
            message = ""
    message = " ".join(str(message).split())[:300]
    # GitHub names the user's address when the request limit is used up. Logs get shared.
    message = ADDRESS.sub("[address]", message)
    detail = f"HTTP {response.status}: {message}" if message else f"HTTP {response.status}"
    limit, left = response.headers.get("x-ratelimit-limit"), response.headers.get("x-ratelimit-remaining")
    if limit and left:
        detail += f" [{left} of {limit} requests left]"
    return detail


def ask_github(url, current_version, accept):
    # One request to GitHub, without following redirects. Raises UpdateCheckError if it isn't answered.
    http = urllib3.PoolManager(timeout=urllib3.Timeout(TIMEOUT_SECONDS), retries=False)
    try:
        return http.request(
            "GET",
            url,
            # GitHub wants a User-Agent naming the program
            headers={"Accept": accept, "User-Agent": f"nightride/{current_version}"},
            redirect=False,
        )
    except urllib3.exceptions.HTTPError as e:
        raise UpdateCheckError("Could not reach GitHub") from e


def latest_release(current_version):
    # Returns (version, address of the release's page, its tag) of the newest release on GitHub.
    # Raises UpdateCheckError if it can't be found out.
    response = ask_github(LATEST_URL, current_version, "text/html")
    if response.status >= 400:
        raise UpdateCheckError(f"GitHub answered with error {response.status}", answer_detail(response))
    url = response.headers.get("location") if 300 <= response.status < 400 else None
    if not url:
        raise UpdateCheckError("GitHub's answer didn't make sense", answer_detail(response))
    url = urllib.parse.urljoin(LATEST_URL, url)
    if not url.startswith(RELEASE_PAGE_PREFIX):
        # Without releases, GitHub redirects to the empty list of them
        if url.rstrip("/") == LATEST_URL.rsplit("/", 1)[0]:
            raise UpdateCheckError("GitHub has no releases yet")
        # The page is opened in the browser, so only the project's own
        raise UpdateCheckError("GitHub's answer didn't make sense", f"HTTP {response.status} to {url[:200]}")
    tag = urllib.parse.unquote(url[len(RELEASE_PAGE_PREFIX):])
    if parse_version(tag) is None:
        raise UpdateCheckError(f"The newest release, {tag[:40]}, has no version number")
    return tag.lstrip("v"), url, tag


def fetch_downloads(tag, current_version):
    # Asks GitHub's API for the files of the release with this tag. Returns what release_downloads
    # does. Raises UpdateCheckError if it can't be found out.
    url = API_RELEASE_URL + urllib.parse.quote(tag, safe="")
    response = ask_github(url, current_version, "application/vnd.github+json")
    if response.status != 200:
        raise UpdateCheckError(f"GitHub answered with error {response.status}", answer_detail(response))
    try:
        release = json.loads(response.data)
    except ValueError as e:
        raise UpdateCheckError("GitHub's answer didn't make sense") from e
    return release_downloads(release)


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
    # Stops with UpdateCancelled at the next piece after cancelled() turns true. The result must
    # have the size and checksum GitHub listed, or UpdateError is raised.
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
        # The cause is for the log
        raise UpdateError("Download corrupted. Try again.") from ValueError(
            f"got {done} bytes with SHA-256 {checksum.hexdigest()}, "
            f"expected {item['size']} bytes with SHA-256 {item['sha256']}"
        )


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


def download_linux(item, version, current_version, progress, cancelled):
    # Downloads the new program next to the running one, checks it, and returns where it is.
    # The running program's file is not touched: replace_program() does that, once the player has
    # shut down. Raises UpdateError, and then nothing is left behind.
    program = program_path()
    folder = os.path.dirname(program)
    try:
        if not os.access(folder, os.W_OK):
            raise PermissionError(f"{folder} is not writable")
        # In the same folder, so the swap is one step that can't stop halfway
        handle, new = tempfile.mkstemp(prefix=PARTIAL_PREFIX, dir=folder)
    except OSError as e:
        raise UpdateError("Can't write to the program's folder") from e
    try:
        try:
            with os.fdopen(handle, "wb") as file:
                download(item, file, current_version, progress, cancelled)
                # On the disk before it can replace the program that works
                file.flush()
                os.fsync(file.fileno())
            os.chmod(new, stat.S_IMODE(os.stat(program).st_mode) | stat.S_IXUSR)
        except OSError as e:
            raise UpdateError("Could not save the download") from e
        check_runs(new, version)
        if cancelled():
            raise UpdateCancelled("Cancelled")
    except BaseException:
        remove_file(new)
        raise
    return new


def remove_file(path):
    # Removes a download that won't be used. If it can't be, clean_up() tries again at a later start.
    try:
        os.unlink(path)
    except OSError:
        pass


def check_runs(program, version):
    # A build made for a newer Linux than this one doesn't start. Found out before it replaces the
    # one that works. It must also say it is the version the release says it is.
    try:
        result = subprocess.run(
            [program, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=own_environment(),
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise UpdateError(f"Version {version} doesn't run on this computer") from e
    output = result.stdout.decode(errors="replace").strip()
    if result.returncode != 0:
        errors = result.stderr.decode(errors="replace").strip()[-500:]
        raise UpdateError(f"Version {version} doesn't run on this computer") from RuntimeError(
            f"--version ended with {result.returncode}: {errors!r}"
        )
    said = parse_version(output.split()[-1]) if output else None
    if said != parse_version(version):
        raise UpdateError(f"The download isn't version {version}") from ValueError(f"--version said {output[-200:]!r}")


def replace_program(new):
    # Puts the downloaded program in place of this one. Call it after the interface and the audio
    # have shut down: a running stand-alone build still reads parts of itself from its file.
    os.replace(new, program_path())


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
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "wb") as file:
                download(item, file, current_version, progress, cancelled)
        except OSError as e:
            raise UpdateError("Could not save the download") from e
    except BaseException:
        remove_file(path)
        raise
    return path


def run_installer(path, relaunch=True):
    # Starts the Windows installer on its own. It shows its progress and skips the wizard's
    # questions, installs where the player is installed now, and starts the player again. It can
    # still show an error, or Windows' administrator prompt if the player is installed for all
    # users. Without relaunch, the player stays closed. Call it last: it can't replace the files
    # of a player that is still running.
    subprocess.Popen(
        # The installer must not also start the player again by itself, if it finds it still closing
        [path, "/SILENT", "/NORESTART", "/NORESTARTAPPLICATIONS"] + (["/RELAUNCH=1"] if relaunch else []),
        # So the player it starts is a new program, not a part of this one
        env=own_environment(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
    )


def clean_up():
    # Removes what earlier updates left behind: the Windows installer, used or not, and Linux
    # downloads that were never put in place. Called at startup. Never raises: the player starts
    # fine with leftovers, and the next start tries again.
    try:
        kind = install_kind()
        if kind == "windows":
            # Fails while the installer is still running
            shutil.rmtree(installer_folder(), ignore_errors=True)
        elif kind == "linux":
            pattern = os.path.join(glob.escape(os.path.dirname(program_path())), PARTIAL_PREFIX + "*")
            for path in glob.glob(pattern):
                try:
                    if time.time() - os.stat(path).st_mtime > LEFTOVER_SECONDS:
                        os.unlink(path)
                except OSError:
                    pass
    except Exception:
        pass
