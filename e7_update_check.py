"""Tell the player when GitHub has a newer release. Never downloads or installs anything.

check() asks GitHub's "latest release" API (drafts and prereleases excluded) at
most once every CHECK_INTERVAL and compares its tag with VERSION. Only the tag is used;
the release page link is built from its version number. Any
network or format problem is quiet: the caller gets status 'unreachable' and
shows nothing unless the player pressed "Check now".

check() takes the saved state and returns the new state; it never touches Tk
or files, so the GUI runs it on a worker thread and saves the state itself.
"""
from dataclasses import dataclass
import datetime
import email.utils
import http.client
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.request

from e7_links import release_url

API_URL = 'https://api.github.com/repos/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/releases/latest'
API_PREFIX = 'https://api.github.com/'
STATE_FILE = 'update-check.json'
DISABLE_VARIABLE = 'E7_NO_UPDATE_CHECK'
# Automatic checks: at most every 6 hours. 0.2.9 waited a day, so a release went
# unseen for up to a day by anyone who had opened the app that morning.
CHECK_INTERVAL = 6 * 3600
FAILURE_RETRY = 3600             # after a network error or an unexpected answer
MAX_BACKOFF = 24 * 3600          # longest wait a rate-limit answer can ask for
MIN_BACKOFF = 60
TIMEOUT = 5
MAX_BYTES = 256 * 1024           # a release answer is a few KB; anything bigger is refused
STARTUP_DELAY_MS = 5000
# While the app stays open it looks again every half hour; check() itself
# decides whether a request is due (CHECK_INTERVAL, or FAILURE_RETRY after an
# error), so most ticks never reach the network and a due one waits <= 30 min.
RECHECK_MS = 1800 * 1000
_TAG = re.compile(r'v(\d{1,4})\.(\d{1,4})\.(\d{1,4})', re.ASCII)
_VERSION = re.compile(r'(\d{1,4})\.(\d{1,4})\.(\d{1,4})(-rc\d{0,4})?', re.ASCII)


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict  # lower-case names
    body: bytes = b''


@dataclass(frozen=True)
class CheckResult:
    status: str          # 'newer', 'current', 'unreachable' or 'unsupported'
    latest: str = ''     # e.g. '0.2.9'
    url: str = ''        # release page to open in the browser
    skipped: bool = False  # the player chose "Skip this version" for latest
    installable: bool = False  # the release has a signed player zip (one-click update)


def parse_version(text):
    """'0.2.8' -> ((0, 2, 8), False); '0.2.9-rc1' -> ((0, 2, 9), True); otherwise None."""
    match = _VERSION.fullmatch((text or '').strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups()[:3]), bool(match.group(4))


