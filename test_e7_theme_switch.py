"""Tests for the morphing header theme icon button, cycling, animation, and INI migration."""
from __future__ import annotations

from contextlib import ExitStack
import configparser
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if os.name != 'nt' and 'winsound' not in sys.modules:
    import e7_sound
    sys.modules['winsound'] = e7_sound

import e7_appearance
import e7_i18n
import e7_shop_refresh_gui as gui
import e7_system_theme as system_theme


def _button_image_name(button):
    value = button.cget('image')
    if isinstance(value, (tuple, list)):
        return str(value[0]) if value else ''
    return str(value)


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

        def cleanup():
            try:
                if app.winfo_exists():
                    app.destroy()
            except gui.tk.TclError:
                pass

        stack.callback(cleanup)
        app.withdraw()
        return app, gui_config, state

    def _finish_animation(self, app):
        steps = 0
        while app._theme_anim_job is not None:
            app._step_theme_animation()
            steps += 1
            self.assertLessEqual(steps, e7_appearance.THEME_MORPH_FRAMES + 2)
        return steps

    def test_single_icon_button_structure_focus_hints_and_removed_legacy_widgets(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            app, _config, _state = self._make_app(stack, Path(temporary), system_dark=False)
            self.assertIsInstance(app.theme_button, gui.ttk.Button)
            self.assertIsInstance(app.theme_hint, e7_appearance.ThemeHint)
            for removed in (
                'theme_switch', 'theme_buttons', 'theme_hints', 'theme_segment_font',
                'follow_theme_check', 'follow_system_theme', '_toggle_dark_mode',
            ):
                with self.subTest(removed=removed):
                    self.assertFalse(hasattr(app, removed))
            self.assertEqual(app.theme_mode.get(), 'system')
            self.assertIn(str(app.theme_button.cget('takefocus')), ('1', 'True', 'true'))
            self.assertNotIn(app.theme_button, app.settings_widgets)
            # Tooltip describes current mode and next click target.
            self.assertEqual(app.theme_hint.text(), e7_i18n.t('theme.hint_system'))
            self.assertIn('System', app.theme_hint.text())
            self.assertIn('Light', app.theme_hint.text())
            # Stays enabled while a session runs.
            app._set_controls(True)
            self.assertFalse(app.theme_button.instate(['disabled']))
            app._set_controls(False)

    def test_cycle_order_tooltip_saves_mode_and_follows_windows_in_system_mode(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            app, config, state = self._make_app(stack, Path(temporary), system_dark=True)
            # Default is System -> follows Windows (dark).
            self.assertEqual(app.theme_mode.get(), 'system')
            self.assertTrue(app.dark_mode.get())
            self.assertEqual(app.settings_canvas.cget('background'), '#111827')
            self.assertEqual(app.theme_hint.text(), e7_i18n.t('theme.hint_system'))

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

            # Click 1: System -> Light (ignores Windows dark).
            state['dark'] = True
            app.theme_button.invoke()
            self._finish_animation(app)
            self.assertEqual(app.theme_mode.get(), 'light')
            self.assertFalse(app.dark_mode.get())
            self.assertEqual(app.theme_hint.text(), e7_i18n.t('theme.hint_light'))
            self.assertFalse(app._sync_system_theme())
            app._poll_system_theme()
            self.assertFalse(app.dark_mode.get())
            parser = configparser.ConfigParser()
            parser.read(config, encoding='utf-8')
            self.assertEqual(parser.get('GUI', 'theme'), 'light')
            self.assertFalse(parser.getboolean('GUI', 'dark_mode'))
            self.assertFalse(parser.getboolean('GUI', 'follow_system_theme'))

            # Click 2: Light -> Dark (ignores Windows light).
            state['dark'] = False
            app.theme_button.invoke()
            self._finish_animation(app)
            self.assertEqual(app.theme_mode.get(), 'dark')
            self.assertTrue(app.dark_mode.get())
            self.assertEqual(app.settings_canvas.cget('background'), '#111827')
            self.assertEqual(app.theme_hint.text(), e7_i18n.t('theme.hint_dark'))
            self.assertFalse(app._sync_system_theme())
            app._poll_system_theme()
            self.assertTrue(app.dark_mode.get())
            parser = configparser.ConfigParser()
            parser.read(config, encoding='utf-8')
            self.assertEqual(parser.get('GUI', 'theme'), 'dark')
            self.assertTrue(parser.getboolean('GUI', 'dark_mode'))
            self.assertFalse(parser.getboolean('GUI', 'follow_system_theme'))

            # Click 3: Dark -> System (matches Windows light immediately).
            app.theme_button.invoke()
            self._finish_animation(app)
            self.assertEqual(app.theme_mode.get(), 'system')
            self.assertFalse(app.dark_mode.get())
            self.assertEqual(app.theme_hint.text(), e7_i18n.t('theme.hint_system'))
            parser = configparser.ConfigParser()
            parser.read(config, encoding='utf-8')
            self.assertEqual(parser.get('GUI', 'theme'), 'system')
            self.assertFalse(parser.getboolean('GUI', 'dark_mode'))
            self.assertTrue(parser.getboolean('GUI', 'follow_system_theme'))

    def test_theme_icons_draw_all_states_and_rebuild_on_theme_change(self):
        if e7_appearance.Image is None:
            self.skipTest('Pillow unavailable')
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            app, _config, _state = self._make_app(stack, Path(temporary), system_dark=False)
            for dark in (False, True):
                pil_bytes = {}
                for mode in gui.THEME_MODES:
                    with self.subTest(mode=mode, dark=dark):
                        icon = e7_appearance.theme_icon(app, mode, 25, dark)
                        self.assertIsNotNone(icon)
                        self.assertEqual((icon.width(), icon.height()), (25, 25))
                        pil_bytes[mode] = e7_appearance._theme_pil_image(mode, 25, dark).tobytes()
                self.assertEqual(len(set(pil_bytes.values())), 3)
            self.assertNotEqual(
                e7_appearance._theme_pil_image('system', 25, False).tobytes(),
                e7_appearance._theme_pil_image('system', 25, True).tobytes(),
            )
            light_images = dict(app.theme_images)
            self.assertEqual(set(light_images), set(gui.THEME_MODES))
            self.assertEqual(_button_image_name(app.theme_button), str(light_images['system']))
            app._select_theme_mode('dark')
            self.assertIsNot(app.theme_images['dark'], light_images['dark'])
            self.assertEqual(_button_image_name(app.theme_button), str(app.theme_images['dark']))

    def test_morph_frames_count_and_cache(self):
        if e7_appearance.Image is None:
            self.skipTest('Pillow unavailable')
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            app, _config, _state = self._make_app(stack, Path(temporary), system_dark=False)
            for from_mode, to_mode in (('system', 'light'), ('light', 'dark'), ('dark', 'system')):
                for dark in (False, True):
                    with self.subTest(transition=(from_mode, to_mode), dark=dark):
                        first = e7_appearance.theme_morph_frames(app, from_mode, to_mode, 25, dark)
                        self.assertEqual(len(first), e7_appearance.THEME_MORPH_FRAMES)
                        for frame in first:
                            self.assertEqual((frame.width(), frame.height()), (25, 25))
                        second = e7_appearance.theme_morph_frames(app, from_mode, to_mode, 25, dark)
                        self.assertIs(first, second)
            other_theme = e7_appearance.theme_morph_frames(app, 'light', 'dark', 25, False)
            dark_theme = e7_appearance.theme_morph_frames(app, 'light', 'dark', 25, True)
            other_size = e7_appearance.theme_morph_frames(app, 'light', 'dark', 32, True)
            self.assertIsNot(other_theme, dark_theme)
            self.assertIsNot(dark_theme, other_size)
            pil_frames = e7_appearance._theme_morph_pil_frames('light', 'dark', 25, True)
            self.assertEqual(len(pil_frames), e7_appearance.THEME_MORPH_FRAMES)
            self.assertNotEqual(pil_frames[0].tobytes(), pil_frames[len(pil_frames) // 2].tobytes())
            self.assertNotEqual(pil_frames[len(pil_frames) // 2].tobytes(), pil_frames[-1].tobytes())

    def test_animation_steps_interrupting_click_and_destroy_cancel(self):
        if e7_appearance.Image is None:
            self.skipTest('Pillow unavailable')
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            app, config, _state = self._make_app(stack, Path(temporary), system_dark=False)
            # Full morph driven directly via _step_theme_animation without waiting on timers.
            app.theme_button.invoke()  # system -> light
            self.assertEqual(app.theme_mode.get(), 'light')
            self.assertIsNotNone(app._theme_anim_job)
            self.assertEqual(len(app._theme_anim_frames), e7_appearance.THEME_MORPH_FRAMES)
            steps = self._finish_animation(app)
            self.assertEqual(steps, e7_appearance.THEME_MORPH_FRAMES - 1)
            self.assertIsNone(app._theme_anim_job)
            self.assertEqual(app._theme_anim_frames, ())
            self.assertEqual(_button_image_name(app.theme_button), str(app.theme_images['light']))

            # Clicking mid-animation cancels the pending after job and jumps to the new target.
            app.theme_button.invoke()  # light -> dark
            self.assertEqual(app.theme_mode.get(), 'dark')
            self.assertIsNotNone(app._theme_anim_job)
            app._step_theme_animation()
            app._step_theme_animation()
            self.assertIsNotNone(app._theme_anim_job)
            app.theme_button.invoke()  # dark -> system while still animating
            self.assertIsNone(app._theme_anim_job)
            self.assertEqual(app._theme_anim_frames, ())
            self.assertEqual(app.theme_mode.get(), 'system')
            self.assertFalse(app.dark_mode.get())
            self.assertEqual(_button_image_name(app.theme_button), str(app.theme_images['system']))
            parser = configparser.ConfigParser()
            parser.read(config, encoding='utf-8')
            self.assertEqual(parser.get('GUI', 'theme'), 'system')
            # Stepping after cancellation is a harmless no-op.
            app._step_theme_animation()
            self.assertEqual(_button_image_name(app.theme_button), str(app.theme_images['system']))

            # Window destroy cancels an active animation job cleanly.
            app.theme_button.invoke()  # system -> light
            self.assertIsNotNone(app._theme_anim_job)
            app.destroy()
            self.assertIsNone(app._theme_anim_job)

    def test_no_pil_fallback_uses_short_text_labels(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as stack:
            stack.enter_context(patch.object(e7_appearance, 'Image', None))
            app, _config, _state = self._make_app(stack, Path(temporary), system_dark=False)
            self.assertIsNone(e7_appearance.theme_icon(app, 'system', 25, False))
            self.assertEqual(e7_appearance.theme_morph_frames(app, 'light', 'dark', 25, True), ())
            self.assertEqual(_button_image_name(app.theme_button), '')
            self.assertEqual(app.theme_button.cget('text'), e7_i18n.t('theme.system'))
            for expected_mode, expected_key in (
                ('light', 'theme.light'),
                ('dark', 'theme.dark'),
                ('system', 'theme.system'),
            ):
                app.theme_button.invoke()
                self.assertEqual(app.theme_mode.get(), expected_mode)
                self.assertIsNone(app._theme_anim_job)
                self.assertEqual(_button_image_name(app.theme_button), '')
                self.assertEqual(app.theme_button.cget('text'), e7_i18n.t(expected_key))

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
        for key in (
            'theme.system', 'theme.light', 'theme.dark',
            'theme.hint_system', 'theme.hint_light', 'theme.hint_dark',
        ):
            en = e7_i18n.t(key, 'en')
            pt = e7_i18n.t(key, 'pt_BR')
            self.assertNotEqual(en, key)
            self.assertNotEqual(pt, key)
            self.assertNotEqual(en, pt)
        locale_dir = Path(__file__).resolve().parent / 'locales'
        for name in ('en.json', 'pt_BR.json'):
            catalog = json.loads((locale_dir / name).read_text(encoding='utf-8'))
            for removed in ('theme.system_hint', 'theme.light_hint', 'theme.dark_hint'):
                self.assertNotIn(removed, catalog)


if __name__ == '__main__':
    unittest.main()
