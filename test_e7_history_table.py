"""Unit tests for F8: History table polish (local time, sorting, 500-row view, delete selected).

All tests are hermetic: temporary folders, patched HISTORY_FILE, no real engine,
ADB, network or user data. Tk windows run withdrawn.
"""
from __future__ import annotations

from contextlib import ExitStack
import configparser
from datetime import timedelta, timezone
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

if os.name != 'nt' and 'winsound' not in sys.modules:
    import e7_sound
    sys.modules['winsound'] = e7_sound

os.environ.setdefault('E7GUI_INSTANCE_NAME', f'E7GUITests-{os.getpid()}')
import e7_history
import e7_i18n
import e7_shop_refresh_gui as gui


def _make_app(test_case):
    """Build a hermetic, withdrawn RefreshGui pointing at a temporary folder."""
    stack = ExitStack()
    test_case.addCleanup(stack.close)
    root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
    gui_config = root / 'ShopRefreshGUI.ini'
    gui_config.write_text('[GUI]\ncontrol_mode = ADB\ndevice = localhost:5555\n', encoding='utf-8')
    history = root / 'ShopRefreshHistory' / 'ADB_History.csv'
    history.parent.mkdir(parents=True, exist_ok=True)
    for name, value in (
        ('APP_DIR', root),
        ('DATA_DIR', root),
        ('CONFIG_FILE', root / 'ADBconfig.ini'),
        ('GUI_CONFIG_FILE', gui_config),
        ('HISTORY_FILE', history),
    ):
        stack.enter_context(patch.object(gui, name, value))
    for method in ('refresh_devices', '_change_control_mode', '_maybe_show_credits', '_play_session_sound'):
        stack.enter_context(patch.object(gui.RefreshGui, method))
    stack.enter_context(patch.object(
        gui.RefreshGui, '_configure_scaling', lambda self_app: setattr(self_app, 'ui_scale', 1.0)))
    stack.enter_context(patch.object(gui.system_theme, 'windows_prefers_dark', return_value=None))
    app = gui.RefreshGui()
    stack.callback(app.destroy)
    app.withdraw()
    return app, root, history, gui_config


class LocalTimeTextTests(unittest.TestCase):
    """local_time_text converts aware UTC ISO strings to a target timezone and never crashes."""

    def test_utc_to_fixed_timezones_including_date_rollover(self):
        plus_2 = timezone(timedelta(hours=2))
        minus_5 = timezone(timedelta(hours=-5))
        self.assertEqual(
            e7_history.local_time_text('2026-10-05T14:30:00+00:00', tz=plus_2),
            '2026-10-05 16:30:00',
        )
        # Forward date rollover across midnight.
        self.assertEqual(
            e7_history.local_time_text('2026-10-05T23:30:00+00:00', tz=plus_2),
            '2026-10-06 01:30:00',
        )
        # Backward date rollover across midnight and month boundary.
        self.assertEqual(
            e7_history.local_time_text('2026-10-01T02:15:45+00:00', tz=minus_5),
            '2026-09-30 21:15:45',
        )
        # Trailing Z suffix and fractional seconds.
        self.assertEqual(
            e7_history.local_time_text('2026-10-05T14:30:05.987Z', tz=plus_2),
            '2026-10-05 16:30:05',
        )

    def test_empty_garbage_and_naive_strings_fall_back_safely(self):
        plus_2 = timezone(timedelta(hours=2))
        self.assertEqual(e7_history.local_time_text('', tz=plus_2), '')
        self.assertEqual(e7_history.local_time_text(None, tz=plus_2), '')
        self.assertEqual(e7_history.local_time_text('not-a-timestamp', tz=plus_2), 'not-a-timestamp')
        self.assertEqual(e7_history.local_time_text('2026-99-99T10:00:00+00:00', tz=plus_2), '2026-99-99 10:00:00')
        # Naive timestamps have no offset; keep their existing display text unshifted.
        self.assertEqual(e7_history.local_time_text('2026-10-05T14:30:00', tz=plus_2), '2026-10-05 14:30:00')


