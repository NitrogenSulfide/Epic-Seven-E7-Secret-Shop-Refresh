import importlib.util
import configparser
import hashlib
import json
import math
import re
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import threading
import unittest
import ctypes
import shutil
import wave
from types import SimpleNamespace
from unittest.mock import patch, Mock

if os.name != "nt" and "winsound" not in sys.modules:
    # Lets patch("winsound.PlaySound") work off Windows; the GUI imports this stub.
    import e7_sound
    sys.modules["winsound"] = e7_sound
import e7_shop_refresh_gui as gui
from e7_setup import REFERENCE_NAMES
from e7_window_preview import GameWindow
PACKAGED_ASSETS = gui.ASSET_DIR
DEVICE_SCAN = gui.RefreshGui.refresh_devices
CONNECTION_CHECK = gui.RefreshGui._start_connection_check
CREDITS_AUTO = gui.RefreshGui._maybe_show_credits
BUILTIN_ASSETS = gui.PROJECT_DIR/'adb-assets/builtin-navigation'
if not BUILTIN_ASSETS.is_dir():
    BUILTIN_ASSETS = gui.PROJECT_DIR/'runtime/adb-assets/builtin-navigation'


class ProtocolTests(unittest.TestCase):
    def test_release_builder_stages_every_gui_module(self):
        # build_release.ps1 copies an explicit file list; a module missing
        # from it breaks the packaged GUI at startup.
        repo = Path(__file__).resolve().parent
        staged = set(re.findall(r"'(e7_[a-z_]+)\.py'", (repo/'build_release.ps1').read_text(encoding='utf-8')))
        seen, todo = set(), ['e7_shop_refresh_gui']
        while todo:
            name = todo.pop()
            if name in seen or not (repo/f'{name}.py').is_file():
                continue
            seen.add(name)
            todo += re.findall(r'^\s*(?:from|import)\s+(e7_[a-z_]+)', (repo/f'{name}.py').read_text(encoding='utf-8'), re.M)
        # e7_sound is the Linux sound fallback; Windows uses winsound.
        self.assertEqual(seen - staged - {'e7_sound'}, set())

    def test_navigation_evidence_is_shown_without_starting_a_gui(self):
        details, events = [], []
        app = SimpleNamespace(detail=SimpleNamespace(set=details.append), _event=lambda text, shown=None: events.append(text),
                              _set_compact_hint=lambda _: None,
                              stopping=False, stop_key_pressed=False,
                              status=SimpleNamespace(get=lambda: 'Ready'))
        gui.RefreshGui._handle_line(app, 'Navigation: Secret Shop screen verified.')
        self.assertEqual(details, ['Secret Shop screen verified.'])
        self.assertEqual(events, ['Navigation: Secret Shop screen verified.'])

    @patch.object(gui, 'STOP_KEY_REJECT_MASK', 0x4 | 0x10 | 0x20000)
    def test_physical_stop_key_mapping(self):
        self.assertEqual(gui.captured_stop_key("Escape", "\x1b"), "esc")
        self.assertEqual(gui.captured_stop_key("A", "A", 1), "a")
        for key in "1/,;'[]`":
            self.assertEqual(gui.captured_stop_key(key, key), key)
        for keysym, char, state in (("F1", "", 0), ("space", " ", 0),
                                   ("a", "\x01", 4), ("Escape", "\x1b", 0x10),
                                   ("a", "a", 0x20000), ("exclam", "!", 1)):
            with self.subTest(keysym=keysym):
                self.assertIsNone(gui.captured_stop_key(keysym, char, state))

    @patch.object(gui, 'STOP_KEY_REJECT_MASK', 0x4 | 0x10 | 0x20000)
    def test_windows_lock_flags_do_not_reject_stop_keys(self):
        for state in (0x8, 0x2, 0x20, 0x8 | 0x2 | 0x20):
            with self.subTest(state=state):
                self.assertEqual(gui.captured_stop_key("Escape", "\x1b", state), "esc")
                for key in gui.STOP_KEY_CHARACTERS:
                    self.assertEqual(gui.captured_stop_key(key, key, state), key)
                self.assertIsNone(gui.captured_stop_key("Escape", "\x1b", state | 0x10))
                self.assertIsNone(gui.captured_stop_key("a", "\x01", state | 0x4))

    def setUp(self):
        self.settings = gui.validate_settings("localhost:5555", "30", "0.3", "`", True, False)

    def drive(self, text):
        protocol = gui.EngineProtocol(self.settings)
        answers = []
        for char in text:
            answers.extend(protocol.feed(char))
        return answers

    def test_single_device_skips_selection(self):
        text = "when you finish reading, press enter to continue!\nLast Saved Setting:\nleave blank for yes, or type (yes/no): Launch in debug mode? leave bank for no (yes/no): Key: Enable randomize click (yes/no): Tap sleep(in seconds) Recommend - leave blank for 0.3 sec : Amount of skystone that you want to spend: Press enter to start!\nProgress:\npress enter to exit..."
        self.assertEqual(self.drive(text), ["", "no", "no", "`", "yes", "0.3", "30", "", ""])

    def test_multiple_devices_and_retried_device_prompt(self):
        self.assertEqual(self.drive("Device: Fail to connect, try again\nDevice: "), ["localhost:5555"] * 2)

    def test_debug_skips_key_random_and_budget(self):
        protocol = gui.EngineProtocol(gui.validate_settings("x", "30", "0.3", "esc", False, True))
        self.assertEqual(protocol.feed("Launch in debug mode? leave bank for no (yes/no): Tap sleep(in seconds) Recommend - leave blank for 0.3 sec : Press enter to start!"), ["yes", "0.3", ""])

    def test_invalid_values(self):
        for amount, delay, key in (("nan", "0.3", "esc"), ("inf", "0.3", "esc"), ("2", "0.3", "esc"), ("3.5", ".3", "esc"), ("12.0", ".3", "esc"), ("30", "-1", "esc"), ("30", "nan", "esc"), ("30", "0.3", "hello")):
            with self.assertRaises(ValueError):
                gui.validate_settings("x", amount, delay, key, False, False)

    def test_whole_budget_and_adjustable_jitter_validation(self):
        settings=gui.validate_settings('x','100','.3','esc',True,False,.1)
        self.assertIs(type(settings.budget),int)
        self.assertEqual((settings.budget,settings.tap_jitter),(100,.1))
        for jitter in (-.01,.11,float('nan'),float('inf')):
            with self.assertRaises(ValueError):gui.validate_settings('x','100','.3','esc',True,False,jitter)

    def test_optional_gold_cap_validation(self):
        for value, expected in ((None, None), ('', None), ('   ', None), ('0', 0), (184000, 184000)):
            with self.subTest(value=value):
                self.assertEqual(gui.validate_settings('x', 3, .3, 'esc', False, False, gold_cap=value).gold_cap, expected)
        for value in (-1, '1.5', 3.0, '1,000', 'abc', True):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'Gold budget'):
                gui.validate_settings('x', 3, .3, 'esc', False, False, gold_cap=value)

    def test_formatting(self):
        self.assertEqual(gui.duration_text("5536.52"), "1h 32m 16s")
        self.assertEqual(gui.number_text("7656000"), "7,656,000")
        self.assertEqual(gui.duration_text("nan"), "—")

    def test_debug_first_history_header_distinguishes_missing_zero_and_positive_counts(self):
        columns = ['Duration', 'Skystone spent', 'Gold spent', 'Covenant bookmark', 'Mystic medal', 'Friendship bookmark']
        for count in ('0', '1'):
            self.assertEqual(gui.history_mode({'Friendship bookmark': count}, columns), 'Debug')
        self.assertEqual(gui.history_mode({'Friendship bookmark': None}, columns), 'Normal')

    def test_unknown_history_schema_does_not_guess_mode(self):
        self.assertEqual(gui.history_mode({'Duration': '100'}, ['Duration']), 'Unknown')


FAKE = '''import sys, time
from pathlib import Path
def prompt(text, expected):
    print(text, end="", flush=True)
    actual = input()
    if actual != expected:
        print("Error: expected", repr(expected), "got", repr(actual), flush=True)
        sys.exit(9)
print("when you finish reading, press enter to continue!", flush=True)
assert input() == ""
prompt("leave blank for yes, or type (yes/no): ", "no")
prompt("Launch in debug mode? leave bank for no (yes/no): ", "no")
prompt("Key: ", "`")
prompt("Enable randomize click (yes/no): ", "yes")
prompt("Tap sleep(in seconds) Recommend - leave blank for 0.3 sec : ", "0.3")
prompt("Amount of skystone that you want to spend: ", "12")
print("Press enter to start!", flush=True)
assert input() == ""
print("Progress:", flush=True)
print("50% Cove: 1 Myst: 0", end="\\r", flush=True)
if "--stall" in sys.argv:
    time.sleep(30)
print("100% Cove: 1 Myst: 1", flush=True)
Path(sys.argv[1]).write_text("Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\\n10.3,12,464000,1,1\\n")
print("---Result---\\nCovenant bookmark:1\\nMystic medal:1\\nSkystone spent:12", flush=True)
prompt("press enter to exit...", "")
'''


