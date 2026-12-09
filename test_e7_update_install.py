"""One-click update: fake downloads and temporary folders only. Any real connection fails the test."""
from contextlib import ExitStack, contextmanager
import configparser
import io
import json
import os
from pathlib import Path, PureWindowsPath
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

if os.name != 'nt' and 'winsound' not in sys.modules:
    import e7_sound
    sys.modules['winsound'] = e7_sound
import e7_signature
import e7_update_check as uc
import e7_update_install as ui

SEED = bytes(range(32))
KEY_ID = b'e7-tests'
PUBLIC = e7_signature.encode_public_key(KEY_ID, e7_signature.public_key(SEED))
BASE = 'https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh/releases/download/v0.2.9/'
DEFAULT_INI = '[engine]\ndirectory = runtime\n'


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


def package(version='0.2.9', files=None, extra=()):
    """A player zip in memory: the files the installer requires plus extras."""
    members = {'VERSION': version, ui.EXE_NAME: 'exe', 'e7_shop_refresh_gui.py': '# gui',
               'engine-location.ini': DEFAULT_INI, 'runtime/E7ADBShopRefresh.exe': 'engine',
               'locales/en.json': '{}'}
    members.update(files or {})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, text in members.items():
            if text is not None:
                archive.writestr(name, text)
        for name, text in extra:
            archive.writestr(name, text)
    return buffer.getvalue()


def signature(data, version='0.2.9', seed=SEED, key_id=KEY_ID):
    import hashlib
    digest = hashlib.blake2b(data, digest_size=64).digest()
    return e7_signature.make_signature(seed, key_id, digest, ui.trusted_comment(version)).encode()


class Answer:
    def __init__(self, body, status=200, headers=None, chunks=None):
        self.status, self._body = status, io.BytesIO(body)
        self.headers = {'Content-Length': str(len(body))} if headers is None else headers
        self.reads = 0

    def read(self, size):
        self.reads += 1
        return self._body.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class FakeDownloads:
    def __init__(self, files):
        self.files = dict(files)
        self.requests = []

    def __call__(self, url, headers, timeout):
        self.requests.append((url, dict(headers), timeout))
        answer = self.files[url]
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, Answer) else Answer(answer)


class InstallTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.current = self.root / 'E7 Secret Shop Refresh 0.2.8'
        self.current.mkdir()
        (self.current / ui.EXE_NAME).write_text('old exe')
        (self.current / 'engine-location.ini').write_text(DEFAULT_INI)
        self.work = self.root / 'data' / 'updates'

    def downloads(self, data=None, sig=None):
        data = package() if data is None else data
        return FakeDownloads({BASE + 'E7ShopRefresh-0.2.9.zip': data,
                              BASE + 'E7ShopRefresh-0.2.9.zip.minisig': signature(data) if sig is None else sig})

    def prepare(self, opener, **kwargs):
        return ui.prepare('0.2.9', self.current, self.work, user_agent='E7-Secret-Shop-Refresh/0.2.8',
                          opener=opener, public_key=kwargs.pop('public_key', PUBLIC), **kwargs)

    def folders(self):
        return sorted(path.name for path in self.root.iterdir())

    def test_installs_beside_the_current_folder_and_leaves_it_alone(self):
        opener = self.downloads()
        stages = []
        installed = self.prepare(opener, progress=lambda stage, done, total: stages.append(stage))
        self.assertEqual(installed, ui.Installed(self.root / 'E7 Secret Shop Refresh 0.2.9', '0.2.9'))
        self.assertEqual((installed.folder / 'VERSION').read_text(), '0.2.9')
        self.assertEqual((installed.folder / 'runtime' / 'E7ADBShopRefresh.exe').read_text(), 'engine')
        self.assertEqual((self.current / ui.EXE_NAME).read_text(), 'old exe')
        self.assertEqual(self.folders(), ['E7 Secret Shop Refresh 0.2.8', 'E7 Secret Shop Refresh 0.2.9', 'data'])
        self.assertEqual(list(self.work.iterdir()), [], 'download left behind')
        self.assertEqual([url for url, _h, _t in opener.requests],
                         [BASE + 'E7ShopRefresh-0.2.9.zip.minisig', BASE + 'E7ShopRefresh-0.2.9.zip'])
        self.assertEqual(opener.requests[0][1]['User-Agent'], 'E7-Secret-Shop-Refresh/0.2.8')
        self.assertEqual([stages[0], stages[-2], stages[-1]], ['download', 'verify', 'unpack'])

    def test_a_taken_folder_name_gets_a_number(self):
        (self.root / 'E7 Secret Shop Refresh 0.2.9').mkdir()
        installed = self.prepare(self.downloads())
        self.assertEqual(installed.folder.name, 'E7 Secret Shop Refresh 0.2.9 (2)')
        self.assertEqual(list((self.root / 'E7 Secret Shop Refresh 0.2.9').iterdir()), [])

    def test_changed_download_installs_nothing(self):
        data = package()
        tampered = data.replace(b'engine', b'evilxx')
        with self.assertRaises(ui.UpdateError) as caught:
            self.prepare(self.downloads(tampered, signature(data)))
        self.assertEqual(caught.exception.reason, 'signature')
        self.assertEqual(self.folders(), ['E7 Secret Shop Refresh 0.2.8', 'data'])
        self.assertEqual(list(self.work.iterdir()), [])

    def test_signature_from_another_key_is_refused(self):
        data = package()
        other = signature(data, seed=bytes(32), key_id=KEY_ID)
        with self.assertRaises(ui.UpdateError) as caught:
            self.prepare(self.downloads(data, other))
        self.assertEqual(caught.exception.reason, 'signature')

    def test_an_older_signed_zip_cannot_pose_as_the_new_version(self):
        data = package()
        with self.assertRaises(ui.UpdateError) as caught:
            self.prepare(self.downloads(data, signature(data, version='0.2.7')))
        self.assertEqual(caught.exception.reason, 'signature')
        self.assertIn('0.2.7', caught.exception.detail)

    def test_without_a_built_in_key_nothing_installs(self):
        with patch.object(ui, 'PUBLIC_KEY', None), self.assertRaises(ui.UpdateError) as caught:
            self.prepare(self.downloads(), public_key=None)
        self.assertEqual(caught.exception.reason, 'signature')

    def test_the_shipped_key_is_well_formed(self):
        key_id, public = e7_signature.decode_public_key(ui.PUBLIC_KEY)
        self.assertEqual((len(key_id), len(public)), (8, 32))

    def test_signed_zip_with_another_version_inside_is_refused(self):
        data = package(version='0.2.7')
        with self.assertRaises(ui.UpdateError) as caught:
            self.prepare(self.downloads(data))
        self.assertEqual(caught.exception.reason, 'unpack')
        self.assertEqual(self.folders(), ['E7 Secret Shop Refresh 0.2.8', 'data'])

    def test_missing_program_file_is_refused(self):
        with self.assertRaises(ui.UpdateError) as caught:
            self.prepare(self.downloads(package(files={ui.EXE_NAME: None})))
        self.assertEqual(caught.exception.reason, 'unpack')
        self.assertEqual(self.folders(), ['E7 Secret Shop Refresh 0.2.8', 'data'])

    def test_unsafe_member_names_write_nothing(self):
        for name in ('../escaped.txt', '/absolute.txt', 'C:/drive.txt', 'runtime\\..\\x.txt', 'file.txt:stream',
                     'a/../../escaped.txt'):
            with self.subTest(name=name):
                with self.assertRaises(ui.UpdateError) as caught:
                    self.prepare(self.downloads(package(extra=[(name, 'x')])))
                self.assertEqual(caught.exception.reason, 'unpack')
                self.assertEqual(self.folders(), ['E7 Secret Shop Refresh 0.2.8', 'data'])
                self.assertFalse((self.root.parent / 'escaped.txt').exists())

    def test_names_differing_only_in_case_are_refused(self):
        with self.assertRaises(ui.UpdateError):
            self.prepare(self.downloads(package(extra=[('Runtime/E7ADBShopRefresh.exe', 'x')])))
        self.assertEqual(self.folders(), ['E7 Secret Shop Refresh 0.2.8', 'data'])

    def test_member_count_and_unpacked_size_are_capped(self):
        with patch.object(ui, 'MAX_MEMBERS', 3), self.assertRaises(ui.UpdateError):
            self.prepare(self.downloads())
        with patch.object(ui, 'MAX_UNPACKED', 10), self.assertRaises(ui.UpdateError):
            self.prepare(self.downloads())
        self.assertEqual(self.folders(), ['E7 Secret Shop Refresh 0.2.8', 'data'])

    def test_download_size_is_capped_before_and_while_reading(self):
        data = package()
        for answer in (Answer(data), Answer(data, headers={})):
            with self.subTest(declared=bool(answer.headers)):
                opener = self.downloads()
                opener.files[BASE + 'E7ShopRefresh-0.2.9.zip'] = answer
                with patch.object(ui, 'MAX_PACKAGE', 100), self.assertRaises(ui.UpdateError) as caught:
                    self.prepare(opener)
                self.assertEqual(caught.exception.reason, 'download')
                self.assertLessEqual(answer.reads, 1)
                self.assertEqual(list(self.work.iterdir()), [])

    def test_a_short_download_is_refused(self):
        data = package()
        opener = self.downloads()
        opener.files[BASE + 'E7ShopRefresh-0.2.9.zip'] = Answer(data[:-10], headers={'Content-Length': str(len(data))})
        with self.assertRaises(ui.UpdateError) as caught:
            self.prepare(opener)
        self.assertEqual(caught.exception.reason, 'download')

    def test_missing_signature_or_network_error_is_a_download_error(self):
        for failure in (OSError('offline'), Answer(b'', status=404)):
            with self.subTest(failure=failure):
                opener = self.downloads()
                opener.files[BASE + 'E7ShopRefresh-0.2.9.zip.minisig'] = failure
                with self.assertRaises(ui.UpdateError) as caught:
                    self.prepare(opener)
                self.assertEqual(caught.exception.reason, 'download')
                self.assertEqual(len(opener.requests), 1, 'the zip was fetched without a signature')

    def test_cancel_stops_the_download_and_cleans_up(self):
        calls = []

        def cancelled():
            calls.append(1)
            return len(calls) > 2
        with self.assertRaises(ui.Cancelled):
            self.prepare(self.downloads(), cancelled=cancelled)
        self.assertEqual(self.folders(), ['E7 Secret Shop Refresh 0.2.8', 'data'])
        self.assertEqual(list(self.work.iterdir()), [])

    def test_custom_engine_location_is_carried_over(self):
        (self.current / 'engine-location.ini').write_text('[engine]\ndirectory = D:\\E7 engine\n')
        installed = self.prepare(self.downloads())
        self.assertIn('D:\\E7 engine', (installed.folder / 'engine-location.ini').read_text())

    def test_default_engine_location_stays_the_packaged_one(self):
        (self.current / 'engine-location.ini').write_text('[engine]\r\ndirectory = runtime\r\n')
        installed = self.prepare(self.downloads(package(files={'engine-location.ini': DEFAULT_INI + '# new\n'})))
        self.assertIn('# new', (installed.folder / 'engine-location.ini').read_text())

    def test_the_bytes_checked_are_the_bytes_unpacked(self):
        genuine = package(files={'runtime/E7ADBShopRefresh.exe': 'genuine engine'})
        forged = package(files={'runtime/E7ADBShopRefresh.exe': 'forged engine'})
        real_verify = ui.verify_package

        def verify_then_swap(*args, **kwargs):
            real_verify(*args, **kwargs)
            (self.work / 'E7ShopRefresh-0.2.9.zip').write_bytes(forged)  # another process swaps the file
        with patch.object(ui, 'verify_package', verify_then_swap):
            installed = self.prepare(self.downloads(genuine))
        self.assertEqual((installed.folder / 'runtime' / 'E7ADBShopRefresh.exe').read_text(), 'genuine engine')

    def test_cancel_during_unpacking_installs_nothing(self):
        flag = []
        real_unpack = ui.unpack

        def unpack_then_cancel(*args, **kwargs):
            staging = real_unpack(*args, **kwargs)
            flag.append(True)
            return staging
        with patch.object(ui, 'unpack', unpack_then_cancel), self.assertRaises(ui.Cancelled):
            self.prepare(self.downloads(), cancelled=lambda: bool(flag))
        self.assertEqual(self.folders(), ['E7 Secret Shop Refresh 0.2.8', 'data'])

    def test_relative_custom_engine_location_keeps_pointing_into_the_old_folder(self):
        (self.current / 'engine-location.ini').write_text('[engine]\ndirectory = custom-runtime\n')
        installed = self.prepare(self.downloads())
        config = configparser.ConfigParser(interpolation=None)
        config.read(installed.folder / 'engine-location.ini', encoding='utf-8')
        self.assertEqual(Path(config.get('engine', 'directory')), (self.current / 'custom-runtime').resolve())

    def test_environment_based_engine_location_is_copied_as_written(self):
        (self.current / 'engine-location.ini').write_text('[engine]\ndirectory = %USERPROFILE%\\E7 engine\n')
        installed = self.prepare(self.downloads())
        self.assertIn('%USERPROFILE%\\E7 engine', (installed.folder / 'engine-location.ini').read_text())

    def test_engine_location_rewrite_keeps_the_rest(self):
        (self.current / 'engine-location.ini').write_text('[engine]\ndirectory = custom-runtime\nnote = kept\n')
        installed = self.prepare(self.downloads())
        self.assertIn('note = kept', (installed.folder / 'engine-location.ini').read_text())

    @unittest.skipUnless(os.name == 'nt', 'Windows paths ignore case and a trailing backslash; Linux paths do not')
    def test_engine_location_rewrite_ignores_spelling(self):
        (self.current / 'engine-location.ini').write_text('[engine]\ndirectory = RUNTIME\\\n')
        installed = self.prepare(self.downloads(package(files={'engine-location.ini': DEFAULT_INI + '# new\n'})))
        self.assertIn('# new', (installed.folder / 'engine-location.ini').read_text())

    def test_work_folder_is_left_empty_and_a_busy_rename_is_retried(self):
        real, calls = Path.rename, []

        def rename(path, target):
            calls.append(target)
            if len(calls) < 3:
                raise PermissionError('scanner has it open')
            return real(path, target)
        with patch.object(Path, 'rename', rename), patch.object(ui.time, 'sleep'):
            installed = self.prepare(self.downloads())
        self.assertEqual(len(calls), 3)
        self.assertTrue((installed.folder / ui.EXE_NAME).exists())
        self.assertEqual(list(self.work.iterdir()), [])

    def test_discard_removes_only_the_new_versions_folder(self):
        installed = self.prepare(self.downloads())
        self.assertFalse(ui.discard(ui.Installed(self.current, '0.2.9')))
        self.assertTrue(ui.discard(ui.Installed(self.root / 'data', '0.2.9')) is False)
        self.assertTrue(ui.discard(installed))
        self.assertEqual(self.folders(), ['E7 Secret Shop Refresh 0.2.8', 'data'])

    def test_only_github_download_links_are_followed(self):
        allowed = ['https://github.com/x', 'https://objects.githubusercontent.com/x',
                   'https://release-assets.githubusercontent.com/x']
        refused = ['http://github.com/x', 'https://github.com.evil.example/x', 'https://evilgithubusercontent.com/x',
                   'https://example.com/x', 'file:///C:/x', 'ftp://github.com/x']
        self.assertEqual([ui._allowed_download(url) for url in allowed], [True] * 3)
        self.assertEqual([ui._allowed_download(url) for url in refused], [False] * 6)
        with self.assertRaises(ui.UpdateError):
            ui.urllib_open('https://example.com/x', {}, 1)
        handler = ui._GitHubOnlyRedirects()
        self.assertIsNone(handler.redirect_request(None, None, 302, 'Found', {}, 'https://example.com/zip'))

    def test_staging_cleanup_only_touches_its_own_folders(self):
        keep = self.root / 'E7 Secret Shop Refresh 0.2.8'
        ui.remove_staging(keep)
        self.assertTrue(keep.exists())


