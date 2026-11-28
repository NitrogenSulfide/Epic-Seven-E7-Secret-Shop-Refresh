"""Tell the player when GitHub has a newer release. Never downloads or installs anything.

check() asks GitHub's "latest release" API (drafts and prereleases excluded) at
most once a day and compares its tag with VERSION. Only the tag and the release
page link are used; the link must point at this project's release pages. Any
network or format problem is quiet: the caller gets status 'unreachable' and
shows nothing unless the player pressed "Check now".

check() takes the saved state and returns the new state; it never touches Tk
or files, so the GUI runs it on a worker thread and saves the state itself.
"""
from dataclasses import dataclass
import email.utils
import http.client
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.request

from e7_links import REPOSITORY, release_url

API_URL = 'https://api.github.com/repos/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/releases/latest'
API_PREFIX = 'https://api.github.com/'
RELEASE_PAGE_PREFIX = REPOSITORY + '/releases/'
STATE_FILE = 'update-check.json'
DISABLE_VARIABLE = 'E7_NO_UPDATE_CHECK'
CHECK_INTERVAL = 24 * 3600       # automatic checks: at most once a day
FAILURE_RETRY = 3600             # after a network error or an unexpected answer
MAX_BACKOFF = 24 * 3600          # longest wait a rate-limit answer can ask for
MIN_BACKOFF = 60
TIMEOUT = 5
MAX_BYTES = 256 * 1024           # a release answer is a few KB; anything bigger is refused
STARTUP_DELAY_MS = 5000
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


def _number(value, default=0.0):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else default


def clean_state(state):
    """Keep only well-formed fields of a saved state; a damaged file becomes an empty state."""
    state = state if isinstance(state, dict) else {}
    cleaned = {'checked_at': _number(state.get('checked_at')), 'retry_after': _number(state.get('retry_after'))}
    latest = state.get('latest')
    if isinstance(latest, str) and parse_tag('v' + latest):
        cleaned['latest'] = latest
        url = state.get('url')
        cleaned['url'] = url if isinstance(url, str) and _valid_release_page(url) else release_url(latest)
        etag = state.get('etag')
        if isinstance(etag, str) and 0 < len(etag) <= 200 and etag.isprintable():
            cleaned['etag'] = etag
    skipped = state.get('skipped')
    if isinstance(skipped, str) and parse_tag('v' + skipped):
        cleaned['skipped'] = skipped
    return cleaned


def load_state(folder):
    if folder is None:
        return clean_state({})
    try:
        return clean_state(json.loads((Path(folder) / STATE_FILE).read_text(encoding='utf-8')))
    except (OSError, ValueError, RecursionError):
        return clean_state({})


def save_state(folder, state):
    """Atomic write; raises OSError. Without a data folder nothing is kept between starts."""
    if folder is None:
        return
    target = Path(folder) / STATE_FILE
    temp = target.with_suffix('.json.tmp')
    temp.write_text(json.dumps(clean_state(state), indent=2, sort_keys=True), encoding='utf-8')
    temp.replace(target)


def _valid_release_page(url):
    # Exactly this project's release pages over HTTPS; no other host, no query or fragment.
    return (url.startswith(RELEASE_PAGE_PREFIX) and len(url) <= 300 and url.isascii() and url.isprintable()
            and not any(char in url for char in '?#\\ ') and '..' not in url)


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
    return CheckResult('newer' if is_newer else 'current', latest, state['url'],
                       skipped=is_newer and state.get('skipped') == latest)


def cached_result(current, state):
    """What the saved state already says, without any network request."""
    if parse_version(current) is None:
        return CheckResult('unsupported')
    return _result(clean_state(state), current)


def _backoff(headers, now):
    """Seconds to wait from a 403/429 answer's Retry-After or X-RateLimit-Reset, within limits."""
    wait = None
    retry = (headers.get('retry-after') or '').strip()
    if retry.isdigit():
        wait = int(retry)
    elif retry:
        try:
            wait = email.utils.parsedate_to_datetime(retry).timestamp() - now
        except (TypeError, ValueError, IndexError, OverflowError):
            wait = None
    reset = (headers.get('x-ratelimit-reset') or '').strip()
    if wait is None and reset.isdigit() and (headers.get('x-ratelimit-remaining') or '').strip() == '0':
        wait = int(reset) - now
    if wait is None:
        wait = FAILURE_RETRY
    return min(max(wait, MIN_BACKOFF), MAX_BACKOFF)


def check(current, state, *, now=None, fetch=urllib_fetch, force=False):
    """Return (CheckResult, new_state). Never raises for network or answer problems.

    force (the "Check now" button) ignores the daily limit but not a rate-limit wait.
    """
    now = time.time() if now is None else now
    state = clean_state(state)
    if parse_version(current) is None:
        return CheckResult('unsupported'), state
    # A saved time in the future (the clock was set back) does not postpone checks.
    if 0 <= state['retry_after'] - now <= MAX_BACKOFF:
        return (_result(state, current) if not force else CheckResult('unreachable')), state
    if not force and 0 <= now - state['checked_at'] < CHECK_INTERVAL:
        return _result(state, current), state
    headers = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28',
               'User-Agent': f'E7-Secret-Shop-Refresh/{current}'}
    if state.get('etag'):
        headers['If-None-Match'] = state['etag']
    new = dict(state)

    def failed(wait=FAILURE_RETRY):
        new['retry_after'] = now + wait
        return CheckResult('unreachable'), new
    try:
        answer = fetch(API_URL, headers, TIMEOUT, MAX_BYTES)
    except (OSError, ValueError, http.client.HTTPException):
        return failed()
    if answer.status == 304 and state.get('latest'):
        new.update(checked_at=now, retry_after=0.0)
        return _result(new, current), new
    if answer.status in (403, 429):
        return failed(_backoff(answer.headers, now))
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
    page = release.get('html_url')
    new.update(checked_at=now, retry_after=0.0, latest=latest,
               url=page if isinstance(page, str) and _valid_release_page(page) else release_url(latest))
    new.pop('etag', None)
    etag = answer.headers.get('etag')
    if etag:
        new['etag'] = etag
    new = clean_state(new)
    return _result(new, current), new
