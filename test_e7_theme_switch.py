"""Tests for the 3-way System | Light | Dark header theme switch and INI migration."""
from __future__ import annotations

from contextlib import ExitStack
import configparser
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if os.name != 'nt' and 'winsound' not in sys.modules:
    import e7_sound
    sys.modules['winsound'] = e7_sound

import e7_i18n
import e7_shop_refresh_gui as gui
import e7_system_theme as system_theme


class ThemeMigrationTests(unittest.TestCase):
    def _parse(self, ini_text):
        parser = configparser.ConfigParser()
        parser.read_string(ini_text)
        return parser

    def test_read_theme_preference_migrates_legacy_keys(self):
        cases = (
            ('[GUI]\n', ('system', False)),
            ('[GUI]\nfollow_system_theme = True\n', ('system', False)),
            ('[GUI]\nfollow_system_theme = True\ndark_mode = True\n', ('system', True)),
            ('[GUI]\nfollow_system_theme = True\ndark_mode = False\n', ('system', False)),
            ('[GUI]\nfollow_system_theme = False\ndark_mode = True\n', ('dark', True)),
            ('[GUI]\nfollow_system_theme = False\ndark_mode = False\n', ('light', False)),
            ('[GUI]\nfollow_system_theme = False\n', ('light', False)),
            ('[GUI]\ndark_mode = True\n', ('dark', True)),
            ('[GUI]\ndark_mode = False\n', ('light', False)),
            ('[GUI]\ntheme = system\ndark_mode = True\n', ('system', True)),
            ('[GUI]\ntheme = light\ndark_mode = True\nfollow_system_theme = True\n', ('light', True)),
            ('[GUI]\ntheme = dark\ndark_mode = False\nfollow_system_theme = True\n', ('dark', False)),
            ('[GUI]\ntheme = DARK\n', ('dark', False)),
            ('[GUI]\ntheme = invalid\n', ('system', False)),
            ('[GUI]\ntheme = invalid\ndark_mode = True\n', ('dark', True)),
            ('[GUI]\nfollow_system_theme = maybe\n', ('system', False)),
            ('[GUI]\nfollow_system_theme = maybe\ndark_mode = True\n', ('dark', True)),
            ('[GUI]\nfollow_system_theme = maybe\ndark_mode = False\n', ('light', False)),
        )
        for text, expected in cases:
            with self.subTest(ini=text.strip()):
                self.assertEqual(gui.read_theme_preference(self._parse(text)), expected)