class OneClickSupportTests(unittest.TestCase):
    def test_only_the_packaged_windows_app_installs(self):
        self.assertTrue(ui.one_click_supported(True, 'nt'))
        self.assertFalse(ui.one_click_supported(False, 'nt'))
        self.assertFalse(ui.one_click_supported(True, 'posix'))

    def test_links_are_built_from_the_version(self):
        self.assertEqual(ui.asset_url('0.2.9', 'E7ShopRefresh-0.2.9.zip'), BASE + 'E7ShopRefresh-0.2.9.zip')
        self.assertEqual(ui.trusted_comment('0.2.9'), 'e7-secret-shop-refresh E7ShopRefresh-0.2.9.zip version 0.2.9')


class HandoverTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.new = self.data / 'E7 Secret Shop Refresh 0.2.9'
        self.new.mkdir()
        self.installed = ui.Installed(self.new, '0.2.9')

    def test_the_new_copy_confirms_with_the_right_token_only(self):
        token = ui.write_handover(self.data, from_version='0.2.8', from_folder=self.data / 'old', installed=self.installed)
        self.assertFalse(ui.handover_started(self.data, token))
        self.assertIsNone(ui.acknowledge_handover(self.data, 'wrong', self.new))
        self.assertIsNone(ui.acknowledge_handover(self.data, token, self.data / 'elsewhere'))
        self.assertIsNone(ui.acknowledge_handover(self.data, '', self.new))
        self.assertFalse(ui.handover_started(self.data, token))
        record = ui.acknowledge_handover(self.data, token, self.new)
        self.assertEqual((record['from_version'], record['version']), ('0.2.8', '0.2.9'))
        self.assertTrue(ui.handover_started(self.data, token))
        self.assertFalse(ui.handover_started(self.data, 'wrong'))

    def test_damaged_handover_file_is_ignored(self):
        (self.data / ui.HANDOVER_FILE).write_text('[1, 2')
        self.assertIsNone(ui.read_handover(self.data))
        self.assertIsNone(ui.acknowledge_handover(self.data, 'x', self.new))
        (self.data / ui.HANDOVER_FILE).write_text('{"token": 5}')
        self.assertIsNone(ui.read_handover(self.data))

    def test_launch_passes_the_token_and_a_fresh_one_file_environment(self):
        started = []

        def popen(command, **options):
            started.append((command, options))
            return 'process'
        with patch.dict(os.environ, {'E7_DATA_DIR': ''}):
            self.assertEqual(ui.launch(self.installed, 'abc', popen=popen, data_folder=self.data), 'process')
        command, options = started[0]
        self.assertEqual(command, [str(self.new / ui.EXE_NAME)])
        self.assertEqual(options['cwd'], str(self.new))
        self.assertEqual(options['env'][ui.TOKEN_VARIABLE], 'abc')
        self.assertEqual(options['env']['PYINSTALLER_RESET_ENVIRONMENT'], '1')

    def test_a_revoked_handover_cannot_be_taken_late(self):
        token = ui.write_handover(self.data, from_version='0.2.8', from_folder=self.data, installed=self.installed)
        self.assertTrue(ui.revoke_handover(self.data, token))
        self.assertIsNone(ui.acknowledge_handover(self.data, token, self.new))
        self.assertFalse(ui.handover_started(self.data, token))

    def test_a_handover_already_taken_is_not_revoked(self):
        token = ui.write_handover(self.data, from_version='0.2.8', from_folder=self.data, installed=self.installed)
        self.assertIsNotNone(ui.acknowledge_handover(self.data, token, self.new))
        self.assertFalse(ui.revoke_handover(self.data, token))
        self.assertTrue(ui.handover_started(self.data, token))

    def test_launch_pins_the_data_folder_only_when_asked(self):
        started = []

        def popen(command, **options):
            started.append(options['env'])
            return 'process'
        with patch.dict(os.environ, {'E7_DATA_DIR': ''}):
            os.environ.pop('E7_DATA_DIR')
            ui.launch(self.installed, 'abc', popen=popen)
            ui.launch(self.installed, 'abc', popen=popen, data_folder=self.data)
        self.assertNotIn('E7_DATA_DIR', started[0])
        self.assertEqual(started[1]['E7_DATA_DIR'], str(self.data.absolute()))

    def test_stopping_a_started_copy_stops_its_whole_process_tree(self):
        calls, process = [], SimpleNamespace(pid=4321, terminated=False)
        process.terminate = lambda: setattr(process, 'terminated', True)
        with patch.object(ui.os, 'name', 'nt'):
            ui.stop_process(process, run=lambda command, **_options: calls.append(command))
        self.assertTrue(calls[0][0].lower().endswith('system32\\taskkill.exe'))
        self.assertEqual(calls[0][1:], ['/T', '/F', '/PID', '4321'])
        self.assertTrue(process.terminated)

    def test_launch_failure_is_an_update_error(self):
        def popen(*_args, **_kwargs):
            raise OSError('blocked')
        with self.assertRaises(ui.UpdateError) as caught:
            ui.launch(self.installed, 'abc', popen=popen)
        self.assertEqual(caught.exception.reason, 'start')

    def test_shortcut_retargeting_passes_paths_by_environment(self):
        calls = []

        def run(command, **options):
            calls.append((command, options))
            return subprocess.CompletedProcess(command, 0, stdout='C:\\Users\\x\\Desktop\\E7.lnk\r\nnoise\r\n', stderr='')
        moved = ui.retarget_shortcuts('C:\\old\\E7 Secret Shop Refresh.exe', 'C:\\new\\E7 Secret Shop Refresh.exe', run=run)
        self.assertEqual(moved, ['C:\\Users\\x\\Desktop\\E7.lnk'])
        command, options = calls[0]
        # PureWindowsPath: the System32 path is a Windows path, checked the same way on any test machine.
        self.assertTrue(PureWindowsPath(command[0]).is_absolute(), 'never a powershell.exe found in the app folder')
        self.assertEqual(options['env']['E7_OLD_EXE'], 'C:\\old\\E7 Secret Shop Refresh.exe')
        self.assertNotIn('C:\\old', ' '.join(command), 'paths must not be pasted into the script')

        def broken(*_args, **_kwargs):
            raise OSError('no powershell')
        self.assertEqual(ui.retarget_shortcuts('a', 'b', run=broken), [])


