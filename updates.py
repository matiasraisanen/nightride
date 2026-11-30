import json
import re

import urllib3

# Help > Check for updates: asks GitHub for the newest release. Drafts and pre-releases don't count.
RELEASES_URL = "https://api.github.com/repos/matiasraisanen/nightride/releases/latest"
TIMEOUT_SECONDS = 10


class UpdateCheckError(Exception):
    # Why the check didn't work, in words for the dialog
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
    # Returns (version, address of the release's page) of the newest release on GitHub.
    # Raises UpdateCheckError if it can't be found out.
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
    return tag.lstrip("v"), url