class ThemeSwitchGuiTests(unittest.TestCase):
    def _make_app(self, stack, root, ini_body='', *, system_dark=None):
        gui_config = root / 'ShopRefreshGUI.ini'
        gui_config.write_text('[GUI]\ncontrol_mode = ADB\n' + ini_body, encoding='utf-8')
        state = {'dark': system_dark}
        for name, value in (
            ('APP_DIR', root),
            ('DATA_DIR', root),
            ('CONFIG_FILE', root / 'ADBconfig.ini'),
            ('GUI_CONFIG_FILE', gui_config),
            ('HISTORY_FILE', root / 'history.csv'),
        ):
            stack.enter_context(patch.object(gui, name, value))
        for method in ('refresh_devices', '_change_control_mode', '_maybe_show_credits'):
            stack.enter_context(patch.object(gui.RefreshGui, method))
        stack.enter_context(patch.object(
            gui.RefreshGui, '_configure_scaling', lambda self_app: setattr(self_app, 'ui_scale', 1.0)))
        stack.enter_context(patch.object(system_theme, 'windows_prefers_dark', lambda **kw: state['dark']))
        app = gui.RefreshGui()
        stack.callback(app.destroy)
        app.withdraw()
        return app, gui_config, state

    def test_three_way_switch_structure_hints_focus_and_removed_legacy_widgets(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            app, _config, _state = self._make_app(stack, Path(temporary), system_dark=False)
            self.assertEqual(tuple(app.theme_buttons), ('system', 'light', 'dark'))
            self.assertFalse(hasattr(app, 'follow_theme_check'))
            self.assertFalse(hasattr(app, 'follow_system_theme'))
            self.assertFalse(hasattr(app, 'theme_button'))
            self.assertFalse(hasattr(app, '_toggle_dark_mode'))
            self.assertEqual(app.theme_mode.get(), 'system')
            self.assertTrue(app.theme_buttons['system'].instate(['selected']))
            self.assertFalse(app.theme_buttons['light'].instate(['selected']))
            self.assertFalse(app.theme_buttons['dark'].instate(['selected']))
            for mode, button in app.theme_buttons.items():
                with self.subTest(mode=mode):
                    self.assertIn(str(button.cget('takefocus')), ('1', 'True', 'true'))
                    self.assertIn(mode, app.theme_hints)
                    self.assertTrue(app.theme_hints[mode].text())
            # Stays enabled while a session runs.
            app._set_controls(True)
            for button in app.theme_buttons.values():
                self.assertFalse(button.instate(['disabled']))
            app._set_controls(False)

    def test_system_follows_windows_and_light_or_dark_ignores_it(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            app, config, state = self._make_app(stack, Path(temporary), system_dark=True)
            # Default is System -> follows Windows (dark).
            self.assertEqual(app.theme_mode.get(), 'system')
            self.assertTrue(app.dark_mode.get())
            self.assertEqual(app.settings_canvas.cget('background'), '#111827')

            # Windows flips to light -> System poll follows and updates effective dark_mode in INI.
            state['dark'] = False
            app._poll_system_theme()
            self.assertEqual(app.theme_mode.get(), 'system')
            self.assertFalse(app.dark_mode.get())
            self.assertEqual(app.settings_canvas.cget('background'), '#f3f5f8')
            parser = configparser.ConfigParser()
            parser.read(config, encoding='utf-8')
            self.assertEqual(parser.get('GUI', 'theme'), 'system')
            self.assertFalse(parser.getboolean('GUI', 'dark_mode'))
            self.assertTrue(parser.getboolean('GUI', 'follow_system_theme'))

            # Fixed Dark ignores Windows light.
            app.theme_buttons['dark'].invoke()
            self.assertEqual(app.theme_mode.get(), 'dark')
            self.assertTrue(app.dark_mode.get())
            self.assertTrue(app.theme_buttons['dark'].instate(['selected']))
            self.assertFalse(app._sync_system_theme())
            app._poll_system_theme()
            self.assertTrue(app.dark_mode.get())
            parser = configparser.ConfigParser()
            parser.read(config, encoding='utf-8')
            self.assertEqual(parser.get('GUI', 'theme'), 'dark')
            self.assertTrue(parser.getboolean('GUI', 'dark_mode'))
            self.assertFalse(parser.getboolean('GUI', 'follow_system_theme'))

            # Fixed Light ignores Windows dark.
            state['dark'] = True
            app.theme_buttons['light'].invoke()
            self.assertEqual(app.theme_mode.get(), 'light')
            self.assertFalse(app.dark_mode.get())
            self.assertTrue(app.theme_buttons['light'].instate(['selected']))
            self.assertFalse(app._sync_system_theme())
            app._poll_system_theme()
            self.assertFalse(app.dark_mode.get())
            parser = configparser.ConfigParser()
            parser.read(config, encoding='utf-8')
            self.assertEqual(parser.get('GUI', 'theme'), 'light')
            self.assertFalse(parser.getboolean('GUI', 'dark_mode'))
            self.assertFalse(parser.getboolean('GUI', 'follow_system_theme'))

            # Switching back to System matches Windows (currently dark) immediately.
            app.theme_buttons['system'].invoke()
            self.assertEqual(app.theme_mode.get(), 'system')
            self.assertTrue(app.dark_mode.get())
            self.assertTrue(app.theme_buttons['system'].instate(['selected']))
            parser = configparser.ConfigParser()
            parser.read(config, encoding='utf-8')
            self.assertEqual(parser.get('GUI', 'theme'), 'system')
            self.assertTrue(parser.getboolean('GUI', 'dark_mode'))
            self.assertTrue(parser.getboolean('GUI', 'follow_system_theme'))

    def test_startup_migrates_legacy_inis(self):
        cases = (
            ('', True, 'system', True),
            ('follow_system_theme = True\ndark_mode = False\n', True, 'system', True),
            ('follow_system_theme = False\ndark_mode = True\n', False, 'dark', True),
            ('follow_system_theme = False\ndark_mode = False\n', True, 'light', False),
            ('dark_mode = True\n', False, 'dark', True),
            ('dark_mode = False\n', True, 'light', False),
            ('theme = light\ndark_mode = True\n', True, 'light', False),
            ('theme = dark\ndark_mode = False\n', False, 'dark', True),
            ('theme = system\ndark_mode = True\n', None, 'system', True),
        )
        for ini_body, system_dark, expected_mode, expected_dark in cases:
            with self.subTest(ini=ini_body.strip(), system_dark=system_dark), \
                    tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
                app, _config, _state = self._make_app(stack, Path(temporary), ini_body, system_dark=system_dark)
                self.assertEqual(app.theme_mode.get(), expected_mode)
                self.assertEqual(app.dark_mode.get(), expected_dark)

    def test_theme_locale_keys_exist_in_en_and_pt_br(self):
        for key in ('theme.system', 'theme.light', 'theme.dark',
                    'theme.system_hint', 'theme.light_hint', 'theme.dark_hint'):
            en = e7_i18n.t(key, 'en')
            pt = e7_i18n.t(key, 'pt_BR')
            self.assertNotEqual(en, key)
            self.assertNotEqual(pt, key)
            self.assertNotEqual(en, pt)


if __name__ == '__main__':
    unittest.main()