def parse_tag(tag):
    """A release tag 'v0.2.9' -> (0, 2, 9); anything else -> None."""
    match = _TAG.fullmatch(tag) if isinstance(tag, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def version_text(numbers):
    return '.'.join(str(part) for part in numbers)


def disabled_by_environment(environ=None):
    value = (os.environ if environ is None else environ).get(DISABLE_VARIABLE, '').strip().lower()
    return value not in ('', '0', 'false', 'no', 'off')


def automatic_check_supported(current):
    """Automatic checks run only for released versions, not experimental -rc or unknown builds."""
    parsed = parse_version(current)
    return parsed is not None and not parsed[1]


def _timestamp(value):
    """A saved time in seconds; anything odd (text, NaN, a 400-digit number) becomes 0."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return 0.0
    try:
        value = float(value)
    except OverflowError:
        return 0.0
    return value if 0 <= value <= 1e11 else 0.0


def clean_state(state):
    """Keep only well-formed fields of a saved state; a damaged file becomes an empty state."""
    state = state if isinstance(state, dict) else {}
    cleaned = {'checked_at': _timestamp(state.get('checked_at')), 'retry_after': _timestamp(state.get('retry_after'))}
    if state.get('rate_limited') is True and cleaned['retry_after']:
        cleaned['rate_limited'] = True  # the wait came from GitHub, so Check now honours it too
    latest = state.get('latest')
    if isinstance(latest, str) and parse_tag('v' + latest):
        cleaned['latest'] = latest
        etag = state.get('etag')
        # ASCII only: http.client cannot send anything else, and a bad saved tag would fail every check.
        if isinstance(etag, str) and 0 < len(etag) <= 200 and etag.isascii() and etag.isprintable():
            cleaned['etag'] = etag
        if state.get('installable') is True:
            cleaned['installable'] = True
    skipped = state.get('skipped')
    if isinstance(skipped, str) and parse_tag('v' + skipped):
        cleaned['skipped'] = skipped
    return cleaned


def load_state(folder):
    if folder is None:
        return clean_state({})
    try:
        return clean_state(json.loads((Path(folder) / STATE_FILE).read_text(encoding='utf-8')))
    except (OSError, ValueError, RecursionError, OverflowError):
        return clean_state({})


def save_state(folder, state):
    """Atomic write; raises OSError. Without a data folder nothing is kept between starts."""
    if folder is None:
        return
    target = Path(folder) / STATE_FILE
    temp = target.with_name(f'{STATE_FILE}.{os.getpid()}.tmp')  # two open copies never share a temp file
    try:
        temp.write_text(json.dumps(clean_state(state), indent=2, sort_keys=True), encoding='utf-8')
        temp.replace(target)
    except OSError:
        temp.unlink(missing_ok=True)
        raise


class _ApiOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect (e.g. a renamed repository) only within the GitHub API over HTTPS."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith(API_PREFIX):
            return None  # urllib then reports the redirect as an HTTP error
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urllib_fetch(url, headers, timeout=TIMEOUT, max_bytes=MAX_BYTES):
    """GET url; an HTTP error status comes back as a Response, network errors raise OSError."""
    opener = urllib.request.build_opener(_ApiOnlyRedirects())
    request = urllib.request.Request(url, headers=headers, method='GET')
    try:
        with opener.open(request, timeout=timeout) as answer:
            return Response(answer.status, {k.lower(): v for k, v in answer.headers.items()},
                            answer.read(max_bytes + 1))
    except urllib.error.HTTPError as error:  # 304, 403, 404, 429... (urllib raises for these)
        try:
            return Response(error.code, {k.lower(): v for k, v in (error.headers or {}).items()})
        finally:
            error.close()


def _result(state, current):
    latest = state.get('latest')
    if not latest:
        return CheckResult('current')
    numbers, rc = parse_version(current)
    newer = parse_tag('v' + latest)
    # A final release is newer than an -rc of the same version.
    is_newer = newer > numbers or (rc and newer == numbers)
    # The link is built from the checked version number, never taken from the answer.
    return CheckResult('newer' if is_newer else 'current', latest, release_url(latest),
                       skipped=is_newer and state.get('skipped') == latest,
                       installable=is_newer and state.get('installable') is True)


def cached_result(current, state):
    """What the saved state already says, without any network request."""
    if parse_version(current) is None:
        return CheckResult('unsupported')
    return _result(clean_state(state), current)


def _backoff(headers, now):
    """Seconds to wait from a 403/429 answer's Retry-After or X-RateLimit-Reset, within limits."""
    def seconds(text):  # plain ASCII digits of a sane length only ('²'.isdigit() is True)
        return int(text) if text.isascii() and text.isdigit() and len(text) <= 12 else None

    wait = None
    retry = (headers.get('retry-after') or '').strip()
    if seconds(retry) is not None:
        wait = seconds(retry)
    elif retry:
        try:
            when = email.utils.parsedate_to_datetime(retry)
            if when.tzinfo is None:  # "-0000" or no zone: HTTP dates are UTC
                when = when.replace(tzinfo=datetime.timezone.utc)
            wait = when.timestamp() - now
        except (TypeError, ValueError, IndexError, OverflowError, OSError):
            wait = None
    reset = seconds((headers.get('x-ratelimit-reset') or '').strip())
    if wait is None and reset is not None and (headers.get('x-ratelimit-remaining') or '').strip() == '0':
        wait = reset - now
    if wait is None:
        wait = FAILURE_RETRY
    return min(max(wait, MIN_BACKOFF), MAX_BACKOFF)


def _has_signed_package(assets, version):
    """Both the player zip and its signature are attached (names only; the download checks the rest)."""
    names = ({asset.get('name') for asset in assets if isinstance(asset, dict) and isinstance(asset.get('name'), str)}
             if isinstance(assets, list) else set())
    package = f'E7ShopRefresh-{version}.zip'
    return package in names and package + '.minisig' in names


def check(current, state, *, now=None, fetch=urllib_fetch, force=False):
    """Return (CheckResult, new_state). Never raises for network or answer problems.

    force (the "Check now" button) ignores CHECK_INTERVAL and the hour's wait after a
    network error, but not a wait that GitHub asked for (403/429).
    """
    now = time.time() if now is None else now
    state = clean_state(state)
    if parse_version(current) is None:
        return CheckResult('unsupported'), state
    # A saved time in the future (the clock was set back) does not postpone checks.
    waiting = 0 <= state['retry_after'] - now <= MAX_BACKOFF
    if waiting and force and state.get('rate_limited'):
        return CheckResult('unreachable'), state
    if waiting and not force:
        return _result(state, current), state
    if not force and 0 <= now - state['checked_at'] < CHECK_INTERVAL:
        return _result(state, current), state
    headers = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28',
               'User-Agent': f'E7-Secret-Shop-Refresh/{current.strip()}'}
    if state.get('etag'):
        headers['If-None-Match'] = state['etag']
    new = dict(state)
    new.pop('rate_limited', None)

    def failed(wait=FAILURE_RETRY, rate_limited=False):
        new['retry_after'] = now + wait
        if rate_limited:
            new['rate_limited'] = True
        return CheckResult('unreachable'), new
    try:
        answer = fetch(API_URL, headers, TIMEOUT, MAX_BYTES)
    except (OSError, ValueError, http.client.HTTPException):
        return failed()
    if answer.status == 304 and state.get('latest'):
        new.update(checked_at=now, retry_after=0.0)
        return _result(new, current), new
    if answer.status in (403, 429):
        return failed(_backoff(answer.headers, now), rate_limited=True)
    if answer.status == 404:  # no published release yet
        new = {key: value for key, value in new.items() if key in ('skipped',)}
        new.update(checked_at=now, retry_after=0.0)
        return CheckResult('current'), clean_state(new)
    if answer.status != 200 or len(answer.body) > MAX_BYTES:
        return failed()
    try:
        release = json.loads(answer.body.decode('utf-8'))
    except (ValueError, RecursionError):
        return failed()
    numbers = parse_tag(release.get('tag_name')) if isinstance(release, dict) else None
    if numbers is None or release.get('draft') or release.get('prerelease'):
        return failed()
    latest = version_text(numbers)
    new.update(checked_at=now, retry_after=0.0, latest=latest)
    new.pop('etag', None)
    new.pop('installable', None)
    if _has_signed_package(release.get('assets'), latest):
        new['installable'] = True
    etag = answer.headers.get('etag')
    if etag:
        new['etag'] = etag
    new = clean_state(new)
    return _result(new, current), new