class DeleteSessionsTests(unittest.TestCase):
    """Pure file rewrite tests for e7_history.delete_sessions."""

    def test_archive_exact_bytes_and_preserve_header_and_kept_rows_byte_identical(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            csv_path = root / 'ADB_History.csv'
            archive_dir = root / 'archive'
            # Include UTF-8 BOM, CRLF endings, legacy 5-column header, quoted field and extra legacy column.
            header = b'\xef\xbb\xbfDuration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\r\n'
            row0 = b'"10.25",9,0,0,0\r\n'
            row1 = b'20,6,184000,1,0\r\n'
            row2 = b'30,3,18000,0,0,1\r\n'
            original = header + row0 + row1 + row2
            csv_path.write_bytes(original)

            indexed = e7_history.read_sessions_indexed(csv_path)
            self.assertEqual([idx for idx, _, _ in indexed], [0, 1, 2])
            archive = e7_history.delete_sessions(csv_path, [1], [indexed[1][2]], archive_dir)

            self.assertTrue(archive.is_file())
            self.assertEqual(archive.parent, archive_dir)
            self.assertEqual(archive.read_bytes(), original)
            self.assertEqual(csv_path.read_bytes(), header + row0 + row2)

    def test_deleting_one_of_two_identical_looking_rows_removes_only_targeted_index(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            csv_path = root / 'ADB_History.csv'
            archive_dir = root / 'archive'
            header = 'Session ID,Started at,Control mode,Mode,Outcome,Reason,Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal,Friendship points,Friendship bookmark,Legacy extra fields\n'
            # Two rows with identical visible columns, differing only in Session ID, plus a literal duplicate.
            r0 = 'id-first,2026-10-05T10:00:00+00:00,ADB,Normal,Finished,,60,30,184000,1,0,0,,\n'
            r1 = 'id-second,2026-10-05T10:00:00+00:00,ADB,Normal,Finished,,60,30,184000,1,0,0,,\n'
            r2 = 'id-second,2026-10-05T10:00:00+00:00,ADB,Normal,Finished,,60,30,184000,1,0,0,,\n'
            csv_path.write_text(header + r0 + r1 + r2, encoding='utf-8')

            indexed = e7_history.read_sessions_indexed(csv_path)
            e7_history.delete_sessions(csv_path, [1], [indexed[1][2]], archive_dir)
            self.assertEqual(csv_path.read_text(encoding='utf-8'), header + r0 + r2)

            # Now delete index 1 again (r2); r0 must remain untouched.
            indexed2 = e7_history.read_sessions_indexed(csv_path)
            e7_history.delete_sessions(csv_path, [1], [indexed2[1][2]], archive_dir)
            self.assertEqual(csv_path.read_text(encoding='utf-8'), header + r0)

    def test_changed_file_raises_error_and_leaves_file_and_archive_untouched(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            csv_path = root / 'ADB_History.csv'
            archive_dir = root / 'archive'
            header = 'Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n'
            csv_path.write_text(header + '10,3,0,0,0\n20,6,0,1,0\n', encoding='utf-8')
            indexed = e7_history.read_sessions_indexed(csv_path)

            # External modification changes row 1 before deletion runs.
            modified = (header + '10,3,0,0,0\n99,99,0,1,0\n').encode('utf-8')
            csv_path.write_bytes(modified)
            with self.assertRaises(e7_history.HistoryChangedError):
                e7_history.delete_sessions(csv_path, [1], [indexed[1][2]], archive_dir)
            self.assertEqual(csv_path.read_bytes(), modified)
            self.assertFalse(archive_dir.exists())

            # External truncation removes row 1 completely.
            truncated = (header + '10,3,0,0,0\n').encode('utf-8')
            csv_path.write_bytes(truncated)
            with self.assertRaises(e7_history.HistoryChangedError):
                e7_history.delete_sessions(csv_path, [1], [indexed[1][2]], archive_dir)
            self.assertEqual(csv_path.read_bytes(), truncated)
            self.assertFalse(archive_dir.exists())

    def test_multi_select_and_multiline_quoted_reason(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            csv_path = root / 'ADB_History.csv'
            archive_dir = root / 'archive'
            header = 'Session ID,Started at,Control mode,Mode,Outcome,Reason,Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal,Friendship points,Friendship bookmark,Legacy extra fields\n'
            r0 = 's0,2026-10-01T10:00:00+00:00,ADB,Normal,Finished,"line1\nline2",10,3,0,0,0,0,,\n'
            r1 = 's1,2026-10-02T10:00:00+00:00,ADB,Normal,Finished,ok,20,6,0,0,0,0,,\n'
            r2 = 's2,2026-10-03T10:00:00+00:00,ADB,Normal,Finished,"keep\nmultiline",30,9,0,0,0,0,,\n'
            r3 = 's3,2026-10-04T10:00:00+00:00,ADB,Normal,Finished,bye,40,12,0,0,0,0,,\n'
            original = (header + r0 + r1 + r2 + r3).encode('utf-8')
            csv_path.write_bytes(original)

            indexed = e7_history.read_sessions_indexed(csv_path)
            archive = e7_history.delete_sessions(
                csv_path, [0, 3], [indexed[0][2], indexed[3][2]], archive_dir,
            )
            self.assertEqual(archive.read_bytes(), original)
            self.assertEqual(csv_path.read_bytes(), (header + r1 + r2).encode('utf-8'))

    def test_failed_replace_keeps_original_csv_and_cleans_temp_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            csv_path = root / 'ADB_History.csv'
            archive_dir = root / 'archive'
            original = b'Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n10,3,0,0,0\n20,6,0,0,0\n'
            csv_path.write_bytes(original)
            indexed = e7_history.read_sessions_indexed(csv_path)

            with patch.object(Path, 'replace', side_effect=OSError('locked')):
                with self.assertRaises(OSError):
                    e7_history.delete_sessions(csv_path, [0], [indexed[0][2]], archive_dir)
            self.assertEqual(csv_path.read_bytes(), original)
            self.assertEqual(list(root.glob('*.csv.tmp')), [])


class HistoryTableSortingTests(unittest.TestCase):
    """Sortable columns: numeric, duration, time, case-insensitive text, missing last, arrows, tags, reload."""

    HEADER = (
        'Session ID,Started at,Control mode,Mode,Outcome,Reason,Duration,Skystone spent,'
        'Gold spent,Covenant bookmark,Mystic medal,Friendship points,Friendship bookmark,Legacy extra fields\n'
    )

    def _write_sample(self, path):
        rows = [
            # id, started, control, mode, outcome, reason, duration, skystone, gold, cov, mys, friend
            'r1,2026-10-05T10:00:00+00:00,Mouse,Normal,charlie,r1,3605,1000,1840000,10,1,2,,\n',
            'r2,2026-10-05T11:00:00+02:00,ADB,Debug,alpha,r2,9,9,0,0,0,,,\n',
            'r3,,Background,Normal,Bravo,r3,65,20,280000,2,0,10,,\n',
            'r4,2026-10-05T12:00:00+00:00,ADB,Normal,,r4,,100,920000,5,3,1,,\n',
        ]
        path.write_text(self.HEADER + ''.join(rows), encoding='utf-8')

    def _column_values(self, app, col_index):
        return [str(app.history.item(item, 'values')[col_index]) for item in app.history.get_children()]

    def test_numeric_duration_time_text_missing_last_arrows_tags_and_reload(self):
        app, _, history, gui_config = _make_app(self)
        self._write_sample(history)
        app.refresh_history()

        # Default order is newest first (r4, r3, r2, r1) with plain headings (no arrows).
        self.assertEqual(self._column_values(app, 2), ['100', '20', '9', '1,000'])
        # Started at column renders aware UTC ISO values via local_time_text (no +00:00 or T).
        self.assertEqual(
            self._column_values(app, 7),
            [
                e7_history.local_time_text('2026-10-05T12:00:00+00:00'),
                '',
                e7_history.local_time_text('2026-10-05T11:00:00+02:00'),
                e7_history.local_time_text('2026-10-05T10:00:00+00:00'),
            ],
        )
        for key in app.history['columns']:
            heading = app.history.heading(key, 'text')
            self.assertNotIn('▲', heading)
            self.assertNotIn('▼', heading)

        # Numeric sort via Tk heading command: 9 < 20 < 100 < 1,000 (not lexical '1,000' < '100').
        cmd = app.history.heading('skystone', 'command')
        self.assertTrue(cmd)
        app.tk.call(cmd)
        self.assertEqual(self._column_values(app, 2), ['9', '20', '100', '1,000'])
        self.assertEqual(app.history.heading('skystone', 'text'), 'Skystone ▲')
        self.assertEqual(app.history.heading('gold', 'text'), 'Gold')

        # Click again -> reverses direction and flips arrow.
        app._sort_history('skystone')
        self.assertEqual(self._column_values(app, 2), ['1,000', '100', '20', '9'])
        self.assertEqual(app.history.heading('skystone', 'text'), 'Skystone ▼')

        # Check zebra 'even' re-tagging and preservation of 'debug' tag (r2 is last -> index 3, still Debug).
        items = app.history.get_children()
        self.assertEqual(tuple(app.history.item(items[0], 'tags')), ('even',))
        self.assertEqual(tuple(app.history.item(items[1], 'tags')), ())
        self.assertEqual(tuple(app.history.item(items[2], 'tags')), ('even',))
        self.assertEqual(tuple(app.history.item(items[3], 'tags')), ('debug',))

        # Duration sorts by seconds (9 < 65 < 3605), missing value ('—') last in BOTH directions.
        app._sort_history('duration')
        self.assertEqual(self._column_values(app, 1), ['0m 09s', '1m 05s', '1h 00m 05s', '—'])
        self.assertEqual(app.history.heading('duration', 'text'), 'Duration ▲')
        self.assertEqual(app.history.heading('skystone', 'text'), 'Skystone')
        app._sort_history('duration')
        self.assertEqual(self._column_values(app, 1), ['1h 00m 05s', '1m 05s', '0m 09s', '—'])
        self.assertEqual(app.history.heading('duration', 'text'), 'Duration ▼')

        # Started sorts chronologically (11:00+02:00 == 09:00Z < 10:00Z < 12:00Z); empty last both ways.
        app._sort_history('started')
        self.assertEqual(self._column_values(app, 2), ['9', '1,000', '100', '20'])
        app._sort_history('started')
        self.assertEqual(self._column_values(app, 2), ['100', '1,000', '9', '20'])

        # Text column sorts case-insensitively (alpha < Bravo < charlie), empty last both ways.
        app._sort_history('outcome')
        self.assertEqual(self._column_values(app, 9), ['alpha', 'Bravo', 'charlie', ''])
        app._sort_history('outcome')
        self.assertEqual(self._column_values(app, 9), ['charlie', 'Bravo', 'alpha', ''])

        # Sort survives refresh_history() and _poll_history() when new rows arrive, and is not saved to INI.
        app._sort_history('skystone')  # ascending: 9, 20, 100, 1,000
        with history.open('a', encoding='utf-8') as stream:
            stream.write('r5,2026-10-05T13:00:00+00:00,ADB,Normal,Finished,r5,15,50,0,0,0,0,,\n')
        app._poll_history()
        self.assertEqual(self._column_values(app, 2), ['9', '20', '50', '100', '1,000'])
        self.assertEqual(app.history.heading('skystone', 'text'), 'Skystone ▲')
        app._write_sound_preference()
        parser = configparser.ConfigParser()
        parser.read(gui_config, encoding='utf-8')
        self.assertFalse(any('sort' in key for key in parser['GUI']))

    def test_numeric_sort_works_with_pt_br_thousands_separators(self):
        previous = e7_i18n.current_locale()
        e7_i18n.set_locale('pt_BR')
        self.addCleanup(e7_i18n.set_locale, previous)
        app, _, history, _ = _make_app(self)
        history.write_text(
            'Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n'
            '10,1000,0,0,0\n10,9,0,0,0\n10,200,0,0,0\n',
            encoding='utf-8',
        )
        app.refresh_history()
        app._sort_history('skystone')
        self.assertEqual(self._column_values(app, 2), ['9', '200', '1.000'])


class HistoryTableLimitTests(unittest.TestCase):
    """500-row view limit, notice count, and vertical scrollbar."""

    def test_600_rows_shows_latest_500_with_matching_notice_and_yscroll(self):
        app, _, history, _ = _make_app(self)
        lines = ['Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n']
        lines.extend(f'{i},{i * 3},0,0,0\n' for i in range(1, 601))
        history.write_text(''.join(lines), encoding='utf-8')

        app.refresh_history()
        children = app.history.get_children()
        self.assertEqual(gui.HISTORY_VIEW_LIMIT, 500)
        self.assertEqual(len(children), 500)
        # Newest row (600 -> 1,800) is first; oldest shown row (101 -> 303) is last.
        self.assertEqual(str(app.history.item(children[0], 'values')[2]), '1,800')
        self.assertEqual(str(app.history.item(children[-1], 'values')[2]), '303')
        self.assertEqual(app.history_notice.get(), gui.t('history.recent_count', count=500))
        self.assertTrue(app.history_yscroll.winfo_exists())
        self.assertTrue(str(app.history.cget('yscrollcommand')))

        # Deleting the oldest shown row (101) removes file data-row index 100, leaving 599 rows total.
        app.history.selection_set(children[-1])
        app.update()
        with patch.object(gui.messagebox, 'askyesno', return_value=True):
            app.delete_history_button.invoke()
        remaining = e7_history.read_sessions(history)
        self.assertEqual(len(remaining), 599)
        self.assertEqual(remaining[99]['Duration'], '100')
        self.assertEqual(remaining[100]['Duration'], '102')


class HistoryTableDeleteGuiTests(unittest.TestCase):
    """GUI Delete selected button, Delete key, enable/disable state, confirm No/Yes, and guards."""

    def test_button_disabled_without_selection_and_while_running(self):
        app, _, history, _ = _make_app(self)
        history.write_text(
            'Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n'
            '10,3,0,0,0\n20,6,0,0,0\n',
            encoding='utf-8',
        )
        app.refresh_history()
        self.assertTrue(app.delete_history_button.instate(['disabled']))

        rows = app.history.get_children()
        app.history.selection_set(rows[0])
        app.update()
        self.assertFalse(app.delete_history_button.instate(['disabled']))

        # Disabled while a session runs, and _delete_selected_history refuses without prompting.
        app.process = Mock()
        app.process.poll.return_value = None
        app._set_controls(True)
        self.assertTrue(app.delete_history_button.instate(['disabled']))
        with patch.object(gui.messagebox, 'askyesno') as ask:
            app._delete_selected_history()
            ask.assert_not_called()
        app.process = None

        # Also refuses during a connection check.
        app._checking_connection = True
        with patch.object(gui.messagebox, 'askyesno') as ask:
            app._delete_selected_history()
            ask.assert_not_called()
        app._checking_connection = False

        # Re-enables once idle with selection still present; disables when cleared.
        app._set_controls(False)
        self.assertFalse(app.delete_history_button.instate(['disabled']))
        app.history.selection_remove(rows[0])
        app.update()
        self.assertTrue(app.delete_history_button.instate(['disabled']))

    def test_confirm_no_changes_nothing_and_confirm_yes_deletes_selected_rows(self):
        app, _, history, _ = _make_app(self)
        original = (
            b'Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\r\n'
            b'10,3,0,0,0\r\n'
            b'20,6,0,1,0\r\n'
            b'30,9,0,0,1\r\n'
        )
        history.write_bytes(original)
        app.refresh_history()
        rows = app.history.get_children()
        # Displayed newest-first: rows[0] is 30/9 (index 2), rows[1] is 20/6 (index 1), rows[2] is 10/3 (index 0).
        app.history.selection_set(rows[1])
        app.update()

        with patch.object(gui.messagebox, 'askyesno', return_value=False):
            app.delete_history_button.invoke()
        self.assertEqual(history.read_bytes(), original)
        self.assertFalse((history.parent / 'archive').exists())
        self.assertEqual(len(app.history.get_children()), 3)

        # Confirm Yes removes only the middle row (index 1), archives original, refreshes, and disables button.
        with patch.object(gui.messagebox, 'askyesno', return_value=True):
            app.delete_history_button.invoke()
        archives = list((history.parent / 'archive').glob('*.csv'))
        self.assertEqual(len(archives), 1)
        self.assertEqual(archives[0].read_bytes(), original)
        expected_after = (
            b'Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\r\n'
            b'10,3,0,0,0\r\n'
            b'30,9,0,0,1\r\n'
        )
        self.assertEqual(history.read_bytes(), expected_after)
        self.assertEqual(len(app.history.get_children()), 2)
        self.assertTrue(app.delete_history_button.instate(['disabled']))
        self.assertEqual(app.history_notice.get(), gui.t('history.deleted_single'))

        # Multi-select + Delete key binding removes both remaining rows.
        self.assertTrue(app.history.bind('<Delete>'))
        remaining = app.history.get_children()
        app.history.selection_set(*remaining)
        app.update()
        with patch.object(gui.messagebox, 'askyesno', return_value=True):
            app._delete_selected_history()
        self.assertEqual(history.read_bytes(), b'Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\r\n')
        self.assertEqual(len(app.history.get_children()), 0)
        self.assertEqual(app.history_notice.get(), gui.t('history.deleted_count', count=2))

    def test_external_change_before_gui_delete_shows_error_and_leaves_file_unchanged(self):
        app, _, history, _ = _make_app(self)
        history.write_text(
            'Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n10,3,0,0,0\n',
            encoding='utf-8',
        )
        app.refresh_history()
        row, = app.history.get_children()
        app.history.selection_set(row)
        app.update()

        changed = b'Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n99,99,0,0,0\n'
        history.write_bytes(changed)
        with patch.object(gui.messagebox, 'askyesno', return_value=True), \
                patch.object(gui.messagebox, 'showerror') as error:
            app.delete_history_button.invoke()
        error.assert_called_once()
        self.assertEqual(error.call_args.args[1], gui.t('history.delete_changed'))
        self.assertEqual(history.read_bytes(), changed)


if __name__ == '__main__':
    unittest.main(verbosity=2)