class InstallableFlagTests(unittest.TestCase):
    NOW = 1_800_000_000.0

    def answer(self, assets):
        body = json.dumps(dict(tag_name='v0.2.9', draft=False, prerelease=False, assets=assets)).encode()
        return lambda *_args: uc.Response(200, {'etag': 'W/"1"'}, body)

    def test_signed_release_is_installable(self):
        assets = [{'name': 'E7ShopRefresh-0.2.9.zip'}, {'name': 'E7ShopRefresh-0.2.9.zip.minisig'},
                  {'name': 'E7Source-0.2.9.zip'}]
        result, state = uc.check('0.2.8', {}, now=self.NOW, fetch=self.answer(assets))
        self.assertTrue(result.installable)
        self.assertTrue(uc.cached_result('0.2.8', state).installable)
        result, _ = uc.check('0.2.8', state, now=self.NOW + 2 * 86400,
                             fetch=lambda *_args: uc.Response(304, {}))
        self.assertTrue(result.installable, '304 keeps what the full answer said')

    def test_release_without_signature_or_odd_assets_is_not(self):
        for assets in ([{'name': 'E7ShopRefresh-0.2.9.zip'}], [{'name': 'E7ShopRefresh-0.2.8.zip.minisig'},
                       {'name': 'E7ShopRefresh-0.2.9.zip'}], 'nope', [5, None], None, [{'name': ['x']}, {'name': 5}]):
            with self.subTest(assets=assets):
                result, state = uc.check('0.2.8', {'installable': True, 'latest': '0.2.8'}, now=self.NOW,
                                         fetch=self.answer(assets))
                self.assertFalse(result.installable)
                self.assertNotIn('installable', state)

    def test_current_version_is_never_installable(self):
        result = uc.cached_result('0.2.9', {'latest': '0.2.9', 'installable': True})
        self.assertFalse(result.installable)


if __name__ == '__main__':
    unittest.main()
