"""Update check: fake GitHub answers only. Any real connection attempt fails the test."""
from contextlib import ExitStack, contextmanager
import email.utils
import functools
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

if os.name != 'nt' and 'winsound' not in sys.modules:
    import e7_sound
    sys.modules['winsound'] = e7_sound
import e7_update_check as uc
from e7_update_check import CheckResult, Response, check

NOW = 1_800_000_000.0
PAGE = 'https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/releases/tag/v0.2.9'


def _no_network(*_args, **_kwargs):
    raise AssertionError('a test tried to open a real network connection')


def setUpModule():
    global _guards
    _guards = [patch.object(socket.socket, 'connect', _no_network),
               patch.object(socket, 'create_connection', _no_network),
               patch.object(socket, 'getaddrinfo', _no_network)]
    for guard in _guards:
        guard.start()


def tearDownModule():
    for guard in reversed(_guards):
        guard.stop()


def release(tag='v0.2.9', url=PAGE, **extra):
    return json.dumps(dict(tag_name=tag, html_url=url, draft=False, prerelease=False, body='ignored', **extra)).encode()


class FakeGitHub:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, url, headers, timeout, max_bytes):
        self.requests.append((url, dict(headers), timeout, max_bytes))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def ok(body=None, etag='"abc"'):
    return Response(200, {'etag': etag} if etag else {}, release() if body is None else body)


class VersionTests(unittest.TestCase):
    def test_versions_and_tags(self):
        self.assertEqual(uc.parse_version('0.2.8'), ((0, 2, 8), False))
        self.assertEqual(uc.parse_version('0.2.9-rc1\n'), ((0, 2, 9), True))
        for text in ('unknown', '', '0.2', 'v0.2.8', '0.2.8.1', '0.2.8-beta', '١.٢.٣', None):
            self.assertIsNone(uc.parse_version(text), text)
        self.assertEqual(uc.parse_tag('v0.10.2'), (0, 10, 2))
        for tag in ('0.2.9', 'v0.2.9-rc1', 'v0.2', 'V0.2.9', ' v0.2.9', 'v0.2.9\n', None, 29, 'v12345.0.0'):
            self.assertIsNone(uc.parse_tag(tag), tag)

    def test_automatic_checks_skip_experimental_builds(self):
        self.assertTrue(uc.automatic_check_supported('0.2.8'))
        self.assertFalse(uc.automatic_check_supported('0.2.9-rc2'))
        self.assertFalse(uc.automatic_check_supported('unknown'))

    def test_environment_opt_out(self):
        for value, disabled in (('', False), ('0', False), ('false', False), ('1', True), ('yes', True), ('TRUE', True)):
            self.assertEqual(uc.disabled_by_environment({uc.DISABLE_VARIABLE: value}), disabled, value)
        self.assertFalse(uc.disabled_by_environment({}))


