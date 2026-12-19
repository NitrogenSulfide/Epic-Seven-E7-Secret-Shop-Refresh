from contextlib import ExitStack
import json
import sys
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

import e7_i18n
import e7_shop_refresh_gui as gui

MATRIX = [
    (1920, 1080, 1),
    (1920, 1080, 1.25),
    (1920, 1080, 1.5),
    (1920, 1080, 2),
    (2560, 1440, 1),
    (2560, 1440, 1.5),
    (2560, 1440, 2),
    (3840, 2160, 1.5),
    (3840, 2160, 2),
    (3840, 2160, 2.5),
    (3840, 2160, 3),
]


def settle(app):
    # Let the existing 35ms layout and scenery debounce timers run.
    deadline = time.monotonic() + .35
    while time.monotonic() < deadline:
        app.update()
        time.sleep(.01)


def main():
    results = []
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        history = root / "history.csv"
        history.write_text("Duration,Skystone spent,Gold spent,Covenant bookmark,Mystic medal\n5536.52,2799,7656000,34,5\n" * 1)
        for width, height, scale in MATRIX:
            def scaling(app):
                app.tk.call('tk', 'scaling', scale * 96 / 72)
                app.ui_scale = scale

            with ExitStack() as stack:
                stack.enter_context(patch.object(gui, 'APP_DIR', root))
                stack.enter_context(patch.object(gui, 'DATA_DIR', root))
                stack.enter_context(patch.object(gui, 'CONFIG_FILE', root / 'config.ini'))
                stack.enter_context(patch.object(gui, 'GUI_CONFIG_FILE', root / 'gui.ini'))
                stack.enter_context(patch.object(gui, 'HISTORY_FILE', history))
                stack.enter_context(patch.object(gui.RefreshGui, '_maybe_show_credits', lambda _: None))
                stack.enter_context(patch.object(gui.RefreshGui, '_configure_scaling', scaling))
                stack.enter_context(patch.object(gui.RefreshGui, '_screen_work_area', lambda _: (0, 0, width, height - 48)))
                stack.enter_context(patch.object(gui.RefreshGui, 'refresh_devices', lambda _: None))
                stack.enter_context(patch.object(gui.RefreshGui, '_tidy_old_diagnostics', lambda _: None))
                stack.enter_context(patch.object(gui.RefreshGui, '_rescan_idle_devices', lambda _: None))
                stack.enter_context(patch.object(gui.system_theme, 'windows_prefers_dark', return_value=None))
                app = gui.RefreshGui()
                stack.callback(lambda a=app: a.destroy() if a.winfo_exists() else None)

                app._apply_devices(['localhost:6520'], 'Connected.', '')
                app._event('Engine ready. Refreshing started.')
                app.elapsed.set('12h 59m 59s')
                settle(app)
                problems = []

                # 1. Default collapsed Run view checks
                if app.target_expanded:
                    problems.append('connection panel did not auto-collapse on resolved target')
                if app.settings_controls.winfo_reqheight() <= app.settings_canvas.winfo_height() + app._dp(2) and app.settings_scroll.winfo_ismapped():
                    problems.append('unnecessary settings scrollbar')
                if app.change_target_button.winfo_rootx() + app.change_target_button.winfo_width() > \
                        app.connection_bar.winfo_rootx() + app.connection_bar.winfo_width():
                    problems.append('change target button overflows connection bar')
                if app.stop_button.winfo_rooty() + app.stop_button.winfo_height() > app.winfo_rooty() + app.winfo_height() - app._dp(8):
                    problems.append('stop button below window')
                gap_above_start = app.action_dock.winfo_rooty() - (
                    app.details_button.winfo_rooty() + app.details_button.winfo_height()
                )
                if not app.settings_scroll.winfo_ismapped() and gap_above_start > app._dp(24):
                    problems.append(f'dead blank space above Start/Stop ({gap_above_start}px)')
                if app.theme_button.winfo_rootx() + app.theme_button.winfo_width() > app.header_frame.winfo_rootx() + app.header_frame.winfo_width():
                    problems.append('theme button overflows header')
                if app.coffee_button.winfo_rootx() < app.version_button.winfo_rootx() + app.version_button.winfo_width():
                    problems.append('header actions overlap version button')
                if app.theme_button.winfo_width() < app.theme_button.winfo_reqwidth():
                    problems.append('theme button clipped')
                if app.activity.column('time', 'width') < app.ui_font.measure('23:59:59') + app._dp(16):
                    problems.append('timestamp clipped')
                if app.table_rowheight < app.ui_font.metrics('linespace') + app._dp(8):
                    problems.append('text clipped vertically')
                if app.activity.winfo_height() < app.table_rowheight * 2:
                    problems.append('activity viewport too short')
                if app.metric_cards[-1].winfo_ismapped():
                    problems.append('Friendship metric card visible while disabled')
                for card in app.metric_cards[:4]:
                    if card.winfo_width() < card.winfo_reqwidth():
                        problems.append('metric card clipped')

                # Check all 5 cards when Friendship is enabled.
                app.buy_friendship.set(True)
                settle(app)
                for card in app.metric_cards:
                    if card.winfo_width() < card.winfo_reqwidth():
                        problems.append('5-card metric strip clipped')
                mystic, friendship = app.metric_cards[-2:]
                if friendship.winfo_rootx() <= mystic.winfo_rootx() or friendship.winfo_rooty() != mystic.winfo_rooty():
                    problems.append('Friendship counter is not to the right of Mystic')
                app.buy_friendship.set(False)
                settle(app)
                collapsed_scroll = bool(app.settings_scroll.winfo_ismapped())
                activity_height = app.activity.winfo_height()

                # Check long active paused + Friendship progress & pointer countdown horizontal and vertical bounds.
                app.buy_friendship.set(True)
                app.status.set('Paused')
                app.pointer_alert.set('Cursor em movimento sobre o jogo · em pausa · encerra em 10 s')
                app.progress_text.set('1.500 atualizações · 4.500 Skystones gastas · dados da engine · Compras de amizade: 1.200')
                app.remaining_time.set('Time remaining: Em pausa · ~12m 30s')
                settle(app)
                right_edge = app.right_panel.winfo_rootx() + app.right_panel.winfo_width()
                bottom_edge = app.winfo_rooty() + app.winfo_height() - app._dp(8)
                for widget, label in (
                    (app.pointer_alert_label, 'pointer countdown'),
                    (app.progress_text_label, 'progress spend text'),
                    (app.remaining_label, 'remaining ETA'),
                ):
                    if not widget.winfo_ismapped() or widget.winfo_rootx() + widget.winfo_width() > right_edge:
                        problems.append(f'{label} overflows right panel')
                    if widget.winfo_rooty() + widget.winfo_height() > bottom_edge:
                        problems.append(f'{label} clipped vertically while paused')
                if app.activity.winfo_height() < app._dp(12):
                    problems.append('activity hidden vertically while paused with Friendship')
                app.pointer_alert.set('')
                app.buy_friendship.set(False)
                app.status.set('Ready')
                app.progress_text.set(e7_i18n.t('session.waiting_for_session'))
                app.remaining_time.set('Time remaining: —')
                settle(app)

                # 2. Expanded [Change] + Preferences & advanced checks
                app.change_target_button.invoke()
                app.details_button.invoke()
                settle(app)
                for widget in (app.random_check, app.debug_check, app.tap_timing_hint):
                    if widget.winfo_reqwidth() > app.settings_controls.winfo_width():
                        problems.append('randomization/debug settings clipped')
                if app.device_button.winfo_width() < app.ui_font.measure('Scan') + app._dp(24):
                    problems.append('Scan too narrow')
                device_gap = app.device_button.winfo_rootx() - (app.device_box.winfo_rootx() + app.device_box.winfo_width())
                if device_gap < app._dp(10):
                    problems.append('Scan gap too narrow')
                if app.device_box.winfo_width() < app.ui_font.measure('localhost:6520 (default)'):
                    problems.append('device too narrow')
                if app.sound_button.winfo_reqwidth() > app.settings_canvas.winfo_width() - app._dp(10):
                    problems.append('sound checkbox clipped')
                # Verify plain background + expanded Preferences + multiline setting_notice keeps Stop & notice visible.
                app.plain_background_check.invoke()
                app.setting_notice.set('Sound preference could not be saved: simulated multi-line disk permission error.')
                settle(app)
                win_bottom = app.winfo_rooty() + app.winfo_height() - app._dp(4)
                if not app.setting_notice_label.winfo_ismapped() or \
                        app.setting_notice_label.winfo_rooty() + app.setting_notice_label.winfo_height() > win_bottom:
                    problems.append('multiline setting notice hidden or below window')
                if app.stop_button.winfo_rooty() + app.stop_button.winfo_height() > win_bottom:
                    problems.append('stop button pushed below window by multiline setting notice')
                app.setting_notice.set('')
                app.plain_background_check.invoke()
                app.details_button.invoke()
                app.change_target_button.invoke()
                settle(app)

                # 3. Dedicated History & Diagnostics tab checks (including critical failure banner)
                app.notebook.select(app.history_tab)
                settle(app)
                history_height = app.history.winfo_height()
                if app.history_label.winfo_rooty() + app.history_label.winfo_height() > app.winfo_rooty() + app.winfo_height() - app._dp(8):
                    problems.append('history footer below window')
                if history_height < app.table_rowheight * 2:
                    problems.append('history viewport too short')
                first, last = app.history.xview()
                overflow = first > 0 or last < 1
                if bool(app.history_xscroll.winfo_ismapped()) != overflow:
                    problems.append('history horizontal scrollbar does not match overflow')

                for tab in app.notebook.tabs()[1:]:
                    app.notebook.select(tab)
                    app.status.set('Running')
                    settle(app)
                    app.raw_output = 'engine output\n'
                    app._handle_line('E7GUI_MOUSE_STOPPED ' + json.dumps({'reason': 'The game window closed. Background session stopped.'}))
                    settle(app)
                    name = app.notebook.tab(tab, 'text')
                    bottom = app.winfo_rooty() + app.winfo_height()
                    for widget, what in ((app.detail_label, 'failure message'), (app.copy_report_button, 'Copy Report')):
                        if not widget.winfo_ismapped() or widget.winfo_rooty() + widget.winfo_height() > bottom:
                            problems.append(f'{what} hidden on {name} after an engine failure')
                    app.status.set('Running')
                    settle(app)
                    if app.copy_report_button.winfo_ismapped():
                        problems.append(f'Copy Report still shown on {name} after the failure cleared')

                app.status.set('Ready')
                app.notebook.select(app.session_tab)
                settle(app)
                result = dict(
                    resolution=f'{width}x{height}',
                    scale=scale,
                    window=app.winfo_geometry(),
                    sidebar=app.settings_canvas.winfo_width(),
                    rowheight=app.table_rowheight,
                    font_height=app.ui_font.metrics('linespace'),
                    compact_history=app.compact_history,
                    activity_height=activity_height,
                    history_height=history_height,
                    settings_scrollbar=collapsed_scroll,
                    problems=problems,
                )
                results.append(result)
                print(json.dumps(result), flush=True)
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(results, indent=2))
    if any(r['problems'] for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