class GuiTests(unittest.TestCase):
    def _answer_language_dialog(self, answer):
        """Run _choose_language('pt_BR') and answer the dialog it opens."""
        seen = {}
        def answer_when_open():
            dialogs = [w for w in self.app.winfo_children() if isinstance(w, gui.LanguageRestartDialog)]
            if not dialogs:
                self.app.after(20, answer_when_open)
                return
            dialog = dialogs[0]
            seen['texts'] = [dialog.cancel_button.cget('text'), dialog.restart_button.cget('text'),
                             str(dialog.restart_button.cget('style')), dialog.title()]
            (dialog.restart_button if answer == 'restart' else dialog.cancel_button).invoke()
        self.app.after(20, answer_when_open)
        self.app._choose_language('pt_BR')
        return seen

    def test_language_button_asks_in_the_new_language_and_cancel_keeps_everything(self):
        self.assertEqual(self.app.language_button.cget('text'), '🌐 EN')
        self.assertIn(self.app.language_button, self.app.settings_widgets)
        with patch.object(gui, 'relaunch_app') as relaunch:
            seen = self._answer_language_dialog('cancel')
        relaunch.assert_not_called()
        self.assertEqual(seen['texts'][:3], ['Cancelar', 'Reiniciar agora', 'Accent.TButton'])
        self.assertEqual(gui.load_language(self.gui_config), 'en')
        self.assertTrue(self.app.winfo_exists())
        self.assertEqual(self.app.start_button.cget('text'), 'Start Refresh')
        self.assertEqual(self.app.language_choice.get(), 'en')

    def test_language_restart_saves_the_choice_and_relaunches(self):
        destroyed = []
        with patch.object(gui, 'relaunch_app') as relaunch, \
                patch.object(self.app, 'destroy', side_effect=lambda: destroyed.append(True)):
            self._answer_language_dialog('restart')
        relaunch.assert_called_once_with()
        self.assertEqual(destroyed, [True])
        self.assertEqual(gui.load_language(self.gui_config), 'pt_BR')

    def test_language_restart_that_fails_keeps_the_window_open(self):
        with patch.object(gui, 'relaunch_app', side_effect=OSError('blocked')), \
                patch.object(gui.messagebox, 'showinfo') as info, \
                patch.object(self.app, 'destroy') as destroy:
            self._answer_language_dialog('restart')
        destroy.assert_not_called()
        info.assert_called_once()
        self.assertEqual(gui.load_language(self.gui_config), 'pt_BR')
        # Picking the open language again puts it back in the file.
        self.app._choose_language('en')
        self.assertEqual(gui.load_language(self.gui_config), 'en')

    def test_gold_placeholder_shows_only_while_the_box_is_empty(self):
        label = self.app.gold_placeholder
        self.assertEqual(label.cget('text'), 'No limit')
        self.app.gold_cap.set('')
        self.app.update_idletasks()
        self.assertTrue(label.winfo_manager())
        self.app.gold_cap.set('500000')
        self.assertFalse(label.winfo_manager())
        self.app.gold_cap.set('')
        self.assertTrue(label.winfo_manager())
        self.assertEqual(self.app.gold_cap.get(), '')
        self.app.gold_cap_entry.focus_force()
        self.app.update()
        self.app._update_gold_placeholder()
        self.app._set_controls(True)
        self.assertTrue(label.instate(['disabled']))
        self.assertTrue(label.winfo_manager())  # a disabled box shows "No limit" even with focus
        self.assertTrue(self.app.language_button.instate(['disabled']))
        self.app._set_controls(False)
        self.assertFalse(label.instate(['disabled']))

    def test_purchase_callouts_follow_counts_and_toggles(self):
        for name in ('purchase-covenant.wav', 'purchase-mystic.wav'):
            shutil.copyfile(PACKAGED_ASSETS / name, self.assets / name)
        self.app.run_settings = self.app._settings()
        def stats(cov, mys, refreshes=1, wait=True):
            self.app._handle_line('E7GUI_STATS ' + json.dumps(dict(refreshes=refreshes, skystone_spent=refreshes*3, covenant=cov, mystic=mys, friendship=0)))
            if not wait:
                return
            deadline = max(time.monotonic(), self.app._purchase_sound_free_at) + .1
            while time.monotonic() < deadline:  # queued clips play one after another
                self.app.update(); time.sleep(.01)
            played = [Path(call.args[0]).name for call in self.sound_mock.call_args_list]
            self.sound_mock.reset_mock()
            return played
        self.assertEqual(stats(0, 0), [])
        self.assertEqual(stats(1, 1, 2), ['purchase-covenant.wav', 'purchase-mystic.wav'])
        self.assertEqual(stats(1, 1, 3), [])  # unchanged counts stay quiet
        # Updates arriving close together queue rather than cut each other off.
        started = time.monotonic()
        stats(2, 1, 4, wait=False)
        self.assertEqual(stats(2, 2, 5), ['purchase-covenant.wav', 'purchase-mystic.wav'])
        self.assertGreaterEqual(time.monotonic() - started, gui.PURCHASE_SOUND_GAP_MS / 1000)
        # A callout still queued when the session finishes stays silent.
        stats(3, 3, 6, wait=False)
        self.app._finalized_run_id = self.app.run_id
        self.assertEqual(stats(3, 3, 6), [])
        self.app._finalized_run_id = None
        self.app.sound_mystic.set(False)
        self.assertEqual(stats(4, 4, 7), ['purchase-covenant.wav'])
        # Start/Stop SFX is a separate pill: turning it off keeps the callouts.
        self.app.sound_enabled.set(False)
        self.assertNotIn('disabled', self.app.sound_covenant_check.state())
        self.assertEqual(stats(5, 5, 8), ['purchase-covenant.wav'])
        self.app.sound_covenant.set(False)
        self.assertEqual(stats(6, 6, 9), [])
        self.app.sound_covenant.set(True)
        self.app._save_sound_preference()
        text = self.gui_config.read_text()
        self.assertIn('sound_mystic = False', text)
        self.assertIn('sound_covenant = True', text)
        self.assertIn('sound_enabled = False', text)
        self.app.sound_mystic.set(True); self.app._load_config()
        self.assertFalse(self.app.sound_mystic.get())
        self.assertTrue(self.app.sound_covenant.get())  # saved after the split: kept
        # An older file with Sounds off kept everything quiet; that holds once.
        self.app.sound_enabled.set(True)  # proves the file's Sounds-off is read first
        self.gui_config.write_text('[GUI]\nsound_enabled = False\nsound_covenant = True\nsound_mystic = True\n', encoding='utf-8')
        self.app._load_config()
        self.assertEqual((self.app.sound_covenant.get(), self.app.sound_mystic.get()), (False, False))
        self.app.sound_mystic.set(True); self.app._save_sound_preference(); self.app._load_config()
        self.assertTrue(self.app.sound_mystic.get())
        self.assertFalse(self.app.sound_enabled.get())

    def test_budget_boxes_take_whole_numbers_up_to_their_limits(self):
        self.assertFalse(any(hasattr(self.app, name) for name in ('budget_slider', 'budget_picks', 'budget_position')))
        for entry, var, maximum in ((self.app.budget_entry, self.app.budget, gui.MAX_BUDGET),
                                    (self.app.gold_cap_entry, self.app.gold_cap, gui.MAX_GOLD_CAP)):
            with self.subTest(maximum=maximum):
                var.set('')
                entry.insert('end', str(maximum))
                self.assertEqual(var.get(), str(maximum))
                entry.insert('end', '9')  # one digit too many is refused
                self.assertEqual(var.get(), str(maximum))
                var.set(''); entry.insert('end', '1.5'); entry.insert('end', '-')
                self.assertEqual(var.get(), '')
        self.app.budget.set('3000')
        self.assertIn('1,000 refreshes', self.app.budget_summary.get())
        self.app.budget.set('')
        self.assertIn('at least 3', self.app.budget_summary.get())
        self.app._set_controls(True)
        self.assertTrue(all(w.instate(['disabled']) for w in (self.app.budget_entry, self.app.gold_cap_entry, *self.app.mode_cards.values())))
        self.app._set_controls(False)

    def test_budgets_above_the_limits_are_refused_or_lowered_on_load(self):
        self.assertEqual(gui.validate_settings('x', gui.MAX_BUDGET, .3, 'esc', False, False, gold_cap=gui.MAX_GOLD_CAP).budget, 99_999)
        with self.assertRaisesRegex(ValueError, 'at most 99,999'):
            gui.validate_settings('x', gui.MAX_BUDGET + 1, .3, 'esc', False, False)
        with self.assertRaisesRegex(ValueError, '999,999,999'):
            gui.validate_settings('x', 3, .3, 'esc', False, False, gold_cap=gui.MAX_GOLD_CAP + 1)
        gui.CONFIG_FILE.write_text('[Settings]\nbudget = 250000\n', encoding='utf-8')
        gui.GUI_CONFIG_FILE.write_text('[GUI]\ngold_cap = 12345678901\n', encoding='utf-8')
        self.app._load_config()
        self.assertEqual((self.app.budget.get(), self.app.gold_cap.get()), ('99999', '999999999'))
        self.assertEqual([gui.clamp_saved_amount(v, 100) for v in ('', '7', ' 100 ', 'abc', '101', '0007', '9' * 5000)],
                         ['', '7', '100', 'abc', '100', '7', '100'])
        with self.assertRaisesRegex(ValueError, 'Gold budget'):
            gui.validate_settings('x', 3, .3, 'esc', False, False, gold_cap='9' * 5000)
        self.assertEqual(gui.validate_settings('x', 3, .3, 'esc', False, False, gold_cap='0000000000012').gold_cap, 12)
        self.assertEqual(gui.validate_settings('x', 3, .3, 'esc', False, False, gold_cap='0' * 5000 + '1').gold_cap, 1)
        self.assertEqual(gui.clamp_saved_amount('0' * 5000 + '1', 100), '1')
        check = gui.whole_number_up_to(50_000)
        self.assertEqual([check(v) for v in ('', '50000', '50001', '99999', '1.5')], [True, True, False, False, False])

    def test_settings_save_themselves_after_an_edit(self):
        def settle():
            deadline = time.monotonic() + gui.AUTOSAVE_DELAY_MS/1000 + .5
            while time.monotonic() < deadline:
                self.app.update(); time.sleep(.01)
        self.config.unlink(missing_ok=True)
        settle()  # startup alone writes nothing
        self.assertFalse(self.config.exists())
        self.assertEqual(self.app.setting_notice.get(), '')
        self.app.budget.set('450'); self.app.buy_friendship.set(True); self.app.stop_key.set('q')
        settle()
        text = self.config.read_text()
        self.assertIn('budget = 450', text); self.assertIn('stop_refresh_key = q', text)
        self.assertIn('buy_friendship = True', self.gui_config.read_text())
        self.assertEqual(self.app.setting_notice.get(), 'Settings saved.')
        # An unfinished budget keeps the last good one in the engine file.
        self.app.budget.set('2'); settle()
        self.assertIn('budget = 450', self.config.read_text())
        self.assertIn('Not saved yet', self.app.setting_notice.get())
        # Undoing the unfinished edit clears the notice.
        self.app.budget.set('450'); settle()
        self.assertEqual(self.app.setting_notice.get(), '')
        # No item chosen: neither file is written, so reopening keeps the old
        # choice, and choosing again needs no save.
        gui_before = self.gui_config.read_text()
        for var in (self.app.buy_covenant, self.app.buy_mystic, self.app.buy_friendship):
            var.set(False)
        settle()
        self.assertIn('Not saved yet', self.app.setting_notice.get())
        self.assertEqual(self.gui_config.read_text(), gui_before)
        self.app.buy_covenant.set(True); self.app.buy_mystic.set(True); self.app.buy_friendship.set(True); settle()
        self.assertEqual(self.app.setting_notice.get(), '')
        # A locked file is reported, never replaced with a partial one.
        self.app.budget.set('600')
        real_open = Path.open
        def locked(path, *args, **kwargs):
            if path == gui.CONFIG_FILE and 'w' not in (args[0] if args else kwargs.get('mode', 'r')):
                raise PermissionError('locked')
            return real_open(path, *args, **kwargs)
        with patch.object(Path, 'open', locked):
            settle()
        self.assertIn('could not be saved', self.app.setting_notice.get())
        self.assertIn('budget = 450', self.config.read_text())
        # Nothing is written while a session runs; Start saved its settings.
        self.app.process = Mock(); self.app.process.poll.return_value = None
        self.app.budget.set('900'); settle()
        self.assertIn('budget = 450', self.config.read_text())
        self.app.process = None
        # A mode card choice saves too.
        with patch.object(gui.RefreshGui, 'refresh_devices'):
            self.app.mode_label.set(gui.mode_label('Mouse')); self.app._select_control_mode()
            settle()
        self.assertIn('control_mode = Mouse', self.gui_config.read_text())
        # An unreadable preferences file is reported, never replaced.
        before = self.gui_config.read_text()
        real_open = Path.open
        def gui_locked(path, *args, **kwargs):
            if path == gui.GUI_CONFIG_FILE and 'w' not in (args[0] if args else kwargs.get('mode', 'r')):
                raise PermissionError('locked')
            return real_open(path, *args, **kwargs)
        self.app.buy_mystic.set(False)
        with patch.object(Path, 'open', gui_locked):
            settle()
        self.assertIn('could not be saved', self.app.setting_notice.get())
        self.assertEqual(self.gui_config.read_text(), before)
        # Closing right after an edit still saves it.
        self.app.budget.set('750')
        self.app._close()
        self.assertIn('budget = 750', self.config.read_text())
        self.app = gui.RefreshGui(); self.app.withdraw()  # tearDown destroys it

    def test_bom_settings_survive_opening_and_saving(self):
        # Notepad saved both files with a BOM. Startup must read them like save does, or the
        # GUI opens on defaults and the next save writes those defaults over the real values.
        self.config.write_text('﻿[Settings]\nbudget = 450\nstop_refresh_key = q\ntap_jitter = 0.07\n'
                               '\n[Engine]\nkeep = yes\n', encoding='utf-8')
        self.gui_config.write_text('﻿[GUI]\ncontrol_mode = ADB\ndevice = localhost:5555\ngold_cap = 300000\n',
                                   encoding='utf-8')
        self.app.destroy()
        self.app = gui.RefreshGui(); self.app.withdraw()
        self.assertEqual((self.app.budget.get(), self.app.stop_key.get(), self.app.gold_cap.get()),
                         ('450', 'q', '300000'))
        self.assertNotIn('could not', self.app.setting_notice.get())
        with patch.object(gui.messagebox, 'showerror') as error:
            self.assertIsNotNone(self.app.save_settings())
        error.assert_not_called()
        parser = configparser.ConfigParser()
        parser.read(self.config, encoding='utf-8-sig')
        self.assertEqual((parser.get('Settings', 'budget'), parser.get('Settings', 'stop_refresh_key'),
                          parser.get('Settings', 'tap_jitter'), parser.get('Engine', 'keep')),
                         ('450', 'q', '0.07', 'yes'))
        self.app.destroy()
        self.app = gui.RefreshGui(); self.app.withdraw()  # and the saved file opens the same way
        self.assertEqual((self.app.budget.get(), self.app.stop_key.get()), ('450', 'q'))

    def test_save_settings_keeps_other_keys_and_never_truncates_on_a_failed_read(self):
        # A BOM file (Notepad) with keys and a section the GUI does not own.
        self.config.write_text('﻿[Settings]\ntap_jitter = 0.07\nbudget = 120\n\n[Engine]\nkeep = yes\n',
                               encoding='utf-8')
        self.app.budget.set('450')
        with patch.object(gui.messagebox, 'showerror') as error:
            self.assertIsNotNone(self.app.save_settings())
        error.assert_not_called()
        parser = configparser.ConfigParser()
        parser.read(self.config, encoding='utf-8')
        self.assertEqual(parser.get('Settings', 'tap_jitter'), '0.07')
        self.assertEqual(parser.get('Settings', 'budget'), '450')
        self.assertEqual(parser.get('Engine', 'keep'), 'yes')
        # Locked for a moment (antivirus, the engine rewriting it): report it and leave the file alone.
        before = self.config.read_bytes()
        real_open = Path.open
        def locked(path, *args, **kwargs):
            if path == gui.CONFIG_FILE and 'w' not in (args[0] if args else kwargs.get('mode', 'r')):
                raise PermissionError('locked')
            return real_open(path, *args, **kwargs)
        self.app.budget.set('600')
        with patch.object(Path, 'open', locked), patch.object(gui.messagebox, 'showerror') as error:
            self.assertIsNone(self.app.save_settings())
        error.assert_called_once()
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse(self.config.with_suffix('.ini.tmp').exists())

    def test_friendship_toggle_persists_and_reports_current_points(self):
        self.assertFalse(self.app.buy_friendship.get())
        self.app.buy_friendship.set(True)
        settings=self.app.save_settings()
        self.assertTrue(settings.buy_friendship)
        self.app.buy_friendship.set(False);self.app._load_config()
        self.assertTrue(self.app.buy_friendship.get())
        self.app.run_settings=settings
        self.app._handle_line('E7GUI_STATS '+json.dumps(dict(refreshes=1,skystone_spent=3,covenant=1,mystic=1,friendship=2)))
        self.assertEqual(self.app.friendship.get(),'2')
        self.assertEqual(self.app.metric_captions[-1].cget('text'),'Friendship buys')
        self.assertIn('friendship',self.app.currency_images)
        self.assertEqual(len(self.app.metric_cards),5)
        self.app._handle_line('E7GUI_STOP_KEY '+json.dumps(dict(key='esc',status='ready',backend='Windows global hotkey')))
        with patch.object(self.app,'clipboard_clear'),patch.object(self.app,'clipboard_append') as copy:
            self.app._copy_diagnostics()
        self.assertIn('Buying: Covenant on · Mystic on · Friendship Points on',copy.call_args.args[0])
        self.assertIn('Friendship 2',copy.call_args.args[0])
        self.assertIn('esc · Windows global hotkey',copy.call_args.args[0])
        self.assertIn('Friendship buys: 2 (on)',self.app.diagnostics_summary.get())
        self.app._handle_line('E7GUI_STOP_KEY '+json.dumps(dict(key='esc',status='pressed',source='injected keyboard event',injected=True)))
        self.app._handle_line('E7GUI_STOP_KEY '+json.dumps(dict(key='esc',status='released')))
        self.assertIn('esc · released',self.app.diagnostics_summary.get())
        self.assertIn('injected keyboard event',self.app.diagnostics_summary.get())
        self.assertIn('Friendship buys: 2',self.app.progress_text.get())
        events=[self.app.activity.item(item)['values'][1] for item in self.app.activity.get_children()]
        self.assertIn('Friendship purchases: 2.',events)
        self.app._handle_line('Friendship points : 3')
        self.assertEqual(self.app.friendship.get(),'3')
        self.app._set_controls(True)
        self.assertTrue(self.app.friendship_check.instate(['disabled']))
        self.app._set_controls(False)
        self.assertFalse(self.app.friendship_check.instate(['disabled']))

    def test_calibration_keeps_skipped_items_skipped(self):
        self.app.buy_mystic.set(False);self.app.debug_mode.set(True)
        settings=self.app._settings()
        self.app._structured_adb=True
        with patch.object(gui.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='gui session v1; item choice v1')), \
             patch.object(gui.messagebox,'askyesno',return_value=True), \
             patch.object(gui,'launch_engine',side_effect=OSError('test: not launched')) as launch:
            self.app._begin_refresh(settings)
        launch.assert_called_once()
        self.assertTrue(self.app.run_settings.debug)
        self.assertEqual(self.app.run_settings.budget,100)
        self.assertFalse(self.app.run_settings.buy_mystic)
        self.assertTrue(self.app.run_settings.buy_covenant)
        self.assertIn('"buy_mystic": false',launch.call_args.args[0][-1])

    def test_friendship_rejects_old_engine_before_launch(self):
        self.app.buy_friendship.set(True)
        settings=self.app._settings()
        with patch.object(gui.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='gui session v1')) as verify,patch.object(gui,'launch_engine') as launch:
            self.app._begin_refresh(settings)
        self.assertIn('Friendship purchases need',self.app.connection_warning)
        launch.assert_not_called()
        self.assertEqual(verify.call_args.args[0][-1],'--verify')

    def test_gold_cap_persists_and_clears_without_changing_legacy_defaults(self):
        self.assertIsNone(self.app._settings().gold_cap)
        for value in ('1000000', '0', ''):
            with self.subTest(value=value):
                self.app.gold_cap.set(value)
                self.app._flush_autosave()
                self.app.gold_cap.set('123')
                self.app._load_config()
                self.assertEqual(self.app.gold_cap.get(), value)
        self.app.gold_cap.set('100')
        self.app.gold_cap_entry.insert('end', '.5')
        self.assertEqual(self.app.gold_cap.get(), '100')
        self.app._set_controls(True)
        self.assertTrue(self.app.gold_cap_entry.instate(['disabled']))

    def test_capped_adb_requires_capability_and_structured_session(self):
        self.app.gold_cap.set('0')
        settings = self.app._settings()
        for capabilities, structured, warning in (('gui session v1; gold limit v10', True, 'gold limit v1'),
                                                 ('gold limit v1', False, 'GUI session support')):
            with self.subTest(capabilities=capabilities), patch.object(gui, 'launch_engine') as launch, \
                 patch.object(gui.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=capabilities)):
                self.app._structured_adb = structured
                self.app._begin_refresh(settings)
                self.assertIn(warning, self.app.connection_warning)
                launch.assert_not_called()

    def test_capped_adb_shows_engine_stop_reason_after_exit(self):
        for reason, enabled in (('Gold limit reached: next buy would cost 184,000', True),
                                ('Gold limit reached: 920,000 of 1,000,000 spent', False)):
            with self.subTest(reason=reason, sound_enabled=enabled):
                self.check_gold_stop(reason, enabled)
        self.app.gold_cap.set('')
        with patch.object(gui, 'launch_engine', side_effect=OSError('fake launch')) as launch:
            self.app._begin_refresh(self.app._settings())
        self.assertNotIn('gold_cap', json.loads(launch.call_args.args[0][-1]))

    def check_gold_stop(self, reason, sound_enabled):
        self.app._structured_adb = True
        self.app.gold_cap.set('0')
        self.app.sound_enabled.set(sound_enabled)
        self.sound_mock.reset_mock()
        self.fake.write_text(
            'import sys, json\n'
            'if sys.argv[1:] == ["--verify"]:\n'
            '    print("E7 engine: gui session v1; gold limit v1"); sys.exit(0)\n'
            'assert sys.argv[1] == "--gui-session" and json.loads(sys.argv[2])["gold_cap"] == 0\n'
            'print("E7GUI_STARTED")\n'
            f'print("E7GUI_GOLD_LIMIT_REACHED " + json.dumps({{"reason": {reason!r}}}))\n'
            'print("---Result---")\n')
        self.app._begin_refresh(self.app._settings())
        self.pump_until(lambda: self.app._finalized_run_id == self.app.run_id)
        self.assertEqual(self.app.status.get(), 'Stopped')
        self.assertIsNone(self.app._mouse_failure)
        self.assertEqual(self.app.detail.get(), reason)
        self.assertFalse(self.app.stop_key_pressed)
        sounds = [Path(call.args[0]).name for call in self.sound_mock.call_args_list]
        self.assertEqual(sounds, ['start.wav', 'end.wav'] if sound_enabled else [])

    def _eta_stats(self, count):
        return 'E7GUI_STATS '+json.dumps(dict(refreshes=count, skystone_spent=count*3,
                                             covenant=0, mystic=0, friendship=0))+'\n'

    def test_eta_uses_reader_times_preserves_batching_pause_and_final_scan(self):
        for mode in ('Mouse', 'ADB'):
            with self.subTest(mode=mode):
                self.app.control_mode.set(mode)
                self.app.run_settings = gui.validate_settings('fixture', '31', '.3', '`', True, False)
                self.app.session_estimate.reset(31, enabled=True)
                self.app._session_started = True
                self.app.finished = False
                self.app.status.set('Running')
                for count in range(1, 5):
                    self.app.log_queue.put((self.app.run_id, 'output', (self._eta_stats(count), count*10)))
                with patch.object(self.app, '_append_log', wraps=self.app._append_log) as log:
                    self.app._drain_log_queue()
                self.assertEqual(log.call_count, 1)
                self.assertIn('~1m 00s', self.app.remaining_time.get())
                self.app._handle_line('E7GUI_MOUSE_PAUSED {"reason":"Covered"}', observed_at=45)
                self.app._update_remaining_time(100)
                self.assertIn('Paused · ~0m 55s', self.app.remaining_time.get())
                self.app._handle_line('E7GUI_MOUSE_RESUMED', observed_at=145)
                self.app._handle_output(self._eta_stats(5), observed_at=150)
                self.assertIn('~0m 50s', self.app.remaining_time.get())
                self.app._handle_output(self._eta_stats(10), observed_at=200)
                self.assertIn('Finishing final scan', self.app.remaining_time.get())
                self.app._handle_line('---Result---')
                self.assertEqual(self.app.remaining_time.get(), 'Time remaining: Complete')

    def test_eta_stays_stopped_and_new_run_starts_estimating(self):
        self.app.run_settings = self.app._settings()
        self.app.session_estimate.reset(12, enabled=True)
        self.app._session_started = True
        self.app._update_remaining_time()
        self.assertIn('Estimating', self.app.remaining_time.get())
        with patch.object(self.app, 'after'):
            self.app._handle_line('Shop refresh terminated!')
        self.app._handle_output(self._eta_stats(4))
        self.app._handle_line('---Result---')
        self.assertIn('Session stopped', self.app.remaining_time.get())
        self.app.finished = self.app.stop_key_pressed = False
        self.app.session_estimate.reset(12, enabled=True)
        self.app._update_remaining_time()
        self.assertIn('Estimating', self.app.remaining_time.get())

    def test_eta_unavailable_for_legacy_percent_and_calibration(self):
        self.app.run_settings = self.app._settings()
        self.app.session_estimate.reset(12, enabled=True)
        self.app._session_started = True
        self.app._handle_line('50% Cove: 0 Myst: 0')
        self.app._update_remaining_time()
        self.assertIn('Unavailable with this engine', self.app.remaining_time.get())
        self.app.run_settings = gui.validate_settings('fixture', '100', '.3', 'esc', True, True)
        self.app._update_remaining_time()
        self.assertIn('Unavailable during calibration', self.app.remaining_time.get())

    def test_open_logs_uses_current_session_and_handles_missing_folder(self):
        with patch.object(gui.os, 'startfile', create=True) as open_folder:
            self.app.control_mode.set('Mouse')
            self.app._open_logs_folder()
            self.assertEqual(open_folder.call_args.args[0], str((self.root/'mouse-session-logs').resolve()))
            self.assertTrue((self.root/'mouse-session-logs').is_dir())
            self.app.control_mode.set('ADB')
            self.app._open_logs_folder()
            self.assertEqual(open_folder.call_args.args[0], str((self.root/'input-session-logs').resolve()))
            self.app._session_log_path = self.root/'mouse-session-logs'/'latest.log'
            self.app._open_logs_folder()
            self.assertEqual(open_folder.call_args.args[0], str(self.app._session_log_path.parent.resolve()))

    def test_open_logs_disabled_during_mouse_run_but_available_for_adb(self):
        self.app.process = Mock()
        self.app.process.poll.return_value = None
        with patch.object(gui.os, 'startfile', create=True) as open_folder:
            self.app.control_mode.set('Mouse')
            self.app._set_controls(True)
            self.assertTrue(self.app.open_logs_button.instate(['disabled']))
            self.app._open_logs_folder()
            open_folder.assert_not_called()
            self.app.control_mode.set('ADB')
            self.app._set_controls(True)
            self.app._open_logs_folder()
            self.assertFalse(self.app.open_logs_button.instate(['disabled']))
            open_folder.assert_called_once()
        self.app.process = None

    def test_open_logs_failure_is_reported_without_starting_an_engine(self):
        with patch.object(gui.os, 'startfile', create=True, side_effect=OSError('Fixture failure')), patch.object(gui.messagebox, 'showerror') as error:
            self.app._open_logs_folder()
        self.assertIn('Fixture failure', error.call_args.args[1])
        self.assertIsNone(self.app.process)

    def test_same_second_exports_suggest_distinct_names_and_preserve_first_workbook(self):
        self.history.write_text('Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n10,3,0,0,0\n')
        names = []
        def save(**options):
            names.append(options['initialfile'])
            return str(self.root/options['initialfile'])
        with patch.object(gui.time, 'strftime', return_value='2026-10-07_09-15-04'), patch.object(gui.filedialog, 'asksaveasfilename', side_effect=save):
            self.app._export_history()
            first = (self.root/names[0]).read_bytes()
            self.history.write_text('Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n20,6,0,0,0\n')
            self.app._export_history()
        self.assertNotEqual(names[0], names[1])
        self.assertEqual((self.root/names[0]).read_bytes(), first)
        self.assertNotEqual((self.root/names[1]).read_bytes(), first)
        self.assertTrue(all('2026-10-07_09-15-04' in name for name in names))

    def test_trace_checkbox_is_separate_persisted_and_locked_during_session(self):
        self.assertFalse(self.app.trace_input.get())
        self.app.trace_check.invoke()
        self.assertTrue(self.app._settings().trace_input)
        self.assertFalse(self.app.debug_mode.get())
        self.app.trace_input.set(False)
        self.app._load_config()
        self.assertTrue(self.app.trace_input.get())
        for mode in ('Mouse', 'ADB'):
            self.app.control_mode.set(mode)
            self.app._set_controls(True)
            self.assertTrue(self.app.trace_check.instate(['disabled']))
            self.app._set_controls(False)
            self.assertFalse(self.app.trace_check.instate(['disabled']))

    def test_split_trace_event_is_formatted_once_and_copied(self):
        from e7_input_trace import TRACE_PREFIX
        message = TRACE_PREFIX+json.dumps(dict(kind='delay', action='refresh dialog', baseline_ms=300,
                                               requested_ms=323, elapsed_ms=325, interrupted=False))+'\n'
        self.app._handle_output(message[:21])
        self.app._handle_output(message[21:])
        self.assertEqual(self.app.raw_output.count('[Timing] refresh dialog'), 1)
        with patch.object(self.app, 'clipboard_clear'), patch.object(self.app, 'clipboard_append') as copy:
            self.app._copy_diagnostics()
        self.assertIn('requested=323.0ms, measured=325.0ms', copy.call_args.args[0])

    def test_export_includes_all_rows_beyond_recent_view(self):
        total = gui.HISTORY_VIEW_LIMIT + 5
        self.history.write_text('Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n' + '10,3,0,0,0\n'*total)
        self.app.refresh_history()
        self.assertEqual(len(self.app.history.get_children()), gui.HISTORY_VIEW_LIMIT)
        destination = self.root / 'all-sessions.xlsx'
        with patch.object(gui.filedialog, 'asksaveasfilename', return_value=str(destination)), patch.object(gui, 'export_sessions') as export:
            self.app._export_history()
        self.assertEqual(len(export.call_args.args[1]), total)
        self.assertIn(f'all {total}', self.app.history_notice.get())

    def test_structured_adb_stop_sends_stop_without_immediate_termination(self):
        self.start_fake(stall=True)
        self.pump_until(lambda: self.app._session_started)
        self.app._graceful_stop = True
        with patch.object(self.app.process_tree, 'stop') as terminate, patch.object(self.app.process.stdin, 'write') as write:
            self.app.stop_refresh()
        write.assert_called_once_with('STOP\n')
        terminate.assert_not_called()

    def test_main_header_has_version_github_and_bug_buttons(self):
        self.assertIn(gui.APP_VERSION, self.app.version_button.cget('text'))
        self.assertIsNotNone(self.app.coffee_button)
        self.assertIsNotNone(self.app.star_button)
        self.assertFalse(hasattr(self.app, 'follow_button'))
        self.assertIsNotNone(self.app.bug_button)
        self.assertIsNotNone(self.app.about_button)

    def test_spending_card_tracks_budget_without_rewriting_session_total(self):
        self.app.budget.set('100')
        self.assertEqual(self.app.spent_display.get(),'0 / 100')
        self.app.run_settings=self.app._settings()
        for refreshes in (0,1,2):
            self.app._handle_line('E7GUI_STATS '+gui.json.dumps(dict(refreshes=refreshes,skystone_spent=refreshes*3,covenant=0,mystic=0,friendship=0)))
            self.assertEqual(self.app.spent_display.get(),f'{refreshes*3} / 100')
        self.app.budget.set('200')
        self.assertEqual(self.app.spent_display.get(),'6 / 100')
        self.app._handle_line('Skystone spent: 9')
        self.assertEqual(self.app.spent_display.get(),'9 / 100')

    def test_legacy_whole_float_budget_loads_as_integer(self):
        self.config.write_text('[Settings]\nbudget = 100.0\n')
        self.app._load_config()
        self.assertEqual(self.app.budget.get(),'100')
        self.assertIs(type(self.app._settings().budget),int)

    def test_slider_persists_and_disables_with_toggle_debug_and_session(self):
        self.app.tap_jitter.set(.1);self.app._update_tap_jitter()
        self.assertIn('±0.10s',self.app.tap_jitter_text.get())
        self.app.save_settings()
        self.app.tap_jitter.set(0);self.app._load_config()
        self.assertEqual(self.app._settings().tap_jitter,.1)
        self.app.random_offset.set(False)
        self.assertTrue(self.app.tap_jitter_slider.instate(['disabled']))
        self.app.random_offset.set(True);self.app.debug_mode.set(True)
        self.assertTrue(self.app.tap_jitter_slider.instate(['disabled']))
        self.app.debug_mode.set(False);self.app._set_controls(True)
        self.assertTrue(self.app.tap_jitter_slider.instate(['disabled']))
        self.app._set_controls(False)
        self.assertFalse(self.app.tap_jitter_slider.instate(['disabled']))
        self.app.tap_sleep.set('.04')
        self.assertIn('±0.02s',self.app.tap_jitter_text.get())
        self.assertEqual(self.app.tap_jitter.get(),.1)

    def test_slider_keyboard_steps_are_bounded(self):
        self.app.tap_jitter.set(.09)
        for _ in range(3):self.app._step_tap_jitter(.01)
        self.assertEqual(self.app.tap_jitter.get(),.1)
        for _ in range(15):self.app._step_tap_jitter(-.01)
        self.assertEqual(self.app.tap_jitter.get(),0)

    def test_clear_history_archives_exact_csv_and_new_sessions_reload(self):
        original=b'Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\r\n60,3,0,0,0\r\n'
        self.history.write_bytes(original);self.app.refresh_history()
        with patch.object(gui.messagebox,'askyesno',return_value=True):self.app.clear_history_button.invoke()
        archives=list((self.history.parent/'archive').glob('*.csv'))
        self.assertEqual(len(archives),1)
        self.assertEqual(archives[0].read_bytes(),original)
        self.assertEqual(self.history.read_bytes(),original.splitlines(keepends=True)[0])
        self.assertEqual(len(self.app.history.get_children()),0)
        with self.history.open('a') as file:file.write('90,6,280000,0,1\n')
        self.app._poll_history()
        self.assertEqual(len(self.app.history.get_children()),1)

    def test_clear_history_cancel_active_session_and_write_failure_preserve_csv(self):
        original=b'Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n60,3,0,0,0\n'
        self.history.write_bytes(original);self.app.refresh_history()
        with patch.object(gui.messagebox,'askyesno',return_value=False):self.app._clear_history()
        self.app.process=Mock();self.app.process.poll.return_value=None
        with patch.object(gui.messagebox,'askyesno') as ask:self.app._clear_history();ask.assert_not_called()
        self.app.process=None
        with patch.object(gui.messagebox,'askyesno',return_value=True),patch.object(Path,'replace',side_effect=OSError('fixture failure')),patch.object(gui.messagebox,'showerror'):
            self.app._clear_history()
        self.assertEqual(self.history.read_bytes(),original)

    def test_activity_semantic_colors_survive_theme_switch(self):
        for text,tag in (('Covenant purchases: 1.','covenant'),('Mystic purchases: 1.','mystic'),('Engine launch failed.','error'),('Stop requested.','warning'),('Refresh ended. Recording session results.','success')):
            self.app._event(text)
            self.assertEqual(self.app.activity.item(self.app.activity.get_children()[-1],'tags'),(tag,))
        for dark in (True,False):
            self.app.dark_mode.set(dark);self.app._apply_theme()
            self.assertNotEqual(self.app.activity.tag_configure('mystic','foreground'),self.app.activity.tag_configure('covenant','foreground'))

    def test_compact_settings_details_expand_without_covering_controls(self):
        self.assertFalse(self.app.details_expanded)
        self.app._toggle_settings_details()
        self.assertTrue(self.app.details_expanded)
        self.assertGreater(int(self.app.settings_details.grid_info()['row']),int(self.app.details_button.grid_info()['row']))
        self.app._toggle_settings_details()
        self.assertFalse(self.app.details_expanded)

    def test_minimal_avatar_button_uses_supplied_art(self):
        from e7_appearance import avatar_icon
        image=avatar_icon(self.app,PACKAGED_ASSETS,28)
        self.assertIsNotNone(image)
        self.assertEqual((image.width(),image.height()),(28,28))

    def test_randomization_labels_explain_recommendation_and_timing(self):
        self.assertIn('(recommended)', self.app.random_check.cget('text'))
        self.assertIn('(only in ADB mode)', self.app.debug_check.cget('text'))
        self.assertIn('0.10', self.app.tap_timing_hint.cget('text'))
        self.assertIn('half', self.app.tap_timing_hint.cget('text'))

    def test_mouse_disables_and_clears_debug_after_mode_change_and_session(self):
        for mode in ('Mouse',):
            self.app.control_mode.set('ADB'); self.app._change_control_mode()
            self.app.debug_check.invoke()
            self.assertTrue(self.app.debug_mode.get())
            self.app.control_mode.set(mode); self.app._change_control_mode()
            self.assertFalse(self.app.debug_mode.get())
            self.assertTrue(self.app.debug_check.instate(['disabled']))
            self.app.debug_check.invoke()
            self.assertFalse(self.app.debug_mode.get())
            self.app._set_controls(True); self.app._set_controls(False)
            self.assertTrue(self.app.debug_check.instate(['disabled']))
        self.app.control_mode.set('ADB'); self.app._change_control_mode()
        self.assertFalse(self.app.debug_check.instate(['disabled']))
        self.app.debug_check.invoke()
        self.assertTrue(self.app.debug_mode.get())
        self.app._set_controls(True)
        self.assertTrue(self.app.debug_check.instate(['disabled']))
        self.app._set_controls(False)
        self.assertFalse(self.app.debug_check.instate(['disabled']))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fake = self.root / "fake_engine.py"
        self.fake.write_text(FAKE)
        self.fake.with_suffix('.sha256').write_text(hashlib.sha256(self.fake.read_bytes()).hexdigest())
        references = self.root / 'adb-assets/gui-navigation'
        references.mkdir(parents=True)
        for name in ('menu-secret-shop.png', 'shop-title.png', 'refresh-label.png'):
            (references/name).write_bytes(b'Fake-engine fixture; not a game reference')
        self.config = self.root / "ADBconfig.ini"
        self.gui_config = self.root / "ShopRefreshGUI.ini"
        # Legacy fake-engine tests explicitly exercise the ADB transport.
        self.gui_config.write_text('[GUI]\ncontrol_mode = ADB\ndevice = localhost:5555\n', encoding='utf-8')
        self.assets = self.root / 'assets'
        self.assets.mkdir()
        for name in ('start.wav', 'end.wav', 'attention.wav', 'friendship-points-heart.png'):
            shutil.copyfile(PACKAGED_ASSETS / name, self.assets / name)
        self.history = self.root / "history.csv"
        def connected(app, settings):
            app._checking_connection = True
            app._complete_connection_check(app._connection_check_id, settings,
                gui.ConnectionCheck((settings.device,), '', '', True))
        self.patches = [patch.object(gui, "APP_DIR", self.root), patch.object(gui, "CONFIG_FILE", self.config), patch.object(gui, "GUI_CONFIG_FILE", self.gui_config), patch.object(gui, "ASSET_DIR", self.assets), patch.object(gui, "HISTORY_FILE", self.history), patch.object(gui, "ENGINE_EXE", self.fake), patch.object(gui.RefreshGui, "refresh_devices", lambda _: None), patch.object(gui.RefreshGui, '_start_connection_check', connected), patch("winsound.PlaySound"), patch.object(gui.window_state, "flash_taskbar", return_value=False), patch.object(gui,"release_native_button"),
            # Hermetic theme: never follow this PC's real Windows light/dark setting.
            patch.object(gui.system_theme, 'windows_prefers_dark', return_value=None),
            # These tests cover the Windows ADB/Mouse GUI on every platform.
            patch.object(gui, "CONTROL_MODES", ("ADB", "Mouse")), patch.object(gui, "DEFAULT_CONTROL_MODE", "Mouse")]
        for p in self.patches:
            p.start()
        self.credits_auto_patch = patch.object(gui.RefreshGui, '_maybe_show_credits', lambda _: None)
        self.credits_auto_patch.start()
        import winsound
        self.sound_mock = winsound.PlaySound
        self.flash_mock = gui.window_state.flash_taskbar
        self.app = gui.RefreshGui()
        self.app.withdraw()

    def _settle_layout(self, timeout=2.0):
        """Run Tk until the debounced dashboard layout (35 ms) has been applied.

        compact_history and where History sits are only current after it ran;
        a slow machine can otherwise check them between the resize and the layout.
        """
        deadline = time.monotonic() + timeout
        self.app.update()
        while self.app._layout_job is not None and time.monotonic() < deadline:
            time.sleep(.01)
            self.app.update()
        self.assertIsNone(self.app._layout_job, 'the dashboard layout never settled')

    def _resize(self, width, height):
        self.app.geometry(f'{width}x{height}')
        self._settle_layout()
        self.assertEqual((self.app.winfo_width(), self.app.winfo_height()), (width, height),
                         'the window manager did not apply the test size')

    def test_close_with_a_pending_timer_on_a_child_widget(self):
        # A tooltip waits on its own button (button.after). Closing then must not
        # delete that timer's Tcl command twice ("can't delete Tcl command").
        widget = self.app
        while widget.winfo_children():
            widget = widget.winfo_children()[0]
        self.assertIsNot(widget, self.app)
        widget.after(60000, lambda: None)
        self.app.destroy()
        self.app = gui.RefreshGui()
        self.app.withdraw()

    def tearDown(self):
        self.credits_auto_patch.stop()
        if self.app.process and self.app.process.poll() is None:
            self.app.process.kill()
            self.app.process.wait(timeout=5)
        self.app.destroy()
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def pump_until(self, predicate, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.update()
            if predicate():
                return
            time.sleep(0.01)
        self.fail(f"Timed out: {self.app.status.get()}\n{self.app.raw_output}")

    def test_missing_references_opens_setup_without_launching_engine(self):
        (self.root/'adb-assets/gui-navigation/menu-secret-shop.png').unlink()
        with patch.object(gui, 'launch_engine') as launch:
            self.app.start_button.invoke()
        launch.assert_not_called()
        self.assertIsNone(self.app.process)
        self.assertEqual(self.app.status.get(), 'Setup required')
        self.assertIsNotNone(self.app.setup_window)
        self.assertIn('Screenshots stay private', self.app.setup_window.notice.get())
        self.app.setup_window.close()

    def use_fresh_builtin_references(self):
        for name in REFERENCE_NAMES:
            (self.root/'adb-assets/gui-navigation'/name).unlink()
        shutil.copytree(BUILTIN_ASSETS,self.root/'adb-assets/builtin-navigation')

    def test_fresh_install_uses_builtin_recognition_without_setup(self):
        self.use_fresh_builtin_references()
        self.start_fake()
        self.pump_until(lambda:self.app.status.get() == 'Finished')
        self.assertIsNone(self.app.setup_window)
        self.assertFalse((self.root/'setup-captures').exists())

    def test_recognition_failure_offers_setup_only_after_engine_exits(self):
        self.use_fresh_builtin_references()
        self.fake.write_text('print("E7GUI_SETUP_REQUIRED Cannot recognize shop",flush=True)\nraise SystemExit(3)\n')
        self.fake.with_suffix('.sha256').write_text(hashlib.sha256(self.fake.read_bytes()).hexdigest())
        self.start_fake()
        self.pump_until(lambda:self.app.setup_window is not None)
        self.assertEqual(self.app.process.poll(),3)
        self.assertEqual(self.app.status.get(),'Setup required')
        self.assertEqual(self.app.spent.get(),'—')
        with patch.object(gui,'launch_engine') as launch:
            self.app.start_button.invoke()
        launch.assert_not_called()
        self.app.setup_window.close()

    def test_stop_suppresses_pending_recognition_setup(self):
        self.use_fresh_builtin_references()
        self.fake.write_text('import time\nprint("E7GUI_SETUP_REQUIRED Cannot recognize shop",flush=True)\ntime.sleep(30)\n')
        self.start_fake()
        self.pump_until(lambda:self.app._recognition_setup_needed)
        self.assertIsNone(self.app.setup_window)
        self.app.stop_refresh()
        self.pump_until(lambda:self.app.status.get() == 'Stopped')
        self.assertIsNone(self.app.setup_window)

    def test_late_recognition_output_still_offers_setup_once(self):
        self.use_fresh_builtin_references()
        self.fake.write_text('raise SystemExit(3)\n')
        self.fake.with_suffix('.sha256').write_text(hashlib.sha256(self.fake.read_bytes()).hexdigest())
        self.start_fake()
        self.pump_until(lambda:self.app.status.get() == 'Needs attention')
        self.app._handle_line('E7GUI_SETUP_REQUIRED Late fixture output')
        self.pump_until(lambda:self.app.setup_window is not None)
        window = self.app.setup_window
        self.app._handle_line('E7GUI_SETUP_REQUIRED Late fixture output')
        self.app.update()
        self.assertIs(self.app.setup_window,window)
        window.close()

    def test_supplied_backgrounds_render_in_both_themes(self):
        import e7_appearance
        if e7_appearance.Image is None:
            self.skipTest('Source launch has no Pillow; packaged EXE must include it')
        self.app.destroy()
        with patch.object(gui, 'ASSET_DIR', PACKAGED_ASSETS):
            self.app = gui.RefreshGui()
        self.app.deiconify()
        self.app.update()
        self.assertEqual(set(self.app.scenery.sources), {False, True})
        for dark in (False, True):
            self.app.dark_mode.set(dark)
            self.app._apply_theme()
            self.app.update()
            self.app.scenery.render()
            self.assertTrue(self.app.scenery.layer.cget('image'))
            self.assertTrue(any(high > low for low, high in self.app.scenery.backdrop.getextrema()))

    def test_setup_completion_requires_another_explicit_start(self):
        (self.root/'adb-assets/gui-navigation/menu-secret-shop.png').unlink()
        self.app.start_button.invoke()
        wizard = self.app.setup_window
        def capture(adb, device, path):
            path.write_bytes(b'Fixture screenshot; not a real game frame')
        def prepare(engine, runtime, captures):
            (runtime/'adb-assets/gui-navigation/menu-secret-shop.png').write_bytes(b'Fixture reference')
        with patch('e7_setup.capture_frame', capture), patch('e7_setup.prepare_captured_references', prepare), patch.object(gui, 'launch_engine') as launch:
            wizard.home_button.invoke()
            self.pump_until(lambda: not wizard.busy)
            self.assertFalse(wizard.shop_button.instate(['disabled']))
            wizard.shop_button.invoke()
            self.pump_until(lambda: not wizard.busy)
        launch.assert_not_called()
        self.assertIsNone(self.app.process)
        self.assertEqual(self.app.status.get(), 'Ready')
        wizard.close()

    def start_fake(self, stall=False):
        real_popen = subprocess.Popen
        def fake_popen(*args, **kwargs):
            return real_popen([sys.executable, "-u", str(self.fake), str(self.history)] + (["--stall"] if stall else []), **kwargs)
        with patch.object(gui.subprocess, "Popen", fake_popen):
            self.app.start_button.invoke()

    def test_fresh_defaults_match_owner_test_settings(self):
        settings = self.app._settings()
        self.assertEqual((settings.budget, settings.tap_sleep, settings.stop_key, settings.random_offset),
                         (12.0, 0.3, "`", True))

    def choose_mouse_fixture(self):
        self.app.control_mode.set('Mouse')
        self.app._change_control_mode()
        target=GameWindow(123,456,'Epic Seven',(0,0,1920,1080))
        self.app.mouse_windows={target.label:target}
        self.app.mouse_target.set(target.label)
        self.app._select_mouse_window()
        return target

    def test_retired_preview_preference_loads_as_mouse_without_starting(self):
        gui.GUI_CONFIG_FILE.write_text('[GUI]\ncontrol_mode = Mouse (preview)\n', encoding='utf-8')
        with patch.object(gui, 'launch_engine') as launch, patch.object(gui, 'activate_native_target') as activate:
            self.app._load_config()
            self.assertEqual(self.app.control_mode.get(), 'Mouse')
            self.assertEqual(tuple(self.app.mode_box.cget('values')), ('ADB · emulators', 'Mouse · emulators, takes over your pointer'))
            self.assertFalse(hasattr(self.app, '_start_mouse_preview'))
            self.assertIsNone(self.app.process)
            launch.assert_not_called(); activate.assert_not_called()

    def test_fresh_settings_default_to_mouse_without_adb_or_game_input(self):
        gui.GUI_CONFIG_FILE.unlink()
        with patch.object(gui.RefreshGui,'refresh_devices') as scan, \
                patch.object(gui,'check_connection') as adb, patch.object(gui,'activate_native_target') as activate, \
                patch.object(gui,'launch_engine') as launch:
            fresh = gui.RefreshGui()
            fresh.withdraw()
            try:
                self.assertEqual(fresh.control_mode.get(),'Mouse')
                self.assertTrue(fresh.debug_check.instate(['disabled']))
                scan.assert_called_once(); adb.assert_not_called()
                activate.assert_not_called(); launch.assert_not_called()
            finally:
                fresh.destroy()

    def test_saved_mode_is_preserved_and_missing_or_invalid_mode_uses_mouse(self):
        for saved, expected in (('ADB','ADB'),('Mouse','Mouse'),('Mouse (preview)','Mouse'),('unknown','Mouse'),(None,'Mouse')):
            with self.subTest(saved=saved):
                text = '[GUI]\n' + (f'control_mode = {saved}\n' if saved is not None else '')
                gui.GUI_CONFIG_FILE.write_text(text,encoding='utf-8')
                self.app.control_mode.set('ADB')
                self.app._load_config()
                self.assertEqual(self.app.control_mode.get(),expected)

    def test_help_and_links_are_available_without_game_input(self):
        import e7_about
        with patch.object(gui.webbrowser, 'open') as link:
            self.app.coffee_button.invoke()
            link.assert_called_once_with('https://ko-fi.com/bluenatto')
        self.app.about_button.invoke()
        dialog = self.app.about_window
        titles = [dialog.notebook.tab(tab, 'text') for tab in dialog.notebook.tabs()]
        self.assertIn('Quickstart', titles); self.assertIn('Release notes', titles)
        quickstart = dialog.readers[titles.index('Quickstart')].get('1.0', 'end')
        self.assertIn('Mouse mode', quickstart); self.assertIn('ADB mode', quickstart)
        self.assertIn(e7_about.t('about.tested_clients'), quickstart)
        self.assertIn('Also buy Friendship Points', quickstart)
        self.assertNotIn('unavailable', dialog.readers[titles.index('Release notes')].get('1.0', 'end'))
        self.assertEqual(self.app.star_button.cget('text'), 'Star' if self.app.star_image else '★ Star')
        self.assertFalse(hasattr(self.app, 'follow_button'))
        with patch.object(gui.webbrowser, 'open') as link:
            self.app.star_button.invoke()
            link.assert_called_once_with('https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh')
        with patch.object(e7_about.webbrowser, 'open') as link:
            dialog.star_button.invoke()
            link.assert_called_once_with('https://github.com/NitrogenSulfide/Epic-Seven-E7-Secret-Shop-Refresh')
        with patch.object(e7_about.webbrowser, 'open') as link:
            dialog.follow_button.invoke()
            link.assert_called_once_with('https://github.com/NitrogenSulfide')
        with patch.object(e7_about.webbrowser, 'open') as link:
            dialog.upstream_button.invoke()
            link.assert_called_once_with('https://github.com/Solunium/Epic-Seven-E7-Secret-Shop-Refresh')
        dialog.close()

    def test_mouse_single_window_is_readable_selected_and_ready(self):
        self.app.control_mode.set('Mouse'); self.app._change_control_mode()
        target = GameWindow(123,456,'Epic Seven',(0,0,3840,2019))
        with patch.object(gui.WindowsCapture,'inspect') as capture, patch.object(gui,'launch_engine') as launch:
            self.app._apply_mouse_windows([target], '')
        self.assertEqual(self.app.mouse_target.get(), 'Epic Seven')
        self.assertEqual(self.app.mouse_windows['Epic Seven'], target)
        self.assertIn('3840 × 2019', self.app.device_notice.get())
        self.assertIn('takes over your pointer', self.app.device_notice.get())
        self.assertFalse(self.app.start_button.instate(['disabled']))
        capture.assert_not_called(); launch.assert_not_called()

    def test_mouse_rescan_preserves_identity_when_labels_and_size_change(self):
        self.app.control_mode.set('Mouse'); self.app._change_control_mode()
        first = GameWindow(123,456,'Epic Seven',(0,0,1920,1080))
        other = GameWindow(124,457,'Epic Seven',(0,0,1920,1080))
        self.app._apply_mouse_windows([first,other], '')
        self.assertEqual(self.app.mouse_target.get(), '')
        self.assertTrue(self.app.start_button.instate(['disabled']))
        self.assertEqual(len(self.app.mouse_windows), 2)
        self.app.mouse_target.set(first.label); self.app._select_mouse_window()
        moved = GameWindow(123,456,'Epic Seven',(10,20,3850,2039))
        self.app._apply_mouse_windows([moved], '')
        self.assertEqual(self.app.mouse_target.get(), 'Epic Seven')
        self.assertEqual(self.app.mouse_windows['Epic Seven'], moved)
        self.assertIn('3840 × 2019', self.app.device_notice.get())
        self.app._apply_mouse_windows([other,moved], '')
        self.assertEqual(self.app.mouse_target.get(), moved.label)

    def test_mouse_closed_selection_clears_and_requires_new_choice(self):
        self.choose_mouse_fixture()
        others = [GameWindow(124,457,'Other Epic Seven',(0,0,1920,1080)),
                  GameWindow(125,458,'Google Play Games',(0,0,1920,1080))]
        self.app._apply_mouse_windows(others, '')
        self.assertEqual(self.app.mouse_target.get(), '')
        self.assertTrue(self.app.start_button.instate(['disabled']))
        self.app._apply_mouse_windows([], '')
        self.assertIn('No game window found', self.app.connection_warning)
        self.assertTrue(self.app.start_button.instate(['disabled']))

    @unittest.skipUnless(os.name == 'nt', 'Windows Mouse mode')

    def test_mouse_background_scan_keeps_preparation_guidance(self):
        target = self.choose_mouse_fixture()
        before = self.app.device_notice.get()
        self.app._background_scan = True
        with patch.object(gui.WindowsCapture,'list_windows',return_value=[target]), \
                patch.object(gui,'check_connection') as adb:
            self.app._scan_game_windows()
            self.assertEqual(self.app.device_notice.get(), before)
            self.pump_until(lambda:not self.app._mouse_scan_busy)
        self.assertEqual(self.app.mouse_target.get(), 'Epic Seven')
        self.assertEqual(self.app.device_notice.get(), before)
        adb.assert_not_called()

    def test_switch_from_empty_mouse_selector_restores_adb_start(self):
        before = self.app._device_address()
        self.app.control_mode.set('Mouse'); self.app._change_control_mode()
        self.app._apply_mouse_windows([], '')
        self.assertTrue(self.app.start_button.instate(['disabled']))
        self.app.control_mode.set('ADB'); self.app._change_control_mode()
        self.assertFalse(self.app.start_button.instate(['disabled']))
        self.assertEqual(self.app._device_address(), before)

    def test_mouse_scan_results_and_switch_back_preserve_adb_choice(self):
        before=self.app._device_address()
        target=self.choose_mouse_fixture()
        self.app.log_queue.put((None,'windows',(self.app._connection_check_id,[target],'',None,None)))
        self.app._drain_log_queue()
        self.assertEqual(self.app.device_box.cget('textvariable'),str(self.app.mouse_target))
        self.app.control_mode.set('ADB');self.app._change_control_mode()
        self.assertEqual(self.app._device_address(),before)
        self.assertEqual(self.app.start_button.cget('text'),'Start Refresh')
        self.assertEqual(self.app.device_box.cget('textvariable'),str(self.app.device))

    def test_missing_mouse_target_blocks_capture_and_red_warning_is_clear(self):
        self.app.control_mode.set('Mouse');self.app._change_control_mode()
        with patch.object(gui.WindowsCapture,'inspect') as capture, patch.object(gui,'launch_engine') as launch:
            self.assertTrue(self.app.start_button.instate(['disabled']))
            self.app._start_mouse_refresh()
        capture.assert_not_called();launch.assert_not_called()
        self.assertIn('Select the window showing Epic Seven',self.app.home_ui_hint.get())

    def test_stale_adb_scan_cannot_override_mouse_mode_notice(self):
        old=self.app._connection_check_id
        self.choose_mouse_fixture()
        self.app.log_queue.put((None,'devices',(old,gui.ConnectionCheck((),'No emulator',''),False)))
        self.app._drain_log_queue()
        self.assertEqual(self.app.connection_warning,'')
        self.assertIn('Mouse uses your pointer',self.app.home_ui_hint.get())

    def test_real_mouse_start_uses_native_cli_and_same_settings_without_adb(self):
        for gold_cap in ('', '1000000'):
            with self.subTest(gold_cap=gold_cap):
                self.check_mouse_start(gold_cap)

    def check_mouse_start(self, gold_cap):
        target = self.choose_mouse_fixture()
        self.app.control_mode.set('Mouse'); self.app._change_control_mode()
        self.app._apply_mouse_windows([target],'')
        self.app.gold_cap.set(gold_cap)
        self.fake.write_text('print("E7GUI_STARTED",flush=True)\nprint(\'E7GUI_STATS {"refreshes":4,"skystone_spent":12,"covenant":0,"mystic":0,"friendship":0}\',flush=True)\nprint("---Result---\\nCovenant bookmark:0\\nMystic medal:0\\nSkystone spent:12",flush=True)\n')
        self.fake.with_suffix('.sha256').write_text(hashlib.sha256(self.fake.read_bytes()).hexdigest())
        capabilities = 'window mouse v9; tap timing v2; global stop key v2'
        if gold_cap:
            capabilities += '; gold limit v1'
        with patch.object(gui.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=capabilities)), \
                patch.object(gui,'activate_native_target',return_value=target) as activate, \
                patch.object(gui,'check_connection') as adb,patch.object(gui,'launch_engine',wraps=gui.launch_engine) as launch:
            self.start_fake()
            self.pump_until(lambda: self.app.status.get() == 'Finished' and self.app._finalized_run_id == self.app.run_id)
        args = launch.call_args.args[0]
        self.assertIn('--mouse-session',args)
        self.assertEqual(json.loads(args[args.index('--mouse-session')+1])['handle'],target.handle)
        self.assertEqual(args[args.index('--budget')+1],'12')
        if gold_cap:
            self.assertEqual(args[args.index('--gold-cap')+1], gold_cap)
        else:
            self.assertNotIn('--gold-cap', args)
        self.assertEqual(args[args.index('--stop-key')+1],'`')
        self.assertEqual(args[args.index('--random-offset')+1],'yes')
        self.assertEqual(args[args.index('--tap-jitter')+1],str(self.app.run_settings.tap_jitter))
        activate.assert_called_once(); adb.assert_not_called()
        self.assertEqual(self.app.spent.get(),'12')
        self.assertEqual(self.app.start_button.cget('text'),'Start Refresh')

    def test_old_engine_cannot_launch_adb_when_mouse_is_selected(self):
        self.choose_mouse_fixture(); self.app.control_mode.set('Mouse'); self.app._change_control_mode()
        with patch.object(gui.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='window mouse v5; tap timing v2')), \
                patch.object(gui,'activate_native_target') as activate,patch.object(gui,'launch_engine') as launch:
            self.app.start_refresh()
        activate.assert_not_called(); launch.assert_not_called()
        self.assertIn('matching new engine',self.app.connection_warning)

    def test_permission_mismatch_is_explained_before_engine_launch(self):
        self.choose_mouse_fixture();self.app.control_mode.set('Mouse');self.app._change_control_mode()
        with patch.object(gui.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='window mouse v9; tap timing v2; global stop key v2')),patch.object(gui,'activate_native_target',side_effect=ValueError('Epic Seven is running as administrator. Reopen with Run as administrator.')),patch.object(gui,'launch_engine') as launch:
            self.app.start_refresh()
        launch.assert_not_called()
        self.assertIn('Run as administrator',self.app.connection_warning)

    def test_verified_permission_mismatch_offers_restart_without_engine_input(self):
        self.choose_mouse_fixture(); self.app.control_mode.set('Mouse'); self.app._change_control_mode()
        with patch.object(gui.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='window mouse v9; tap timing v2; global stop key v2')), \
                patch.object(gui,'activate_native_target',side_effect=gui.MouseElevationRequired('Administrator needed.')), \
                patch.object(gui.messagebox,'askyesno',return_value=False) as offer, \
                patch.object(gui,'restart_as_administrator') as restart, patch.object(gui,'launch_engine') as launch:
            self.app.start_refresh()
        offer.assert_called_once(); restart.assert_not_called(); launch.assert_not_called()
        self.assertTrue(self.app.winfo_exists())
        self.assertIn('Administrator needed',self.app.connection_warning)

    def test_administrator_restart_saves_settings_before_launch_and_closes_after_success(self):
        self.app.control_mode.set('Mouse'); self.app.budget.set('99'); self.app.tap_jitter.set(.07)
        settings = self.app._settings()
        def launch(*args, **kwargs):
            config = configparser.ConfigParser(); config.read(gui.CONFIG_FILE)
            self.assertEqual(config['Settings']['budget'], '99')
            self.assertIn('Mouse',gui.GUI_CONFIG_FILE.read_text())
            self.assertIn('0.07',gui.GUI_CONFIG_FILE.read_text())
            close.assert_not_called()
        with patch.object(gui.messagebox,'askyesno',return_value=True), \
                patch.object(gui,'restart_as_administrator',side_effect=launch) as restart, \
                patch.object(self.app,'_close') as close, patch.object(gui,'launch_engine') as engine, \
                patch.object(gui,'DATA_DIR',gui.CONFIG_FILE.parent):
            self.app._offer_administrator_restart(settings)
        # The elevated GUI gets this folder on its command line (another admin account, a fresh environment).
        restart.assert_called_once_with(gui.APP_DIR,parent=self.app.winfo_id(),data_directory=gui.CONFIG_FILE.parent)
        close.assert_called_once(); engine.assert_not_called()

    def test_cancelled_or_failed_uac_keeps_app_open_with_retry_message(self):
        for error, hint in ((gui.ElevationCancelled('Administrator prompt cancelled.'),'Start Refresh'),
                            (OSError('Launch failed.'),'Run as administrator')):
            with self.subTest(error=error), patch.object(gui.messagebox,'askyesno',return_value=True), \
                    patch.object(gui,'restart_as_administrator',side_effect=error), \
                    patch.object(self.app,'_close') as close, patch.object(gui,'launch_engine') as engine:
                self.app._offer_administrator_restart(self.app._settings())
                close.assert_not_called(); engine.assert_not_called()
                self.assertTrue(self.app.winfo_exists())
                self.assertIn(hint,self.app.connection_warning)

    def test_failed_settings_save_does_not_request_uac_or_close_app(self):
        with patch.object(gui.messagebox,'askyesno',return_value=True), \
                patch.object(self.app,'save_settings',return_value=None), \
                patch.object(gui,'restart_as_administrator') as restart, patch.object(self.app,'_close') as close:
            self.app._offer_administrator_restart(self.app._settings())
        restart.assert_not_called(); close.assert_not_called()

    def test_native_focus_failure_stays_visible_and_is_saved_without_stop_key_claim(self):
        target=self.choose_mouse_fixture()
        self.app.control_mode.set('Mouse');self.app._change_control_mode()
        self.app._apply_mouse_windows([target],'')
        reason='The selected game lost focus. No input sent.'
        self.fake.write_text('print("E7GUI_STARTED",flush=True)\nprint(\'E7GUI_MOUSE_STOPPED {"reason":"The selected game lost focus. No input sent."}\',flush=True)\nprint("---Result---\\nSkystone spent:0",flush=True)\n')
        self.fake.with_suffix('.sha256').write_text(hashlib.sha256(self.fake.read_bytes()).hexdigest())
        with patch.object(gui.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='window mouse v9; tap timing v2; global stop key v2')),patch.object(gui,'activate_native_target',return_value=target):
            self.start_fake()
            self.pump_until(lambda:self.app.status.get()=='Needs attention' and self.app.process.poll() is not None)
            self.pump_until(lambda:self.app._finalized_run_id==self.app.run_id)
        self.assertEqual(self.app.detail.get(),reason)
        self.assertFalse(self.app.stop_key_pressed)
        self.assertIn('E7GUI_MOUSE_STOPPED',self.app._session_log_path.read_text(encoding='utf-8'))

    def test_native_pause_and_resume_show_actual_state(self):
        self.app._handle_line('E7GUI_MOUSE_PAUSED {"reason":"The mouse target is covered."}')
        self.assertEqual(self.app.status.get(),'Paused')
        self.assertIn('target is covered',self.app.detail.get())
        self.assertFalse(self.app.stop_key_pressed)
        self.app._handle_line('E7GUI_MOUSE_RESUMED')
        self.assertEqual(self.app.status.get(),'Running')
        self.assertIn('Checking the current screen',self.app.detail.get())

    def test_native_stop_asks_engine_to_release_before_terminating(self):
        self.fake.write_text('import sys\nprint("E7GUI_STARTED",flush=True)\nassert sys.stdin.readline().strip()=="STOP"\nprint("---Result---\\nSkystone spent:0",flush=True)\n')
        self.start_fake();self.pump_until(lambda:self.app._session_started)
        self.app._native_mouse_run=True
        with patch.object(self.app.process_tree,'stop') as terminate:
            self.app.stop_refresh();self.pump_until(lambda:self.app.process.poll() is not None)
        terminate.assert_not_called()

    @patch.object(gui, 'STOP_KEY_REJECT_MASK', 0x4 | 0x8)
    def test_x11_num_lock_does_not_reject_stop_keys_but_alt_does(self):
        for state in (0x10, 0x2, 0x10 | 0x2):  # Num Lock (Mod2), Caps Lock
            self.assertEqual(gui.captured_stop_key("Escape", "\x1b", state), "esc")
            self.assertEqual(gui.captured_stop_key("a", "a", state), "a")
        self.assertIsNone(gui.captured_stop_key("Escape", "\x1b", 0x8))  # Alt (Mod1)
        self.assertIsNone(gui.captured_stop_key("a", "\x01", 0x4))

    def test_forced_stop_without_a_job_kills_the_engine(self):
        from unittest.mock import Mock
        process=Mock();process.poll.return_value=None
        self.app.process=process;self.app.process_tree=Mock(handle=None);self.app._native_mouse_run=False
        self.app._kill_if_needed(process)
        process.kill.assert_called_once()
        self.app.process_tree.close.assert_not_called()
        process.poll.return_value=0

    def test_forced_native_stop_releases_button_after_killing_owned_job(self):
        from unittest.mock import Mock
        process=Mock();process.poll.return_value=None
        self.app.process=process;self.app.process_tree=Mock();self.app._native_mouse_run=True
        self.app._kill_if_needed(process)
        self.app.process_tree.close.assert_called_once()
        gui.release_native_button.assert_called_once()
        process.poll.return_value=0

    def test_saved_mouse_mode_restores_without_starting_session(self):
        self.app.control_mode.set('Mouse'); self.app._change_control_mode()
        self.app.save_settings()
        self.app.control_mode.set('ADB')
        with patch.object(gui,'activate_native_target') as activate,patch.object(gui,'launch_engine') as launch:
            self.app.destroy()
            self.app = gui.RefreshGui()
        self.assertEqual(self.app.control_mode.get(),'Mouse')
        self.assertEqual(self.app.start_button.cget('text'),'Start Refresh')
        self.assertEqual(self.app.device_box.cget('textvariable'),str(self.app.mouse_target))
        activate.assert_not_called(); launch.assert_not_called()

    def test_credits_first_launch_dismissal_and_startup_opt_in_persist(self):
        with patch.object(self.app,'winfo_viewable',return_value=True), patch.object(self.app,'_show_about') as show:
            CREDITS_AUTO(self.app)
            show.assert_called_once()
        self.app.about_button.invoke()
        dialog = self.app.about_window
        self.assertEqual(dialog.title(), 'Welcome · About & Credits')
        self.assertFalse(self.app.credits_on_startup.get())
        dialog.continue_button.invoke()
        self.assertTrue(self.app.credits_seen.get())
        with patch.object(self.app,'winfo_viewable',return_value=True), patch.object(self.app,'_show_about') as show:
            CREDITS_AUTO(self.app)
            show.assert_not_called()
        self.app.about_button.invoke()
        self.app.about_window.startup_check.invoke()
        self.app.about_window.close()
        self.app.credits_seen.set(False)
        self.app.credits_on_startup.set(False)
        self.app._load_config()
        self.assertTrue(self.app.credits_seen.get())
        self.assertTrue(self.app.credits_on_startup.get())
        with patch.object(self.app,'winfo_viewable',return_value=True), patch.object(self.app,'_show_about') as show:
            CREDITS_AUTO(self.app)
            show.assert_called_once()

    def test_about_reopens_once_and_remains_available_during_session(self):
        self.app._set_controls(True)
        self.assertFalse(self.app.about_button.instate(['disabled']))
        self.app.about_button.invoke()
        dialog = self.app.about_window
        self.app.about_button.invoke()
        self.assertIs(self.app.about_window,dialog)
        contents = '\n'.join(reader.get('1.0','end') for reader in dialog.readers)
        for credit in ('NitrogenSulfide (Blue Natto)','Solunium','Robin Lamb','GNU GENERAL PUBLIC LICENSE'):
            self.assertIn(credit,contents)
        import e7_appearance
        if e7_appearance.Image is not None:
            self.assertIsNotNone(dialog.avatar_image)
            self.assertEqual(dialog.avatar_image.width(),self.app._dp(72))
        self.app.theme_button.invoke()  # system -> light
        self.app.theme_button.invoke()  # light -> dark
        self.assertEqual(dialog.readers[0].cget('foreground'),'#e2e8f0')
        dialog.close()
        self.assertTrue(self.app.stop_key_entry.instate(['disabled']))

    def test_hidden_ui_wait_state_resumes_and_does_not_override_stop(self):
        self.app.run_settings = self.app._settings()
        self.assertIn('ADB enabled', self.app.home_ui_hint.get())
        waiting = 'Navigation: Waiting for visible game controls. Click the game to reveal its UI.'
        self.app._handle_line(waiting)
        self.assertEqual(self.app.status.get(), 'Waiting for game')
        self.assertIn('reveal controls and continue', self.app.home_ui_hint.get())
        self.assertIn('no taps or spending', self.app.progress_text.get())
        self.app._handle_line('Navigation: Opening the recognized Secret Shop menu.')
        self.assertEqual(self.app.status.get(), 'Running')
        self.assertIn('ADB enabled', self.app.home_ui_hint.get())
        self.app.stopping = True
        self.app.status.set('Stopping')
        self.app._handle_line(waiting)
        self.assertEqual(self.app.status.get(), 'Stopping')

    def test_dismissed_home_ui_reminder_stays_hidden_without_hiding_wait_status(self):
        self.assertEqual(self.app.home_ui_banner.winfo_manager(),'grid')
        self.assertIn('Use an emulator with ADB enabled', self.app.home_ui_hint.get())
        self.app.home_ui_dismiss.invoke()
        self.app.adb_hint_dismissed.set(False)
        self.app._load_config()
        self.assertTrue(self.app.adb_hint_dismissed.get())
        self.app._update_home_ui_hint()
        self.assertNotIn('ADB enabled', self.app.home_ui_hint.get())
        self.assertIn('revealed automatically', self.app.home_ui_hint.get())
        self.assertEqual(self.app.home_ui_banner.winfo_manager(),'')
        self.app.theme_button.invoke()  # system -> light
        self.app.theme_button.invoke()  # light -> dark
        self.app.run_settings = self.app._settings()
        self.app._handle_line('Navigation: Waiting for visible game controls. Click the game to reveal its UI.')
        self.app._layout_dashboard()
        self.assertEqual(self.app.home_ui_banner.winfo_manager(),'')
        self.assertEqual(self.app.status.get(),'Waiting for game')
        self.assertIn('no taps or spending',self.app.progress_text.get())
        self.app._handle_line('Navigation: Opening the recognized Secret Shop menu.')
        self.assertEqual(self.app.status.get(),'Running')
        self.assertEqual(self.app.home_ui_banner.winfo_manager(),'')

    def test_stop_key_capture_and_rejection(self):
        self.app._capture_stop_key(SimpleNamespace(keysym="Escape", char="\x1b", state=0))
        self.assertEqual(self.app.stop_key.get(), "esc")
        self.app._capture_stop_key(SimpleNamespace(keysym="comma", char=",", state=0))
        self.assertEqual(self.app.stop_key.get(), ",")
        for keysym, char, state in (("F1", "", 0), ("a", "\x01", 4)):
            self.app._capture_stop_key(SimpleNamespace(keysym=keysym, char=char, state=state))
            self.assertEqual(self.app.stop_key.get(), ",")
            self.assertIn("Choose Esc", self.app.setting_notice.get())

    def test_stop_key_capture_preserves_navigation_and_disabled_state(self):
        for keysym in ("Tab", "ISO_Left_Tab"):
            self.assertIsNone(self.app._capture_stop_key(SimpleNamespace(keysym=keysym)))
        self.app._set_controls(True)
        self.app._capture_stop_key(SimpleNamespace(keysym="Escape", char="\x1b", state=0))
        self.assertEqual(self.app.stop_key.get(), "`")
        self.app._set_controls(False)
        self.assertTrue(self.app.stop_key_entry.instate(["readonly", "!disabled"]))

    def test_stop_key_entry_binds_escape_press(self):
        self.app.deiconify()
        self.app.update()
        self.app.stop_key_entry.focus_force()
        self.app.update()
        self.app.stop_key_entry.event_generate("<KeyPress-Escape>")
        self.app.update()
        self.assertEqual(self.app.stop_key.get(), "esc")
        self.assertEqual(self.app._settings().stop_key, "esc")

    def test_stop_key_click_then_key_with_num_lock(self):
        self.app.deiconify()
        self.app.update()
        # Focus the window, then let the ordinary entry click binding focus it.
        self.app.focus_force()
        self.app.update()
        entry = self.app.stop_key_entry
        entry.event_generate('<ButtonPress-1>', x=10, y=10)
        entry.event_generate('<ButtonRelease-1>', x=10, y=10)
        self.app.update()
        self.assertEqual(self.app.focus_get(), entry)
        num_lock = 0x8 if os.name == 'nt' else 0x10  # Windows Tk Mod1; X11 Mod2
        for keysym, expected in (('q', 'q'), ('Escape', 'esc'), ('a', 'a')):
            entry.event_generate('<KeyPress>', keysym=keysym, state=num_lock)
            self.app.update()
            self.assertEqual(self.app.stop_key.get(), expected)
        entry.event_generate('<KeyPress>', keysym='F1', state=num_lock)
        self.app.update()
        self.assertEqual(self.app.stop_key.get(), 'a')

    def test_live_counters_update_before_session_end_and_ignore_old_percent(self):
        self.app.run_settings = gui.validate_settings('localhost:5555', '33', '.3', 'esc', False, False)
        def stats(refreshes, cov, mys):
            return 'E7GUI_STATS ' + gui.json.dumps(dict(refreshes=refreshes, skystone_spent=3*refreshes, covenant=cov, mystic=mys, friendship=0)) + '\n'
        # Fragmented stream: no final result or history is needed for live cards.
        message = stats(1, 1, 0)
        self.app._handle_output(message[:19])
        self.app._handle_output(message[19:])
        self.assertEqual((self.app.spent.get(), self.app.covenant.get(), self.app.mystic.get()), ('3', '1', '0'))
        self.app._handle_output(stats(1, 1, 1))
        self.app._handle_output('10% Cove: 0 Myst: 0\r')
        self.assertEqual((self.app.spent.get(), self.app.covenant.get(), self.app.mystic.get()), ('3', '1', '1'))
        self.app._handle_output(stats(2, 1, 1))
        self.assertEqual(self.app.spent.get(), '6')
        self.assertFalse(self.app.finished)

    def test_invalid_live_stats_do_not_change_cards(self):
        self.app.run_settings = gui.validate_settings('localhost:5555', '30', '.3', 'esc', False, False)
        for text in ('not json', '{}', '[1]', '{"refreshes":true}', '{"refreshes":1,"skystone_spent":6,"covenant":0,"mystic":0,"friendship":0}'):
            self.app._handle_line('E7GUI_STATS ' + text)
        self.assertFalse(self.app._live_stats_seen)
        self.assertEqual(self.app.spent.get(), '—')

    def test_dark_mode_persists_without_disabling_during_session(self):
        self.app.theme_button.invoke()  # system -> light
        self.app.theme_button.invoke()  # light -> dark
        self.assertEqual(self.app.theme_mode.get(), 'dark')
        self.assertTrue(self.app.dark_mode.get())
        self.assertEqual(self.app.settings_canvas.cget('background'), '#111827')
        saved = self.gui_config.read_text()
        self.assertIn('theme = dark', saved)
        self.assertIn('dark_mode = True', saved)
        self.app._set_controls(True)
        self.assertFalse(self.app.theme_button.instate(['disabled']))
        self.app.theme_button.invoke()  # dark -> system
        self.app.theme_button.invoke()  # system -> light
        self.assertEqual(self.app.theme_mode.get(), 'light')
        self.assertFalse(self.app.dark_mode.get())
        self.assertTrue(self.app.stop_key_entry.instate(['readonly', 'disabled']))
        self.app._set_controls(False)
        self.app.theme_button.invoke()  # light -> dark
        self.app.theme_mode.set('light')
        self.app.dark_mode.set(False)
        self.app._load_config()
        self.assertEqual(self.app.theme_mode.get(), 'dark')
        self.assertTrue(self.app.dark_mode.get())

    def test_currency_art_preserves_transparency_and_fits_counter_size(self):
        from e7_appearance import currency_icons
        images = currency_icons(self.app, PACKAGED_ASSETS, 40)
        self.assertEqual(set(images), {'spent', 'covenant', 'mystic', 'friendship', 'gold'})
        for image in images.values():
            self.assertEqual((image.width(),image.height()), (40,40))

    def test_output_queue_batches_diagnostics_but_preserves_counter_order(self):
        self.app.run_settings = gui.validate_settings('localhost:5555', '30', '.3', 'esc', False, False)
        for i in range(30):
            self.app.log_queue.put((self.app.run_id, 'output', f'{i}% Cove: {i} Myst: 0\n'))
        with patch.object(self.app, '_append_log', wraps=self.app._append_log) as log:
            self.app._drain_log_queue()
        self.assertEqual(log.call_count, 1)
        self.assertEqual(self.app.covenant.get(), '29')

    def test_end_to_end(self):
        self.start_fake()
        self.pump_until(lambda: self.app.status.get() == "Finished")
        self.assertEqual(self.app.process.returncode, 0)
        self.assertEqual(self.app.spent.get(), "12")
        self.assertEqual(self.app.covenant.get(), "1")
        self.assertEqual(self.app.mystic.get(), "1")
        self.assertEqual(len(self.app.history.get_children()), 1)
        self.assertEqual(str(self.app.start_button.cget("state")), "normal")
        self.assertTrue(self.config.exists())
        events = [self.app.activity.item(i, "values")[1] for i in self.app.activity.get_children()]
        self.assertFalse(any("leave blank" in e for e in events))
        self.assertEqual(self.sound_mock.call_count, 2)
        self.assertEqual([Path(call.args[0]).name for call in self.sound_mock.call_args_list], ["start.wav", "end.wav"])

    def test_stop_preserves_history_and_restart(self):
        self.history.write_text("Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n5536.52,2799,7656000,34,5\n")
        original = self.history.read_bytes()
        self.start_fake(stall=True)
        self.pump_until(lambda: self.app.status.get() == "Running")
        self.app.stop_refresh()
        self.pump_until(lambda: self.app.status.get() == "Stopped")
        self.assertEqual(self.history.read_bytes(), original)
        self.start_fake()
        self.pump_until(lambda: self.app.status.get() == "Finished")

    def show_full_window(self):
        self.app.deiconify()
        self.app.geometry('1200x800+40+30')
        self.pump_until(lambda: self.app.winfo_viewable() and self.app.winfo_width() > 1000)
        return self.app.geometry()

    def topmost_requests(self, attributes):
        return [call.args[1] for call in attributes.call_args_list if call.args[:1] == ('-topmost',) and len(call.args) > 1]

    def test_compact_tracker_shrinks_on_start_and_restores_on_stop(self):
        full = self.show_full_window()
        # On X11, Tk reads -topmost back from the window manager, and Xvfb in CI has none:
        # check what the tracker asked for, and the real state only on Windows.
        spy = patch.object(self.app, 'attributes', wraps=self.app.attributes)
        attributes = spy.start()
        self.addCleanup(spy.stop)
        self.start_fake(stall=True)
        self.pump_until(lambda: self.app.tracker.active)
        self.app.update_idletasks()
        self.assertEqual(self.app.status.get(), 'Running')
        self.assertFalse(self.app.body_frame.winfo_ismapped())
        self.assertTrue(self.app.tracker.frame.winfo_ismapped())
        self.assertLess(self.app.winfo_height(), 200)
        self.assertEqual(self.topmost_requests(attributes)[-1:], [True])
        if os.name == 'nt':
            self.assertTrue(self.app.attributes('-topmost'))
        self.app.tracker.stop_button.invoke()
        self.pump_until(lambda: self.app.status.get() == 'Stopped')
        self.assertFalse(self.app.tracker.active)
        self.assertEqual(self.topmost_requests(attributes)[-1:], [False])
        if os.name == 'nt':
            self.assertFalse(self.app.attributes('-topmost'))
        self.app.update_idletasks()
        self.assertTrue(self.app.body_frame.winfo_ismapped())
        self.assertEqual(self.app.geometry().split('+')[0], full.split('+')[0])

    def test_compact_tracker_restores_when_session_finishes(self):
        self.show_full_window()
        self.start_fake()
        self.pump_until(lambda: self.app.status.get() == 'Finished')
        self.assertFalse(self.app.tracker.active)
        self.assertTrue(self.app.body_frame.winfo_ismapped())
        self.assertEqual(self.app.covenant.get(), '1')

    def test_compact_tracker_close_button_restores_without_stopping(self):
        self.show_full_window()
        self.start_fake(stall=True)
        self.pump_until(lambda: self.app.tracker.active)
        self.app._close()
        self.assertFalse(self.app.tracker.active)
        self.assertIsNone(self.app.process.poll())
        self.assertEqual(self.app.status.get(), 'Running')

    def test_compact_tracker_preference_off_keeps_full_window(self):
        self.show_full_window()
        self.app.tracker_button.invoke()
        self.assertFalse(self.app.compact_tracker.get())
        self.assertIn('compact_tracker = False', self.gui_config.read_text(encoding='utf-8'))
        self.start_fake(stall=True)
        self.pump_until(lambda: self.app.status.get() == 'Running')
        self.app.update()
        self.assertFalse(self.app.tracker.active)
        self.assertTrue(self.app.body_frame.winfo_ismapped())

    def test_compact_button_returns_to_tracker_after_expand(self):
        self.show_full_window()
        self.start_fake(stall=True)
        self.pump_until(lambda: self.app.tracker.active)
        self.app.tracker.expand_button.invoke()
        self.app.update()
        self.assertFalse(self.app.tracker.active)
        self.assertTrue(self.app.compact_button.winfo_ismapped())
        self.app.compact_button.invoke()
        self.assertTrue(self.app.tracker.active)
        self.app.tracker.stop_button.invoke()
        self.pump_until(lambda: self.app.status.get() == 'Stopped')
        self.app.update()
        self.assertFalse(self.app.tracker.active)
        self.assertFalse(self.app.compact_button.winfo_ismapped())

    def test_compact_tracker_shortens_remaining_time(self):
        from e7_tracker import short_remaining
        self.assertEqual(short_remaining('Time remaining: ~12m 05s'), '12m 05s left')
        self.assertEqual(short_remaining('Time remaining: Estimating…'), 'Estimating…')
        self.assertEqual(short_remaining('Time remaining: Paused · ~3m 00s'), 'Paused · ~3m 00s')

    def test_compact_tracker_leaves_hidden_window_alone(self):
        self.start_fake(stall=True)
        self.pump_until(lambda: self.app.status.get() == 'Running')
        self.app.update()
        self.assertFalse(self.app.tracker.active)

    def test_invalid_settings_do_not_launch(self):
        self.app.budget.set("nan")
        with patch.object(gui.messagebox, "showerror") as error, patch.object(gui.subprocess, "Popen") as popen:
            self.app.start_refresh()
            popen.assert_not_called()
            error.assert_called_once()

    def test_save_preserves_other_config(self):
        self.config.write_text("[Other]\nkeep = yes\n[Settings]\nextra = retained\n")
        self.app.save_settings()
        saved = self.config.read_text()
        self.assertIn("keep = yes", saved)
        self.assertIn("extra = retained", saved)

    def test_launch_failure_recovers_controls(self):
        with patch.object(gui.subprocess, "Popen", side_effect=OSError("test launch failure")):
            self.app.start_refresh()
        self.assertEqual(self.app.status.get(), "Failed")
        self.assertEqual(str(self.app.start_button.cget("state")), "normal")
        self.assertIsNone(self.app.started_at)

    def test_nonzero_exit_is_not_success(self):
        self.fake.write_text('print("Traceback: test failure", flush=True)\nraise SystemExit(7)\n')
        self.start_fake()
        self.pump_until(lambda: self.app.status.get() == "Needs attention")
        self.assertEqual(self.app.process.returncode, 7)
        self.assertIn("Traceback", self.app.raw_output)
        self.sound_mock.assert_called_once()
        self.assertEqual(Path(self.sound_mock.call_args.args[0]).name, "attention.wav")
        self.flash_mock.assert_called_once_with(self.app)

    def test_stop_key_gets_stopped_status_and_one_sound(self):
        self.fake.write_text(FAKE.replace('print("100% Cove: 1 Myst: 1", flush=True)', 'print("Shop refresh terminated!", flush=True)'))
        self.start_fake()
        self.pump_until(lambda: self.app.status.get() == "Stopped")
        self.assertTrue(self.app.stop_key_pressed)
        self.assertEqual(self.sound_mock.call_count, 2)
        self.assertEqual(Path(self.sound_mock.call_args.args[0]).name, "end.wav")
        self.app._finish_process()
        self.assertEqual(self.sound_mock.call_count, 2)

    def test_sound_can_be_disabled(self):
        self.app.sound_enabled.set(False)
        self.start_fake()
        self.pump_until(lambda: self.app.status.get() == "Finished")
        self.sound_mock.assert_not_called()
        parser = gui.configparser.ConfigParser()
        parser.read(self.gui_config)
        self.assertFalse(parser.getboolean("GUI", "sound_enabled"))
        self.app.sound_enabled.set(True)
        self.app._load_config()
        self.assertFalse(self.app.sound_enabled.get())

    def test_sound_preference_survives_engine_rewriting_settings(self):
        self.app.sound_enabled.set(False)
        self.app._save_sound_preference()
        self.config.write_text('[Settings]\nbudget = 30\n')
        self.app.sound_enabled.set(True)
        self.app._load_config()
        self.assertFalse(self.app.sound_enabled.get())

    def test_stop_button_has_sound(self):
        self.start_fake(stall=True)
        self.pump_until(lambda: self.app.status.get() == "Running")
        self.app.stop_refresh()
        self.pump_until(lambda: self.app.status.get() == "Stopped")
        self.assertEqual(self.sound_mock.call_count, 2)
        self.assertEqual(Path(self.sound_mock.call_args.args[0]).name, "end.wav")

    def test_late_stop_callback_does_not_kill_new_run(self):
        old, current = unittest.mock.Mock(), unittest.mock.Mock()
        self.app.process = current
        self.app._kill_if_needed(old)
        old.kill.assert_not_called()
        current.kill.assert_not_called()
        self.app.process = None

    @unittest.skipUnless(os.name == 'nt', 'needs a window manager that honours resizes')
    def test_layout_keeps_stable_tabs_across_resizes(self):
        self.app.deiconify()
        scale = self.app.ui_scale
        self.app.minsize(1, 1)
        self.app.maxsize(round(4000*scale), round(4000*scale))
        expected_tabs = ('Session', 'History', 'Diagnostics')
        for width, height in ((round(1500*scale), round(1100*scale)), (round(1000*scale), round(620*scale))):
            self._resize(width, height)
            self.assertTrue(self.app.compact_history)
            self.assertEqual(tuple(self.app.notebook.tab(tab, 'text') for tab in self.app.notebook.tabs()), expected_tabs)
        self.app.notebook.select(self.app.history_tab)
        self._settle_layout()
        self.assertTrue(self.app.history.winfo_ismapped())
        self.app.notebook.select(self.app.session_tab)
        self._settle_layout()
        self.assertTrue(self.app.metrics.winfo_ismapped())
        self.assertTrue(self.app.activity.winfo_ismapped())

    def test_connection_summary_collapses_on_resolved_target_and_respects_manual_toggle(self):
        # Auto-expands when no target is selected, then auto-collapses once resolved.
        self.app.device.set('')
        self.app._apply_devices([], 'No emulator.', '')
        self.assertTrue(self.app.target_expanded)
        self.assertEqual(self.app.connection_panel.winfo_manager(), 'grid')
        self.assertIn('No game found', self.app.connection_summary.get())

        self.app._apply_devices(['localhost:6520'], 'Connected.', '')
        self.assertFalse(self.app.target_expanded)
        self.assertEqual(self.app.connection_panel.winfo_manager(), '')
        self.assertEqual(self.app.connection_summary.get(), 'ADB · localhost:6520')
        self.assertEqual(self.app.change_target_button.cget('text'), 'Change')

        # Manual [Change] expands and pins open across idle rescans until [Done].
        self.app.change_target_button.invoke()
        self.assertTrue(self.app.target_expanded)
        self.assertEqual(self.app.connection_panel.winfo_manager(), 'grid')
        self.assertEqual(self.app.change_target_button.cget('text'), 'Done')
        self.app._apply_devices(['localhost:6520'], 'Connected.', '')
        self.assertTrue(self.app.target_expanded)
        self.app.change_target_button.invoke()
        self.assertFalse(self.app.target_expanded)
        self.assertEqual(self.app.connection_panel.winfo_manager(), '')

        # Typing a custom ADB address updates the summary immediately and stays collapsed on empty rescan.
        self.app.device.set('127.0.0.1:5555')
        self.assertEqual(self.app.connection_summary.get(), 'ADB · 127.0.0.1:5555')
        self.app._apply_devices([], 'Disconnected.', '')
        self.assertFalse(self.app.target_expanded)
        self.assertEqual(self.app.connection_summary.get(), 'ADB · 127.0.0.1:5555')

        # If a previously resolved target genuinely becomes unresolved, auto-expand recovers once.
        self.app._apply_devices(['localhost:6520', 'localhost:6530'], 'Multiple.', '')
        self.assertTrue(self.app.target_expanded)
        self.assertEqual(self.app.connection_panel.winfo_manager(), 'grid')
        self.assertEqual(self.app.connection_summary.get(), 'ADB · Choose target')

    def test_connection_summary_preserves_distinct_labels_for_duplicate_window_titles(self):
        self.app.control_mode.set('Mouse')
        self.app._change_control_mode()
        w1 = GameWindow(111, 1001, 'Epic Seven', (0, 0, 1920, 1080))
        w2 = GameWindow(222, 1002, 'Epic Seven', (0, 0, 1920, 1080))
        self.app._apply_mouse_windows([w1, w2], '')
        labels = list(self.app.mouse_windows)
        self.assertEqual(len(labels), 2)
        self.assertNotEqual(labels[0], labels[1])
        self.app.mouse_target.set(labels[1])
        self.app._select_mouse_window()
        self.assertEqual(self.app.connection_summary.get(), f'Mouse · {labels[1]}')

    def test_preferences_remain_interactive_mid_run_while_session_controls_lock(self):
        self.app._set_controls(True)
        try:
            self.assertFalse(self.app.details_button.instate(['disabled']))
            self.assertTrue(self.app.change_target_button.instate(['disabled']))
            self.app.details_button.invoke()
            self.assertTrue(self.app.details_expanded)
            for live_widget in (
                self.app.sound_button,
                self.app.tracker_button,
                self.app.sound_covenant_check,
                self.app.sound_mystic_check,
                self.app.plain_background_check,
            ):
                self.assertFalse(live_widget.instate(['disabled']))
            for locked_widget in (
                self.app.budget_entry,
                self.app.gold_cap_entry,
                self.app.covenant_check,
                self.app.stop_key_entry,
                self.app.random_check,
                self.app.pause_limit_spin,
            ):
                self.assertTrue(locked_widget.instate(['disabled']))
        finally:
            self.app._set_controls(False)
            if self.app.details_expanded:
                self.app.details_button.invoke()

    def test_friendship_metric_card_hides_when_disabled_and_shows_when_enabled_or_nonzero(self):
        self.app.buy_friendship.set(False)
        self.app.friendship.set('—')
        self.app._layout_dashboard()
        self.assertEqual(self.app.metric_cards[4].winfo_manager(), '')
        self.app.buy_friendship.set(True)
        self.app._layout_dashboard()
        self.assertEqual(self.app.metric_cards[4].winfo_manager(), 'grid')
        self.app.buy_friendship.set(False)
        self.app.friendship.set('2')
        self.app._layout_dashboard()
        self.assertEqual(self.app.metric_cards[4].winfo_manager(), 'grid')
        self.app.friendship.set('0')
        self.app._layout_dashboard()
        self.assertEqual(self.app.metric_cards[4].winfo_manager(), '')

    def test_buffered_debug_enters_calibration_and_stop_recovers(self):
        self.fake.write_text('''import time
print("when you finish reading, press enter to continue!", flush=True)
assert input() == ""
print("leave blank for yes, or type (yes/no): ", end="", flush=True)
assert input() == "no"
print("Launch in debug mode? leave bank for no (yes/no): ", end="", flush=True)
assert input() == "yes"
print("Tap sleep(in seconds) Recommend - leave blank for 0.3 sec : ", end="", flush=True)
assert input() == "0.3"
print("Press enter to start!", flush=True)
assert input() == ""
print("Progress:")  # Deliberately buffered while a calibration window waits.
time.sleep(30)
''')
        self.app.debug_mode.set(True)
        with patch.object(gui.messagebox, 'askyesno', return_value=True):
            self.start_fake()
        self.pump_until(lambda: self.app.status.get() == 'Calibrating')
        self.assertIn('red rectangle', self.app.detail.get())
        self.assertNotIn('longer than expected', self.app.detail.get())
        self.app.stop_refresh()
        elapsed = self.app.elapsed.get()
        self.pump_until(lambda: self.app.status.get() == 'Stopped')
        self.assertEqual(self.app.elapsed.get(), elapsed)
        self.assertEqual(str(self.app.start_button.cget('state')), 'normal')
        self.assertIsNone(self.app.started_at)

    @unittest.skipUnless(os.name == 'nt', 'Windows API test')

    def test_shutdown_kills_child_holding_output_pipe(self):
        child_pid = self.root / 'child.pid'
        self.fake.write_text(FAKE.replace('    time.sleep(30)', f'''    import subprocess
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], stdout=sys.stdout, stderr=sys.stdout, stdin=subprocess.DEVNULL)
    Path({str(child_pid)!r}).write_text(str(child.pid))
    time.sleep(30)'''))
        self.start_fake(stall=True)
        self.pump_until(lambda: child_pid.exists())
        self.app.stop_refresh()
        self.pump_until(lambda: self.app.status.get() == 'Stopped', timeout=5)
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, int(child_pid.read_text()))
        if handle:
            try:
                code = wintypes.DWORD()
                self.assertTrue(kernel.GetExitCodeProcess(handle, ctypes.byref(code)))
                self.assertNotEqual(code.value, 259)
            finally:
                kernel.CloseHandle(handle)
        self.assertEqual(str(self.app.start_button.cget('state')), 'normal')

    def test_exit_recovers_without_reader_eof(self):
        process = unittest.mock.Mock()
        process.poll.return_value = 0
        process.returncode = 0
        self.app.process = process
        self.app.finished = True
        self.app._watch_process(process, self.app.run_id)
        self.pump_until(lambda: self.app.status.get() == 'Finished')
        process.stdout.close.assert_not_called()
        self.assertEqual(str(self.app.start_button.cget('state')), 'normal')

    def test_manual_debug_exit_freezes_timer_and_clears_startup_message(self):
        process = unittest.mock.Mock()
        process.poll.return_value = 0
        process.returncode = 0
        self.app.process = process
        self.app.run_settings = gui.validate_settings('localhost:5555', '30', '0.3', 'esc', True, True)
        self.app._session_started = True
        self.app.started_at = time.monotonic() - 65
        self.app.detail.set('Startup is taking longer than expected.')
        self.app._set_controls(True)
        self.app._finish_process()
        self.assertEqual(self.app.status.get(), 'Stopped')
        self.assertEqual(self.app.elapsed.get(), '1m 05s')
        self.assertIsNone(self.app.started_at)
        self.assertNotIn('Startup', self.app.detail.get())
        self.assertEqual(str(self.app.start_button.cget('state')), 'normal')
        self.sound_mock.assert_called_once()
        self.assertEqual(Path(self.sound_mock.call_args.args[0]).name, 'end.wav')

    def test_single_device_default_label_never_reaches_engine(self):
        self.app._apply_devices(['localhost:6520'], 'Connected.', '')
        self.assertEqual(self.app.device.get(), 'localhost:6520 (default)')
        settings = self.app._settings()
        self.assertEqual(settings.device, 'localhost:6520')
        self.assertEqual(gui.EngineProtocol(settings).feed('Device: '), ['localhost:6520'])
        self.app.save_settings()
        parser = gui.configparser.ConfigParser()
        parser.read(self.gui_config)
        self.assertEqual(parser.get('GUI', 'device'), 'localhost:6520')

    def test_multiple_devices_require_choice_and_preserve_previous_choice(self):
        self.app.device.set('localhost:5555')
        self.app._apply_devices(['localhost:6520', 'localhost:6530'], 'Connected.', '')
        self.assertEqual(self.app.device.get(), '')
        with self.assertRaises(ValueError):
            self.app._settings()
        self.app.device.set('localhost:6530')
        self.app._apply_devices(['localhost:6520', 'localhost:6530'], 'Connected.', '')
        self.assertEqual(self.app._settings().device, 'localhost:6530')

    def test_default_label_remains_correct_after_rescan(self):
        self.app._apply_devices(['localhost:6520'], 'Connected.', '')
        self.app._apply_devices(['localhost:6520', 'localhost:6530'], 'Connected.', '')
        self.assertEqual(self.app.device.get(), 'localhost:6520')
        self.assertEqual(self.app._device_address(), 'localhost:6520')

    def test_results_accept_spacing_and_ignore_retired_friendship_counter(self):
        self.app._handle_line('Covenant bookmark : 2')
        self.app._handle_line('Mystic medal : 1')
        self.app._handle_line('Friendship bookmark : 3')
        self.assertEqual(self.app.covenant.get(), '2')
        self.assertEqual(self.app.mystic.get(), '1')
        events = [self.app.activity.item(item)['values'][1] for item in self.app.activity.get_children()]
        self.assertFalse(any('Friendship' in str(event) for event in events))

    @unittest.skipUnless(os.name == 'nt', 'Windows API test')

    def test_owned_engine_runs_below_normal_priority(self):
        self.start_fake(stall=True)
        self.pump_until(lambda: self.app.status.get() == 'Running')
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetPriorityClass.argtypes = [wintypes.HANDLE]
        kernel.GetPriorityClass.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, self.app.process.pid)
        self.assertTrue(handle)
        try:
            self.assertEqual(kernel.GetPriorityClass(handle), 0x4000)
        finally:
            kernel.CloseHandle(handle)
        self.app.stop_refresh()
        self.pump_until(lambda: self.app.status.get() == 'Stopped')

    def test_device_scan_keeps_start_available_to_retry(self):
        with patch.object(gui.threading, 'Thread'):
            DEVICE_SCAN(self.app)
        self.assertEqual(str(self.app.start_button.cget('state')), 'normal')
        self.app._apply_devices(['localhost:6520'], 'Connected.', '')
        self.assertEqual(str(self.app.start_button.cget('state')), 'normal')
        self.assertEqual(self.app._device_address(), 'localhost:6520')

    def test_no_emulator_warning_blocks_engine_but_keeps_start_blue(self):
        result = gui.ConnectionCheck((), 'No connected emulator detected. Open it with ADB enabled.', '')
        with patch.object(gui, 'check_connection', return_value=result), patch.object(gui, 'launch_engine') as launch:
            CONNECTION_CHECK(self.app, self.app._settings())
            self.pump_until(lambda: self.app.status.get() == 'Not connected')
        launch.assert_not_called()
        self.assertIsNone(self.app.setup_window)
        self.assertIsNone(self.app.process)
        self.assertEqual(self.app.run_id, 0)
        self.assertFalse(self.history.exists())
        self.assertFalse(self.config.exists())
        self.assertEqual(str(self.app.start_button.cget('state')), 'normal')
        for dark, background in ((False, '#fff1f2'), (True, '#450a0a')):
            self.app.dark_mode.set(dark)
            self.app._apply_theme()
            self.assertEqual(self.app.home_ui_banner.cget('bg'), background)
            self.assertIn('No connected emulator', self.app.home_ui_hint.get())
        self.app._dismiss_home_ui_hint()
        self.assertFalse(self.app.adb_hint_dismissed.get())
        self.app._set_connection_warning(result.warning, reveal=True)
        self.assertFalse(self.app.home_ui_hint_dismissed)
        self.start_fake()
        self.pump_until(lambda: self.app.status.get() == 'Finished')
        self.assertEqual(self.app.connection_warning, '')

    def test_cancelled_connection_check_cannot_launch_or_open_setup(self):
        settings = self.app._settings()
        with patch.object(gui.threading, 'Thread'), patch.object(gui, 'launch_engine') as launch:
            CONNECTION_CHECK(self.app, settings)
            token = self.app._connection_check_id
            self.app.stop_refresh()
            self.app._complete_connection_check(token, settings, gui.ConnectionCheck((settings.device,), '', '', True))
        launch.assert_not_called()
        self.assertIsNone(self.app.setup_window)
        self.assertEqual(self.app.status.get(), 'Stopped')

    def test_connected_background_emulator_shows_warning_and_launches_nothing(self):
        settings = self.app._settings()
        result = gui.ConnectionCheck((settings.device,), 'Emulator connected in the background. Open its window and Epic Seven, then press Start.', '')
        with patch.object(gui, 'check_connection', return_value=result), patch.object(gui, 'launch_engine') as launch:
            CONNECTION_CHECK(self.app, settings)
            self.pump_until(lambda:self.app.status.get() == 'Not ready')
        launch.assert_not_called()
        self.assertIsNone(self.app.process)
        self.assertIsNone(self.app.setup_window)
        self.assertIn('background',self.app.home_ui_hint.get())
        self.assertEqual(str(self.app.start_button.cget('state')), 'normal')

    def test_stale_scan_cannot_replace_new_connection_result(self):
        self.app._connection_check_id = 2
        self.app.log_queue.put((None, 'devices', (1, gui.ConnectionCheck((), 'Old failed scan', ''), False)))
        self.app._drain_log_queue()
        self.assertEqual(self.app.connection_warning, '')
        self.assertEqual(str(self.app.start_button.cget('state')), 'normal')

    def test_background_scan_does_not_overwrite_manual_address(self):
        self.app._apply_devices(['localhost:6520'], 'Connected.', '')
        self.app.device.set('localhost:6530')
        self.app.log_queue.put((None, 'devices', (self.app._connection_check_id,
            gui.ConnectionCheck(('localhost:6520',), '', ''), True)))
        self.app._drain_log_queue()
        self.assertEqual(self.app._device_address(), 'localhost:6530')

    def test_async_success_checks_connection_before_launch(self):
        settings = self.app._settings()
        success = gui.ConnectionCheck((settings.device,), '', '', True)
        with patch.object(gui, 'check_connection', return_value=success), patch.object(self.app, '_begin_refresh') as begin:
            CONNECTION_CHECK(self.app, settings)
            self.pump_until(lambda: not self.app._checking_connection)
        begin.assert_called_once_with(settings)
        self.assertEqual(self.app.connection_warning, '')

    def test_mixed_history_labels_debug_without_rewriting_csv(self):
        self.history.write_text('Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n10,9,0,0,0\n20,6,0,0,0,0\n30,3,18000,0,0,1\n')
        original = self.history.read_bytes()
        self.app.refresh_history()
        rows = self.app.history.get_children()
        self.assertEqual([self.app.history.item(row, 'values')[0] for row in rows], ['Debug', 'Debug', 'Normal'])
        self.assertIn('debug', self.app.history.item(rows[0], 'tags'))
        self.assertIn('debug', self.app.history.item(rows[1], 'tags'))
        self.assertNotIn('debug', self.app.history.item(rows[2], 'tags'))
        self.assertEqual(self.history.read_bytes(), original)

    def test_history_scrollbar_follows_actual_overflow(self):
        self.app.deiconify()
        self._settle_layout()  # a small screen moves History into its tab only once the layout ran
        if self.app.compact_history:
            self.app.notebook.select(self.app.history_tab)
            self._settle_layout()
        self.assertTrue(self.app.history.winfo_ismapped())
        # Make all columns fit, then simulate a genuinely oversized column.
        columns = self.app.history['columns']
        for key in columns:
            self.app.history.column(key, minwidth=10, width=10, stretch=True)
        self.app.update()
        self.assertEqual(self.app.history.xview(), (0.0, 1.0))
        self.assertFalse(self.app.history_xscroll.winfo_ismapped())
        self.app.history.column('duration', minwidth=self.app.history.winfo_width()*2)
        self.app.update()
        self.assertLess(self.app.history.xview()[1], 1)
        self.assertTrue(self.app.history_xscroll.winfo_ismapped())
        self.app.history.xview_moveto(1)
        self.app.update()
        self.assertGreater(self.app.history.xview()[0], 0)
        self.app.history.column('duration', minwidth=10, width=10)
        self.app.history.xview_moveto(0)
        self.app.update()
        self.assertEqual(self.app.history.xview(), (0.0, 1.0))
        self.assertFalse(self.app.history_xscroll.winfo_ismapped())

    def test_activity_diagnostics_tabs_have_equal_stable_dimensions(self):
        self.app.deiconify()
        self.app.update()
        notebook = self.app.notebook
        tabs = notebook.tabs()
        self.assertEqual(len(tabs), 3)
        def dimensions():
            y = self.app.ui_font.metrics('linespace') // 2 + self.app._dp(8)
            xs = {0: [], 1: [], 2: []}
            for x in range(notebook.winfo_width()):
                try:
                    index = notebook.index(f'@{x},{y}')
                except gui.tk.TclError:
                    continue
                if index in xs:
                    xs[index].append(x)
            bounds = []
            for index in (0, 1, 2):
                self.assertTrue(xs[index])
                x = xs[index][len(xs[index])//2]
                ys = []
                for y in range(self.app._dp(80)):
                    try:
                        if notebook.index(f'@{x},{y}') == index:
                            ys.append(y)
                    except gui.tk.TclError:
                        pass
                bounds.append((len(xs[index]), len(ys)))
            return bounds
        notebook.select(tabs[0])
        self.app.update()
        before = dimensions()
        notebook.select(tabs[1])
        self.app.update()
        middle = dimensions()
        notebook.select(tabs[2])
        self.app.update()
        after = dimensions()
        self.assertEqual(before, middle)
        self.assertEqual(before, after)
        self.assertEqual(before[0], before[1])
        self.assertEqual(before[1], before[2])

    def test_sidebar_hugs_controls_without_dead_void_even_on_tall_window(self):
        self.app.deiconify()
        self.app._apply_devices(['localhost:6520'], 'Connected.', '')
        self.app.geometry(f'{self.app._dp(1360)}x{self.app._dp(920)}+20+20')
        self._settle_layout()
        self.app._update_settings_scroll(True)
        self.app.update()
        gap = self.app.action_dock.winfo_rooty() - (
            self.app.details_button.winfo_rooty() + self.app.details_button.winfo_height()
        )
        self.assertLessEqual(gap, self.app._dp(24))
        self.assertLess(
            self.app.sidebar_card.winfo_height(),
            self.app.right_panel.winfo_height() - self.app._dp(120),
        )

    def test_legacy_tall_window_geometry_migrates_once_preserving_width_and_persists_on_idle_flush(self):
        self.gui_config.write_text(
            '[GUI]\ncontrol_mode = ADB\nwindow_geometry = 1380x940+40+40\nwindow_maximized = False\n',
            encoding='utf-8',
        )
        with patch.object(gui.RefreshGui, '_configure_scaling', lambda a: setattr(a, 'ui_scale', 1.0)), \
             patch.object(gui.RefreshGui, '_screen_work_area', return_value=(0, 0, 1920, 1040)), \
             patch.object(gui.window_state, 'is_geometry_visible', return_value=True), \
             patch.object(gui.window_state, 'fit_geometry', side_effect=lambda g, **kw: g):
            migrated_app = gui.RefreshGui()
            migrated_app.withdraw()
            try:
                self.assertEqual(migrated_app._window_geometry, '1380x620+40+40')
                migrated_app._flush_window_state()
            finally:
                migrated_app.destroy()
            saved_ini = self.gui_config.read_text(encoding='utf-8')
            self.assertIn('window_geometry = 1380x620+40+40', saved_ini)
            self.assertIn('window_layout = 2', saved_ini)

            # Once window_layout = 2 is saved, a custom tall window is never migrated again.
            self.gui_config.write_text(
                '[GUI]\ncontrol_mode = ADB\nwindow_geometry = 1380x940+40+40\nwindow_maximized = False\nwindow_layout = 2\n',
                encoding='utf-8',
            )
            custom_app = gui.RefreshGui()
            custom_app.withdraw()
            try:
                self.assertEqual(custom_app._window_geometry, '1380x940+40+40')
            finally:
                custom_app.destroy()

    def test_startup_preference_read_error_maps_setting_notice_label(self):
        self.gui_config.write_text('[GUI\nbroken_ini_without_closing_bracket\n', encoding='utf-8')
        err_app = gui.RefreshGui()
        err_app.withdraw()
        try:
            self.assertTrue(err_app.setting_notice.get())
            self.assertEqual(err_app.setting_notice_label.winfo_manager(), 'grid')
        finally:
            err_app.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