class CheckTests(unittest.TestCase):
    def test_newer_release_is_offered_with_its_page(self):
        github = FakeGitHub(ok())
        result, state = check('0.2.8', {}, now=NOW, fetch=github)
        self.assertEqual(result, CheckResult('newer', '0.2.9', PAGE))
        self.assertEqual(state['latest'], '0.2.9')
        self.assertEqual(state['checked_at'], NOW)
        self.assertEqual(state['etag'], '"abc"')
        url, headers, timeout, max_bytes = github.requests[0]
        self.assertEqual(url, uc.API_URL)
        self.assertEqual(headers['User-Agent'], 'E7-Secret-Shop-Refresh/0.2.8')
        self.assertEqual(headers['Accept'], 'application/vnd.github+json')
        self.assertNotIn('If-None-Match', headers)
        self.assertEqual((timeout, max_bytes), (uc.TIMEOUT, uc.MAX_BYTES))

    def test_same_or_older_release_is_current(self):
        for tag in ('v0.2.8', 'v0.2.7', 'v0.1.99'):
            result, _ = check('0.2.8', {}, now=NOW, fetch=FakeGitHub(ok(release(tag, url=None))))
            self.assertEqual(result.status, 'current', tag)

    def test_versions_compare_as_numbers(self):
        result, _ = check('0.2.10', {}, now=NOW, fetch=FakeGitHub(ok(release('v0.2.9'))))
        self.assertEqual(result.status, 'current')
        result, _ = check('0.2.9', {}, now=NOW, fetch=FakeGitHub(ok(release('v0.2.10', url=None))))
        self.assertEqual(result.status, 'newer')

    def test_final_release_is_newer_than_its_release_candidate(self):
        result, _ = check('0.2.9-rc1', {}, now=NOW, fetch=FakeGitHub(ok()))
        self.assertEqual(result.status, 'newer')
        result, _ = check('0.2.10-rc1', {}, now=NOW, fetch=FakeGitHub(ok()))
        self.assertEqual(result.status, 'current')

    def test_unknown_version_never_asks(self):
        github = FakeGitHub()
        result, _ = check('unknown', {}, now=NOW, fetch=github, force=True)
        self.assertEqual(result.status, 'unsupported')
        self.assertEqual(github.requests, [])

    def test_link_is_built_from_the_version_never_taken_from_the_answer(self):
        prefix = 'https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/releases/'
        for url in ('https://evil.example/releases/tag/v0.2.9',
                    prefix + '%2e%2e/%2e%2e/%2e%2e/attacker/project/releases/tag/v0.2.9',
                    'https://github.com/Solunium/Epic-Seven-E7-Secret-Shop-Refresh/releases/tag/v0.2.9',
                    prefix + 'tag/v0.2.9?x=1', prefix + '../../evil', 42, None):
            result, state = check('0.2.8', {}, now=NOW, fetch=FakeGitHub(ok(release(url=url))))
            self.assertEqual(result.url, PAGE, url)
            self.assertNotIn('url', state)
        saved = uc.clean_state({'latest': '0.2.9', 'url': 'https://evil.example/'})
        self.assertEqual(uc.cached_result('0.2.8', saved).url, PAGE)

    def test_bad_answers_are_quiet_and_retry_in_an_hour(self):
        bodies = [b'not json', b'[]', b'"text"', release('0.2.9'), release('v0.2.9-rc1'), release('latest'),
                  json.dumps(dict(tag_name='v0.2.9', prerelease=True)).encode(),
                  json.dumps(dict(tag_name='v0.2.9', draft=True)).encode(), b'\xff\xfe',
                  b'[' * 100000 + b']' * 100000, b'x' * (uc.MAX_BYTES + 1)]
        for body in bodies:
            with self.subTest(body=body[:30]):
                result, state = check('0.2.8', {}, now=NOW, fetch=FakeGitHub(Response(200, {}, body)))
                self.assertEqual(result.status, 'unreachable')
                self.assertEqual(state['retry_after'], NOW + uc.FAILURE_RETRY)
                self.assertNotIn('latest', state)

    def test_network_errors_are_quiet(self):
        for error in (urllib.error.URLError('offline'), TimeoutError(), ConnectionResetError(), OSError('dns'),
                      ValueError('bad url'), __import__('http.client').client.IncompleteRead(b'')):
            with self.subTest(error=type(error).__name__):
                saved = {'latest': '0.2.9', 'checked_at': NOW - 2 * uc.CHECK_INTERVAL}
                result, state = check('0.2.8', saved, now=NOW, fetch=FakeGitHub(error))
                self.assertEqual(result.status, 'unreachable')
                self.assertEqual(state['latest'], '0.2.9')  # what we knew is kept
                self.assertEqual(uc.cached_result('0.2.8', state).status, 'newer')

    def test_other_http_errors_are_quiet(self):
        for status in (500, 502, 301, 418):
            result, state = check('0.2.8', {}, now=NOW, fetch=FakeGitHub(Response(status, {})))
            self.assertEqual(result.status, 'unreachable')
            self.assertEqual(state['retry_after'], NOW + uc.FAILURE_RETRY)

    def test_no_release_yet_is_current(self):
        result, state = check('0.2.8', {'latest': '0.2.9', 'skipped': '0.2.9'}, now=NOW,
                              fetch=FakeGitHub(Response(404, {})))
        self.assertEqual(result.status, 'current')
        self.assertNotIn('latest', state)
        self.assertEqual(state['checked_at'], NOW)

    def test_a_release_is_seen_within_hours_not_a_day(self):
        # 0.2.9 waited a full day after a check that said "current".
        self.assertLessEqual(uc.CHECK_INTERVAL, 6 * 3600)
        github = FakeGitHub(ok())
        _, state = check('0.2.8', {'latest': '0.2.8', 'checked_at': NOW - uc.CHECK_INTERVAL - 1}, now=NOW, fetch=github)
        self.assertEqual(len(github.requests), 1)
        self.assertEqual(state['latest'], '0.2.9')

    def test_checks_at_most_once_per_interval(self):
        github = FakeGitHub(ok())
        _, state = check('0.2.8', {}, now=NOW, fetch=github)
        result, _ = check('0.2.8', state, now=NOW + uc.CHECK_INTERVAL - 1, fetch=github)
        self.assertEqual(result.status, 'newer')
        self.assertEqual(len(github.requests), 1)

    def test_a_clock_set_back_does_not_postpone_checks(self):
        github = FakeGitHub(ok())
        check('0.2.8', {'checked_at': NOW + 10 * uc.CHECK_INTERVAL, 'retry_after': NOW + 10 * uc.MAX_BACKOFF},
              now=NOW, fetch=github)
        self.assertEqual(len(github.requests), 1)

    def test_check_now_ignores_the_daily_limit(self):
        github = FakeGitHub(ok(), ok(release('v0.3.0', url=None)))
        _, state = check('0.2.8', {}, now=NOW, fetch=github)
        result, _ = check('0.2.8', state, now=NOW + 5, fetch=github, force=True)
        self.assertEqual(result.latest, '0.3.0')

    def test_unchanged_answer_uses_the_etag(self):
        github = FakeGitHub(ok(), Response(304, {}))
        _, state = check('0.2.8', {}, now=NOW, fetch=github)
        later = NOW + uc.CHECK_INTERVAL + 1
        result, state = check('0.2.8', state, now=later, fetch=github)
        self.assertEqual(github.requests[1][1]['If-None-Match'], '"abc"')
        self.assertEqual(result, CheckResult('newer', '0.2.9', PAGE))
        self.assertEqual(state['checked_at'], later)

    def test_new_answer_replaces_the_etag(self):
        github = FakeGitHub(ok(), ok(release('v0.3.0', url=None), etag=None))
        _, state = check('0.2.8', {}, now=NOW, fetch=github)
        _, state = check('0.2.8', state, now=NOW + uc.CHECK_INTERVAL + 1, fetch=github)
        self.assertNotIn('etag', state)
        self.assertEqual(state['latest'], '0.3.0')

    def test_rate_limit_waits_until_reset(self):
        cases = (({'x-ratelimit-remaining': '0', 'x-ratelimit-reset': str(int(NOW) + 1800)}, 1800),
                 ({'retry-after': '120'}, 120),
                 ({'retry-after': email.utils.formatdate(NOW + 600, usegmt=True)}, 600),
                 ({'retry-after': '5'}, uc.MIN_BACKOFF),
                 ({'retry-after': str(10 * 24 * 3600)}, uc.MAX_BACKOFF),
                 ({'x-ratelimit-remaining': '0', 'x-ratelimit-reset': str(int(NOW) + 10 ** 9)}, uc.MAX_BACKOFF),
                 ({'retry-after': 'soon'}, uc.FAILURE_RETRY),
                 ({}, uc.FAILURE_RETRY),
                 ({'retry-after': '²'}, uc.FAILURE_RETRY),
                 ({'retry-after': '9' * 5000}, uc.FAILURE_RETRY),
                 ({'x-ratelimit-remaining': '0', 'x-ratelimit-reset': '9' * 400}, uc.FAILURE_RETRY),
                 ({'retry-after': 'Thu, 01 Jan 1601 00:00:00 GMT'}, uc.MIN_BACKOFF),
                 # "-0000" (no zone) is still UTC, not the player's local time
                 ({'retry-after': email.utils.formatdate(NOW + 900)}, 900),
                 ({'retry-after': time.strftime('%a, %d %b %Y %H:%M:%S', time.gmtime(NOW + 900))}, 900))
        for status in (403, 429):
            for headers, wait in cases:
                with self.subTest(status=status, headers=headers):
                    github = FakeGitHub(Response(status, headers))
                    result, state = check('0.2.8', {}, now=NOW, fetch=github)
                    self.assertEqual(result.status, 'unreachable')
                    self.assertAlmostEqual(state['retry_after'], NOW + wait, delta=1)
                    # Nothing is sent again before then, not even by Check now.
                    result, _ = check('0.2.8', state, now=NOW + wait - 2, fetch=github, force=True)
                    self.assertEqual(result.status, 'unreachable')
                    self.assertEqual(len(github.requests), 1)

    def test_check_now_retries_after_a_network_error_without_waiting(self):
        github = FakeGitHub(OSError('offline'), ok())
        _, state = check('0.2.8', {}, now=NOW, fetch=github)
        self.assertNotIn('rate_limited', state)
        result, _ = check('0.2.8', state, now=NOW + 1, fetch=github)  # automatic: waits the hour
        self.assertEqual(len(github.requests), 1)
        result, state = check('0.2.8', state, now=NOW + 2, fetch=github, force=True)
        self.assertEqual(result.status, 'newer')
        self.assertEqual(state['retry_after'], 0.0)

    def test_etag_that_cannot_be_sent_is_dropped(self):
        for etag in ('W/"✓"', '"é"', 'a\nb'):
            _, state = check('0.2.8', {}, now=NOW, fetch=FakeGitHub(ok(etag=etag)))
            self.assertNotIn('etag', state, etag)
        self.assertNotIn('etag', uc.clean_state({'latest': '0.2.9', 'etag': '“x”'}))

    def test_user_agent_has_no_line_breaks(self):
        github = FakeGitHub(ok())
        check('0.2.8\n', {}, now=NOW, fetch=github)
        self.assertEqual(github.requests[0][1]['User-Agent'], 'E7-Secret-Shop-Refresh/0.2.8')

    def test_waiting_still_reports_what_was_known(self):
        state = {'latest': '0.2.9', 'checked_at': NOW - 2 * uc.CHECK_INTERVAL, 'retry_after': NOW + 100}
        result, _ = check('0.2.8', state, now=NOW, fetch=FakeGitHub())
        self.assertEqual(result.status, 'newer')

    def test_skipped_version_is_marked_and_a_later_one_is_not(self):
        result, state = check('0.2.8', {'skipped': '0.2.9'}, now=NOW, fetch=FakeGitHub(ok()))
        self.assertTrue(result.skipped)
        self.assertEqual(state['skipped'], '0.2.9')
        result, _ = check('0.2.8', state, now=NOW + uc.CHECK_INTERVAL, fetch=FakeGitHub(ok(release('v0.2.10', url=None))))
        self.assertEqual(result.status, 'newer')
        self.assertFalse(result.skipped)


class StateFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_round_trip_and_atomic_write(self):
        _, state = check('0.2.8', {'skipped': '0.2.7'}, now=NOW, fetch=FakeGitHub(ok()))
        uc.save_state(self.folder, state)
        self.assertEqual(uc.load_state(self.folder), state)
        self.assertEqual([p.name for p in self.folder.iterdir()], [uc.STATE_FILE])
        with patch.object(Path, 'replace', side_effect=PermissionError('locked')):
            with self.assertRaises(OSError):
                uc.save_state(self.folder, state)
        self.assertEqual([p.name for p in self.folder.iterdir()], [uc.STATE_FILE])  # no temp file left

    def test_damaged_or_hostile_files_become_empty_state(self):
        empty = uc.clean_state({})
        for text in ('', '{', '[]', 'null', '"x"', '[' * 100000, json.dumps({'checked_at': 'soon', 'latest': 7})):
            (self.folder / uc.STATE_FILE).write_text(text, encoding='utf-8')
            self.assertEqual(uc.load_state(self.folder), empty, text[:20])
        (self.folder / uc.STATE_FILE).write_bytes(b'\xff\xfe\x00')
        self.assertEqual(uc.load_state(self.folder), empty)

    def test_saved_fields_are_checked(self):
        state = uc.clean_state({'latest': '0.2.9', 'url': 'https://evil.example/', 'etag': 'x\n' * 300,
                                'skipped': '../x', 'checked_at': True, 'retry_after': float('nan'), 'extra': 1})
        self.assertEqual(state, {'latest': '0.2.9', 'checked_at': 0.0, 'retry_after': 0.0})

    def test_huge_or_negative_times_are_ignored(self):
        huge = int('9' * 400)
        (self.folder / uc.STATE_FILE).write_text(json.dumps({'checked_at': huge, 'retry_after': -5, 'latest': '0.2.9'}),
                                                 encoding='utf-8')
        state = uc.load_state(self.folder)
        self.assertEqual((state['checked_at'], state['retry_after'], state['latest']), (0.0, 0.0, '0.2.9'))
        self.assertEqual(uc.clean_state({'checked_at': float('inf'), 'retry_after': float('nan')}),
                         uc.clean_state({}))

    def test_missing_file_or_folder(self):
        self.assertEqual(uc.load_state(self.folder / 'missing'), uc.clean_state({}))
        self.assertEqual(uc.load_state(None), uc.clean_state({}))
        uc.save_state(None, {'latest': '0.2.9'})  # no data folder: nothing kept, no error


class UrllibFetchTests(unittest.TestCase):
    """The real fetcher with urllib's opener replaced: status codes and limits."""

    class FakeAnswer(io.BytesIO):
        def __init__(self, body, status=200, headers=None):
            super().__init__(body)
            self.status = status
            self.headers = headers or {}

    def opener(self, outcome):
        test = self

        class Opener:
            def open(self, request, timeout):
                test.request, test.timeout = request, timeout
                if isinstance(outcome, BaseException):
                    raise outcome
                return outcome
        return Opener()

    def test_success_reads_at_most_one_byte_past_the_limit(self):
        answer = self.FakeAnswer(b'y' * 50, headers={'ETag': '"e"'})
        with patch('urllib.request.build_opener', return_value=self.opener(answer)):
            response = uc.urllib_fetch(uc.API_URL, {'User-Agent': 'x'}, 3, 10)
        self.assertEqual(response, Response(200, {'etag': '"e"'}, b'y' * 11))
        self.assertEqual(self.timeout, 3)
        self.assertEqual(self.request.get_method(), 'GET')

    def test_http_errors_become_status_codes(self):
        for code in (304, 403, 404, 429, 500):
            error = urllib.error.HTTPError(uc.API_URL, code, 'x', {'Retry-After': '9'}, io.BytesIO(b'big'))
            with patch('urllib.request.build_opener', return_value=self.opener(error)):
                self.assertEqual(uc.urllib_fetch(uc.API_URL, {}), Response(code, {'retry-after': '9'}))

    def test_network_errors_propagate_for_check_to_hide(self):
        with patch('urllib.request.build_opener', return_value=self.opener(urllib.error.URLError('down'))):
            with self.assertRaises(OSError):
                uc.urllib_fetch(uc.API_URL, {})

    def test_redirects_stay_on_the_github_api(self):
        handler = uc._ApiOnlyRedirects()
        request = urllib.request.Request(uc.API_URL)
        self.assertIsNone(handler.redirect_request(request, None, 302, 'x', {}, 'https://evil.example/x'))
        self.assertIsNone(handler.redirect_request(request, None, 302, 'x', {}, 'http://api.github.com/x'))
        moved = handler.redirect_request(request, None, 301, 'x', {}, 'https://api.github.com/repositories/1/releases/latest')
        self.assertEqual(moved.full_url, 'https://api.github.com/repositories/1/releases/latest')


import e7_shop_refresh_gui as gui  # noqa: E402
import e7_i18n  # noqa: E402


class UpdateGuiTests(unittest.TestCase):
    @contextmanager
    def window(self, github=None, language='en', preferences=None):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            folder = Path(temporary)
            if preferences is not None:
                (folder / 'gui.ini').write_text(preferences, encoding='utf-8')
            for name, path in {'APP_DIR': folder, 'DATA_DIR': folder, 'CONFIG_FILE': folder / 'engine.ini',
                               'GUI_CONFIG_FILE': folder / 'gui.ini', 'HISTORY_FILE': folder / 'history.csv'}.items():
                stack.enter_context(patch.object(gui, name, path))
            stack.enter_context(patch.object(gui, 'APP_VERSION', '0.2.8'))
            stack.enter_context(patch.dict(os.environ, {uc.DISABLE_VARIABLE: ''}))
            for method in ('refresh_devices', '_change_control_mode', '_maybe_show_credits', '_play_session_sound'):
                stack.enter_context(patch.object(gui.RefreshGui, method))
            self.github = github or FakeGitHub()
            stack.enter_context(patch.object(gui, 'check_for_update', functools.partial(check, fetch=self.github, now=NOW)))
            self.opened = []
            stack.enter_context(patch.object(gui.webbrowser, 'open', self.opened.append))
            stack.callback(e7_i18n.set_locale, e7_i18n.current_locale())
            e7_i18n.set_locale(language)
            app = gui.RefreshGui()
            stack.callback(app.destroy)
            app.withdraw()
            self.app, self.folder = app, folder
            yield app

    def finish_check(self):
        deadline = time.monotonic() + 5
        while self.app._update_busy and time.monotonic() < deadline:
            self.app.update()
            time.sleep(0.01)
        self.assertFalse(self.app._update_busy, 'update check did not finish')

    def shown(self):
        return self.app.update_button.winfo_manager() != ''

    def activity(self):
        return [self.app.activity.item(row, 'values')[-1] for row in self.app.activity.get_children()]

    def test_building_the_window_never_checks(self):
        with self.window() as app:
            app.update()
            self.assertFalse(app._update_busy)
            self.assertFalse(self.shown())
            self.assertEqual(self.github.requests, [])

    def test_startup_check_shows_header_button_and_log_line(self):
        with self.window(FakeGitHub(ok())) as app:
            with patch.object(app, 'after') as after:
                app.schedule_update_check()
            self.assertEqual(after.call_args_list, [unittest.mock.call(uc.RECHECK_MS, app._recheck_for_update),
                                                    unittest.mock.call(uc.STARTUP_DELAY_MS, app._start_update_check)])
            self.assertTrue(app._start_update_check())
            self.finish_check()
            self.assertTrue(self.shown())
            self.assertEqual(app.update_button.cget('text'), 'Update · v0.2.9')
            self.assertEqual(app.update_hint.text(), 'Version 0.2.9 is available.')
            self.assertEqual(sum('A newer version is available: v0.2.9' in str(v) for v in self.activity()), 1)
            self.assertEqual(json.loads((self.folder / uc.STATE_FILE).read_text())['latest'], '0.2.9')
            self.assertEqual(self.opened, [])  # nothing opens by itself

    def test_saved_result_shows_without_network_then_rechecks_quietly_offline(self):
        with self.window(FakeGitHub(urllib.error.URLError('offline'))) as app:
            uc.save_state(self.folder, {'latest': '0.2.9', 'checked_at': NOW - 2 * uc.CHECK_INTERVAL})
            with patch.object(app, 'after'):
                app.schedule_update_check()
            self.assertTrue(self.shown())
            app._start_update_check()
            self.finish_check()
            self.assertEqual(len(self.github.requests), 1)
            self.assertTrue(self.shown())  # offline keeps what was known; no error shown
            self.assertEqual(sum('newer version' in str(v) for v in self.activity()), 1)

    def test_open_window_checks_again_when_the_interval_is_up(self):
        with self.window(FakeGitHub(ok())) as app:
            clock = [NOW]
            fake = lambda current, state, force=False: check(current, state, fetch=self.github, now=clock[0], force=force)
            with patch.object(gui, 'check_for_update', fake):
                uc.save_state(self.folder, {'latest': '0.2.8', 'checked_at': NOW - 60})
                with patch.object(app, 'after'):
                    app.schedule_update_check()  # a check a minute ago said "current"
                self.assertFalse(self.shown())
                ticks, real_after = [], app.after
                def after(ms, func=None, *args):  # keep the log-queue poll, catch the hourly tick
                    if ms == uc.RECHECK_MS:
                        ticks.append(func)
                        return 'tick'
                    return real_after(ms, func, *args)
                with patch.object(app, 'after', after):
                    clock[0] = NOW + 3600
                    app._recheck_for_update()  # an hour later: not due, no request
                    self.finish_check()
                    self.assertEqual(self.github.requests, [])
                    self.assertFalse(self.shown())
                    clock[0] = NOW + uc.CHECK_INTERVAL
                    app._recheck_for_update()  # due: asks GitHub and shows the button
                    self.finish_check()
                self.assertEqual(ticks, [app._recheck_for_update] * 2)
                self.assertEqual(len(self.github.requests), 1)
                self.assertTrue(self.shown())
                app.check_updates.set(False)  # turned off in About: ticks stay quiet
                clock[0] = NOW + 3 * uc.CHECK_INTERVAL
                with patch.object(app, 'after'):
                    app._recheck_for_update()
                self.assertFalse(app._update_busy)
                self.assertEqual(len(self.github.requests), 1)

    def test_turning_the_check_on_later_needs_no_restart(self):
        with self.window(FakeGitHub(ok()), preferences='[GUI]\ncheck_for_updates = False\n') as app:
            self.assertFalse(app.check_updates.get())
            ticks, real_after = [], app.after
            def after(ms, func=None, *args):
                if func in (app._recheck_for_update, app._start_update_check):
                    ticks.append((ms, func))
                    return 'tick'
                return real_after(ms, func, *args)
            with patch.object(app, 'after', after):
                app.schedule_update_check()
                self.assertEqual(ticks, [(uc.RECHECK_MS, app._recheck_for_update)])  # no startup check while off
                app._recheck_for_update()
                self.assertEqual(self.github.requests, [])
                app.check_updates.set(True)
                app._recheck_for_update()
                self.finish_check()
            self.assertEqual(len(self.github.requests), 1)
            self.assertTrue(self.shown())

    def test_offline_start_shows_nothing(self):
        with self.window(FakeGitHub(TimeoutError())) as app:
            before = self.activity()
            app._start_update_check()
            self.finish_check()
            self.assertFalse(self.shown())
            self.assertEqual(self.activity(), before)

    def test_dialog_choices(self):
        from e7_about import UpdateDialog
        with self.window(FakeGitHub(ok())) as app:
            app._start_update_check()
            self.finish_check()
            for choice in (None, 'open', 'skip'):
                def answer(dialog, choice=choice):
                    self.assertIsInstance(dialog, UpdateDialog)
                    dialog.choice = choice
                    dialog.destroy()
                with patch.object(app, 'wait_window', answer):
                    app.update_button.invoke()
            self.assertEqual(self.opened, [PAGE])
            self.assertFalse(self.shown())  # skipped
            self.assertEqual(uc.load_state(self.folder)['skipped'], '0.2.9')

    def test_dialog_text_and_buttons(self):
        from e7_about import UpdateDialog
        with self.window():
            dialog = UpdateDialog(self.app, '0.2.9', '0.2.8', scale=lambda v: v)
            labels = [w.cget('text') for w in dialog.winfo_children()[0].winfo_children() if w.winfo_class() == 'TLabel']
            self.assertIn('Version 0.2.9 is available (you have 0.2.8). Open the release page in your browser?', labels)
            self.assertEqual([dialog.later_button.cget('text'), dialog.skip_button.cget('text'),
                              dialog.open_button.cget('text')], ['Later', 'Skip this version', 'Open release page'])
            dialog.open_button.invoke()
            self.assertEqual(dialog.choice, 'open')

    def test_skipped_version_stays_hidden_after_restart_until_a_newer_one(self):
        with self.window(FakeGitHub(ok(release('v0.2.10', url=None)))) as app:
            uc.save_state(self.folder, {'latest': '0.2.9', 'checked_at': NOW - 2 * uc.CHECK_INTERVAL, 'skipped': '0.2.9'})
            with patch.object(app, 'after'):
                app.schedule_update_check()
            self.assertFalse(self.shown())
            app._start_update_check()
            self.finish_check()
            self.assertEqual(app.update_button.cget('text'), 'Update · v0.2.10')

    def test_opt_out_in_about_dialog_persists_and_hides_button(self):
        with self.window(FakeGitHub(ok())) as app:
            app._start_update_check()
            self.finish_check()
            app._show_about()
            about = app.about_window
            self.assertEqual(about.update_check.cget('text'), 'Check for new versions')
            about.update_check.invoke()
            self.assertFalse(app.check_updates.get())
            self.assertFalse(self.shown())
            self.assertIn('check_for_updates = False', (self.folder / 'gui.ini').read_text())
            self.assertFalse(app._start_update_check())  # automatic checks now refused
            about.close()

    def test_opted_out_start_asks_nothing(self):
        with self.window(preferences='[GUI]\ncheck_for_updates = False\n') as app:
            uc.save_state(self.folder, {'latest': '0.2.9', 'checked_at': NOW})
            with patch.object(app, 'after') as after:
                app.schedule_update_check()
            # Only the quiet tick (so turning the check on later works); no startup check.
            after.assert_called_once_with(uc.RECHECK_MS, app._recheck_for_update)
            self.assertFalse(self.shown())
            self.assertFalse(app._start_update_check())
            self.assertEqual(self.github.requests, [])

    def test_environment_opt_out(self):
        with self.window() as app, patch.dict(os.environ, {uc.DISABLE_VARIABLE: '1'}):
            with patch.object(app, 'after') as after:
                app.schedule_update_check()
            after.assert_not_called()
            self.assertFalse(app._start_update_check())

    def test_experimental_builds_skip_the_automatic_check(self):
        with self.window() as app, patch.object(gui, 'APP_VERSION', '0.2.9-rc1'):
            with patch.object(app, 'after') as after:
                app.schedule_update_check()
            after.assert_not_called()

    def test_check_now_reports_each_outcome(self):
        answers = [ok(release('v0.2.8', url=None)), urllib.error.URLError('x'), ok()]
        with self.window(FakeGitHub(*answers)) as app:
            app._show_about()
            about = app.about_window
            about.check_now_button.invoke()
            self.assertEqual(about.update_status.get(), 'Checking…')
            self.assertTrue(about.check_now_button.instate(['disabled']))
            self.finish_check()
            self.assertEqual(about.update_status.get(), 'You have the latest version (0.2.8).')
            self.assertFalse(about.check_now_button.instate(['disabled']))
            about.check_now_button.invoke()
            self.finish_check()
            self.assertEqual(about.update_status.get(), "Couldn't reach GitHub. Try again later.")
            about.check_now_button.invoke()  # a network error's hour wait does not block Check now
            self.finish_check()
            self.assertEqual(about.update_status.get(), 'Version 0.2.9 is available.')
            self.assertTrue(self.shown())
            about.close()

    def test_check_now_offers_a_skipped_version_again(self):
        with self.window(FakeGitHub(ok())) as app:
            app.update_state = {'skipped': '0.2.9'}
            app._start_update_check(manual=True)
            self.finish_check()
            self.assertTrue(self.shown())
            self.assertNotIn('skipped', uc.load_state(self.folder))

    def test_check_now_during_the_startup_check_reports_its_answer(self):
        with self.window(FakeGitHub(ok())) as app:
            app._show_about()
            about = app.about_window
            app._start_update_check()
            about.check_now_button.invoke()
            self.assertEqual(about.update_status.get(), 'Checking…')
            self.finish_check()
            self.assertEqual(about.update_status.get(), 'Version 0.2.9 is available.')
            self.assertEqual(len(self.github.requests), 1)
            about.close()

    def test_a_skip_during_check_now_is_kept(self):
        with self.window(FakeGitHub(ok())) as app:
            app._start_update_check(manual=True)
            app.update_state = dict(app.update_state, skipped='0.2.9')  # skipped from the header meanwhile
            self.finish_check()
            self.assertFalse(self.shown())
            self.assertEqual(uc.load_state(self.folder)['skipped'], '0.2.9')

    def test_damaged_state_never_stops_startup(self):
        for enabled in ('True', 'False'):
            with self.subTest(enabled=enabled), self.window(preferences=f'[GUI]\ncheck_for_updates = {enabled}\n') as app:
                (self.folder / uc.STATE_FILE).write_text('{"checked_at": ' + '9' * 400 + '}', encoding='utf-8')
                with patch.object(app, 'after'):
                    app.schedule_update_check()
                self.assertFalse(self.shown())

    def test_a_skip_during_the_check_is_kept(self):
        with self.window(FakeGitHub(ok())) as app:
            app._start_update_check()
            app.update_state = dict(app.update_state, skipped='0.2.9')  # the player clicked meanwhile
            self.finish_check()
            self.assertFalse(self.shown())
            self.assertEqual(uc.load_state(self.folder)['skipped'], '0.2.9')

    def test_one_check_at_a_time_and_none_after_an_import(self):
        with self.window(FakeGitHub(ok())) as app:
            self.assertTrue(app._start_update_check())
            self.assertFalse(app._start_update_check())
            self.finish_check()
            self.assertEqual(len(self.github.requests), 1)
            app._restart_required = True
            self.assertFalse(app._start_update_check(manual=True))

    def test_a_bug_in_the_check_stays_quiet(self):
        with self.window() as app, patch.object(gui, 'check_for_update', side_effect=RuntimeError('bug')):
            app._start_update_check()
            self.finish_check()
            self.assertFalse(self.shown())

    def test_unsaved_state_is_not_an_error(self):
        with self.window(FakeGitHub(ok())) as app, patch.object(gui, 'save_update_state', side_effect=OSError('full')):
            app._start_update_check()
            self.finish_check()
            self.assertTrue(self.shown())

    def test_brazilian_portuguese(self):
        with self.window(FakeGitHub(ok()), language='pt_BR') as app:
            app._start_update_check()
            self.finish_check()
            self.assertEqual(app.update_hint.text(), 'A versão 0.2.9 está disponível.')
            self.assertIn('Nova versão disponível: v0.2.9', [str(v) for v in self.activity()])
            app._show_about()
            self.assertEqual(app.about_window.update_check.cget('text'), 'Verificar novas versões')
            app.about_window.close()

    # One-click update (e7_update_install); downloads and the new copy are fakes.

    SIGNED = [{'name': 'E7ShopRefresh-0.2.9.zip'}, {'name': 'E7ShopRefresh-0.2.9.zip.minisig'}]

    def offer(self, app, assets=SIGNED):
        self.github.answers.append(ok(release(assets=assets)))
        app._start_update_check()
        self.finish_check()
        self.assertTrue(self.shown())
        return app._update_result

    def choose(self, app, choice, one_click=True):
        modes = []

        def answer(dialog):
            modes.append('install' if dialog.install_button is not None else
                         'source' if dialog.copy_button is not None else 'page')
            dialog.choice = choice
            dialog.destroy()
        with patch.object(app, 'wait_window', answer), \
                patch.object(gui.update_install, 'one_click_supported', lambda _frozen: one_click):
            app.update_button.invoke()
        return modes[0]

    def pump(self, until, seconds=5):
        deadline = time.monotonic() + seconds
        while not until() and time.monotonic() < deadline:
            self.app.update()
            time.sleep(0.01)
        self.assertTrue(until(), 'timed out')

    def test_dialog_offers_update_now_only_for_signed_releases_in_the_packaged_app(self):
        with self.window() as app:
            self.assertTrue(self.offer(app).installable)
            self.assertEqual(self.choose(app, None), 'install')
            self.assertEqual(self.choose(app, None, one_click=False), 'source')
        with self.window() as app:
            self.assertFalse(self.offer(app, assets=[{'name': 'E7ShopRefresh-0.2.9.zip'}]).installable)
            self.assertEqual(self.choose(app, None), 'page')

    def test_install_and_source_dialog_buttons(self):
        from e7_about import UpdateDialog
        with self.window():
            dialog = UpdateDialog(self.app, '0.2.9', '0.2.8', scale=lambda v: v, mode='install')
            self.assertEqual([b.cget('text') for b in (dialog.later_button, dialog.skip_button, dialog.open_button,
                                                       dialog.install_button)],
                             ['Later', 'Skip this version', "What's new", 'Update now'])
            # Key events go to the focus window; without a window manager (Xvfb in CI) nothing gives it focus.
            dialog.focus_force()
            dialog.update()
            dialog.event_generate('<Return>')
            self.assertEqual(dialog.choice, 'install')
            dialog = UpdateDialog(self.app, '0.2.9', '0.2.8', scale=lambda v: v, mode='source')
            self.assertEqual(dialog.command_entry.get(), 'git pull --ff-only')
            dialog.copy_button.invoke()
            self.assertEqual(self.app.clipboard_get(), 'git pull --ff-only')
            self.assertEqual(dialog.copy_button.cget('text'), 'Copied')
            dialog.destroy()

    def fake_new_copy(self, acknowledge=True, exit_code=None):
        """A launch() stand-in: the 'new copy' confirms through the real handover file."""
        launched = []

        class Process:
            def poll(self):
                return exit_code

        def launch(installed, token, **_kwargs):
            launched.append((installed, token))
            if acknowledge:
                gui.update_install.acknowledge_handover(self.folder, token, installed.folder)
            return Process()
        return launch, launched

    def test_update_now_installs_hands_over_and_closes_this_copy(self):
        with self.window() as app:
            self.offer(app)
            new = self.folder / 'E7 Secret Shop Refresh 0.2.9'
            new.mkdir()
            installed = gui.update_install.Installed(new, '0.2.9')
            prepared = []

            def prepare(version, current, work, **kwargs):
                prepared.append((version, current, work, kwargs['user_agent']))
                kwargs['progress']('download', 5_000_000, 10_000_000)
                return installed
            launch, launched = self.fake_new_copy()
            closed = []
            with patch.object(gui.update_install, 'prepare', prepare), \
                    patch.object(gui.update_install, 'launch', launch), \
                    patch.object(app, 'destroy', lambda: closed.append(True)):
                self.choose(app, 'install')
                self.pump(lambda: closed)
            self.assertEqual(prepared, [('0.2.9', gui.PROJECT_DIR, self.folder / 'updates', 'E7-Secret-Shop-Refresh/0.2.8')])
            self.assertEqual(launched[0][0], installed)
            record = json.loads((self.folder / gui.update_install.HANDOVER_FILE).read_text())
            self.assertEqual((record['from_version'], record['version'], record['started']), ('0.2.8', '0.2.9', True))
            self.assertIn(f'Version 0.2.9 unpacked into {new}', [str(v) for v in self.activity()])
            self.assertIsNone(app._update_install)

    def test_progress_shows_megabytes(self):
        with self.window(language='pt_BR') as app:
            self.offer(app)
            seen = []
            with patch.object(gui.update_install, 'prepare', lambda *a, **k: (
                    k['progress']('download', 12_345_678, 50_000_000), time.sleep(0.3),
                    (_ for _ in ()).throw(gui.update_install.Cancelled()))), \
                    patch.object(gui.UpdateProgressDialog, 'set_stage',
                                 lambda dialog, text, fraction=None, **_k: seen.append((text, fraction))):
                self.choose(app, 'install')
                self.pump(lambda: app._update_install is None)
            self.assertIn(('Baixando a versão 0.2.9: 12,3 de 50,0 MB', 12_345_678 / 50_000_000), seen)
            self.assertIn('Atualização cancelada; nada foi instalado.', [str(v) for v in self.activity()])

    def test_failed_download_offers_the_release_page(self):
        with self.window() as app:
            self.offer(app)
            asked = []

            def prepare(*_args, **_kwargs):
                raise gui.update_install.UpdateError('signature', 'file signature is invalid')
            with patch.object(gui.update_install, 'prepare', prepare), \
                    patch.object(gui.messagebox, 'askyesno', lambda title, text, **_k: asked.append(text) or True):
                self.choose(app, 'install')
                self.pump(lambda: asked)
            self.assertIn("The download's signature did not check out, so nothing was installed.", asked[0])
            self.assertIn('You are still on version 0.2.8.', asked[0])
            self.assertEqual(self.opened, [PAGE])
            self.assertTrue(app.winfo_exists())

    def test_new_copy_that_does_not_start_brings_this_one_back(self):
        with self.window() as app:
            self.offer(app)
            new = self.folder / 'E7 Secret Shop Refresh 0.2.9'
            new.mkdir()
            launch, _launched = self.fake_new_copy(acknowledge=False, exit_code=1)
            asked, closed = [], []
            with patch.object(gui.update_install, 'prepare', lambda *a, **k: gui.update_install.Installed(new, '0.2.9')), \
                    patch.object(gui.update_install, 'launch', launch), \
                    patch.object(app, 'destroy', lambda: closed.append(True)), \
                    patch.object(gui.messagebox, 'askyesno', lambda title, text, **_k: asked.append(text) or False):
                self.choose(app, 'install')
                self.pump(lambda: asked)
            self.assertIn(f'Version 0.2.9 was installed in {new} but did not start.', asked[0])
            self.assertEqual(closed, [])
            self.assertEqual(self.opened, [])
            self.assertIsNone(app._update_install)

    def test_update_waits_for_a_running_session(self):
        with self.window() as app:
            self.offer(app)

            class Running:
                def poll(self):
                    return None
            told = []
            with patch.object(app, 'process', Running()), \
                    patch.object(gui.update_install, 'prepare', lambda *a, **k: self.fail('download started')), \
                    patch.object(gui.messagebox, 'showinfo', lambda title, text, **_k: told.append(text)):
                self.choose(app, 'install')
            self.assertEqual(told, ['Stop the session before updating.'])
            self.assertIsNone(app._update_install)

    def test_the_new_copy_confirms_and_logs_where_the_old_one_is(self):
        with self.window() as app:
            old = self.folder / 'E7 Secret Shop Refresh 0.2.7'
            installed = gui.update_install.Installed(gui.PROJECT_DIR, '0.2.8')
            token = gui.update_install.write_handover(self.folder, from_version='0.2.7', from_folder=old,
                                                      installed=installed)
            with patch.dict(os.environ, {gui.update_install.TOKEN_VARIABLE: token}), \
                    patch.object(gui.update_install, 'retarget_shortcuts', lambda *_a: self.fail('source run')):
                app.finish_update_handover()
                self.assertNotIn(gui.update_install.TOKEN_VARIABLE, os.environ)
                self.pump(lambda: gui.update_install.handover_started(self.folder, token))
            self.assertIn(f'Updated from version 0.2.7 to 0.2.8. Version 0.2.7 is still in {old} if you need to go back.',
                          [str(v) for v in self.activity()])

    def test_a_normal_start_ignores_an_old_handover(self):
        with self.window() as app:
            token = gui.update_install.write_handover(
                self.folder, from_version='0.2.7', from_folder=self.folder,
                installed=gui.update_install.Installed(gui.PROJECT_DIR, '0.2.8'))
            with patch.dict(os.environ, {gui.update_install.TOKEN_VARIABLE: ''}):
                app.finish_update_handover()
                app.update()
            self.assertFalse(gui.update_install.handover_started(self.folder, token))

    def test_a_new_copy_that_never_answers_is_stopped_and_cannot_take_over_later(self):
        with self.window() as app:
            self.offer(app)
            new = self.folder / 'E7 Secret Shop Refresh 0.2.9'
            new.mkdir()
            stopped, tokens = [], []

            class Slow:
                def poll(self):
                    return None if not stopped else 1

                def terminate(self):
                    stopped.append(True)

            def launch(installed, token, **_kwargs):
                tokens.append(token)
                return Slow()
            asked = []
            with patch.object(gui.update_install, 'prepare', lambda *a, **k: gui.update_install.Installed(new, '0.2.9')), \
                    patch.object(gui.update_install, 'launch', launch), \
                    patch.object(gui.update_install, 'HANDOVER_TIMEOUT', 0), \
                    patch.object(gui.messagebox, 'askyesno', lambda title, text, **_k: asked.append(text) or False):
                self.choose(app, 'install')
                self.pump(lambda: asked)
            self.assertEqual(stopped, [True])
            self.assertIsNone(gui.update_install.acknowledge_handover(self.folder, tokens[0], new))
            self.assertTrue(app.winfo_exists())

    def test_cancel_after_unpacking_does_not_start_the_new_copy(self):
        with self.window() as app:
            self.offer(app)
            new = self.folder / 'E7 Secret Shop Refresh 0.2.9'
            new.mkdir()
            (new / 'VERSION').write_text('0.2.9')

            def prepare(*_a, **_k):
                app._update_install['cancel'].set()  # Cancel clicked while unpacking finished
                return gui.update_install.Installed(new, '0.2.9')
            with patch.object(gui.update_install, 'prepare', prepare), \
                    patch.object(gui.update_install, 'launch', lambda *a, **k: self.fail('started')):
                self.choose(app, 'install')
                self.pump(lambda: app._update_install is None)
            self.assertIn('Update cancelled; nothing was installed.', [str(v) for v in self.activity()])
            self.assertFalse(new.exists())


if __name__ == '__main__':
    unittest.main()
