"""Compact tracker: the main window shrinks to a short, always-on-top bar
while a refresh session runs, then returns to its full size and position.

The bar reuses the main window rather than opening a new one, so showing it
never takes keyboard focus away from the game (Mouse mode pauses when the
game loses focus). It only shows existing Tk variables, so it adds no work
per refresh.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from e7_appearance import ThemeHint, currency_icons
import e7_window_state as window_state
from e7_i18n import current_locale, t

# Statuses that end compact view: the session is stopping, has ended or
# needs the user. Paused and Waiting for game stay compact and show on the bar.
RESTORE_STATUSES = frozenset({'Stopping', 'Stopped', 'Finished', 'Needs attention', 'Failed'})

REMAINING_PREFIX = 'Time remaining: '


def _remaining_value(value):
    key = {'Starting…': 'session.remaining_starting',
           'Unavailable during calibration': 'session.estimate_calibration',
           'Session stopped': 'session.remaining_stopped',
           'Complete': 'session.remaining_complete'}.get(value)
    return t(key) if key else value


def remaining_label(text):
    return t('session.remaining_label', remaining=_remaining_value(text.removeprefix(REMAINING_PREFIX)))


def short_remaining(text):
    value = text.removeprefix(REMAINING_PREFIX)
    return t('tracker.time_left', remaining=value[1:]) if value.startswith('~') else _remaining_value(value)


class CompactTracker:
    def __init__(self, root, assets, full_widgets, *, position=None, on_position=None):
        self.root = root
        self.full_widgets = full_widgets
        self.active = False
        self._saved = None
        # The bar's own '+X+Y' once the user has moved it; None means it opens
        # where the main window is. on_position(text) persists a new one.
        parsed = window_state.parse_position(position)
        self.position = f'+{parsed[0]}+{parsed[1]}' if parsed else None
        self.on_position = on_position
        self._placed = None
        dp = root._dp
        self.frame = frame = ttk.Frame(root, padding=(dp(12), dp(8)))
        self.icons = currency_icons(root, assets, dp(22))
        column = 0
        status = ttk.Label(frame, textvariable=root.status_label, style='Status.TLabel', font=root.heading_font,
                           width=10 if current_locale() == 'en' else 0)
        status.grid(row=0, column=column, sticky='w', padx=(0, dp(10)))
        column += 1
        self.counters = {}
        for key, var, text in (('covenant', root.covenant, t('item.covenant')), ('mystic', root.mystic, t('item.mystic')),
                               ('friendship', root.friendship, t('item.friendship')), ('spent', root.spent_display, t('tracker.skystones'))):
            cell = ttk.Frame(frame)
            cell.grid(row=0, column=column, sticky='w', padx=(0, dp(14)))
            if key in self.icons:
                ttk.Label(cell, image=self.icons[key]).pack(side='left', padx=(0, dp(5)))
            else:
                ttk.Label(cell, text=f'{text}', style='Muted.TLabel').pack(side='left', padx=(0, dp(5)))
            ttk.Label(cell, textvariable=var, font=root.heading_font).pack(side='left')
            self.counters[key] = cell
            column += 1
        # "Time remaining: ~4m 10s" becomes "~4m 10s left" to keep the bar short.
        self.remaining = tk.StringVar(value='')
        root.remaining_time.trace_add('write', lambda *_: self.remaining.set(short_remaining(root.remaining_time.get())))
        ttk.Label(frame, textvariable=self.remaining, style='Muted.TLabel').grid(row=0, column=column, sticky='w', padx=(0, dp(14)))
        frame.columnconfigure(column, weight=1)
        column += 1
        self.stop_button = ttk.Button(frame, text=t('tracker.stop'), command=root.stop_refresh, padding=(dp(10), dp(4)))
        self.stop_button.grid(row=0, column=column, sticky='e', padx=(0, dp(6)))
        column += 1
        self.expand_button = ttk.Button(frame, text='⤢', width=3, command=self.restore, padding=(dp(6), dp(4)))
        self.expand_button.grid(row=0, column=column, sticky='e')
        ThemeHint(self.expand_button, lambda: t('tracker.expand_hint'))
        # Red line under the bar while the pointer pauses a Background run.
        self.alert = ttk.Label(frame, textvariable=root.pointer_alert, style='Alert.TLabel', font=root.heading_font)
        self.alert.grid(row=1, column=0, columnspan=column+1, sticky='w', pady=(dp(4), 0))
        self.alert.grid_remove()
        root.pointer_alert.trace_add('write', lambda *_: self.alert.grid() if root.pointer_alert.get() else self.alert.grid_remove())
        # Muted line: what is happening and what the player can do about it.
        self.hint = ttk.Label(frame, textvariable=root.compact_hint, style='Muted.TLabel', wraplength=dp(660), justify='left')
        self.hint.grid(row=2, column=0, columnspan=column+1, sticky='w', pady=(dp(2), 0))
        self.hint.grid_remove()
        root.compact_hint.trace_add('write', lambda *_: self.hint.grid() if root.compact_hint.get() else self.hint.grid_remove())

    def enter(self, *, friendship):
        root = self.root
        if self.active:
            return
        # A minimized or hidden window stays as the user left it.
        if not root.winfo_viewable() or root.state() not in ('normal', 'zoomed'):
            return
        zoomed = root.state() == 'zoomed'
        if zoomed:
            root.state('normal')
        geometry = root.geometry()
        position = geometry[geometry.index('+'):] if '+' in geometry else ''
        self._saved = {'geometry': geometry, 'zoomed': zoomed, 'minsize': root.minsize(), 'position': position}
        self.active = True
        if friendship:
            self.counters['friendship'].grid()
        else:
            self.counters['friendship'].grid_remove()
        for widget in self.full_widgets:
            widget.grid_remove()
        root.rowconfigure(0, weight=1)
        self.frame.grid(row=0, column=0, sticky='nsew')
        self.remaining.set(short_remaining(root.remaining_time.get()))
        root.minsize(1, 1)
        root.resizable(False, False)
        # An empty geometry lets the bar follow its content, so growing counts
        # never push the Stop button out of view.
        root.geometry('')
        root.attributes('-topmost', True)
        # The window is still at the main window's spot; _place moves it only
        # to a checked spot, so it never shows somewhere off screen first.
        self._placed = self._place(self.position or self._saved['position'])

    def _place(self, target):
        """Keep the bar whole on a connected monitor; return where it ended up."""
        root = self.root
        try:
            root.update_idletasks()
            size = (root.winfo_reqwidth(), root.winfo_reqheight())
            fallback = self._work_area(target, size)
            placed = window_state.place_on_monitor(target, size, fallback_work_area=fallback) if target else None
            fallback = self._work_area(self._saved['position'], size)
            if placed is None and target != self._saved['position'] and self._saved['position']:
                # The saved bar spot is on a monitor that is gone: use the main window's spot.
                placed = window_state.place_on_monitor(self._saved['position'], size, fallback_work_area=fallback)
            if placed is None and fallback is not None and self._saved['position']:
                # Neither spot shows the small bar (the main window hangs off an edge):
                # pull it onto the main work area so Stop stays reachable.
                x, y = window_state.parse_position(self._saved['position']) or (fallback[0], fallback[1])
                fitted = window_state.parse_geometry(window_state.fit_geometry(
                    window_state.format_geometry(size[0], size[1], x, y), fallback_work_area=fallback, os_name='posix'))
                placed = f'+{fitted[2]}+{fitted[3]}' if fitted else None
            if placed is not None:
                self._move_to(placed)
            return self._current_position()
        except (tk.TclError, TypeError, ValueError, IndexError):
            return None

    def _work_area(self, position, size):
        """(left, top, right, bottom) of the monitor a bar of size at position would sit on, or None.

        Off Windows, the GUI picks that monitor itself (window_state only checks
        Windows monitors), so a spot on a second monitor is kept.
        """
        root = self.root
        if not hasattr(root, '_screen_work_area'):
            return None
        parsed = window_state.parse_position(position) if position else None
        if parsed is None:
            work = root._screen_work_area()
        else:
            work = root._screen_work_area((parsed[0], parsed[1], parsed[0] + size[0], parsed[1] + size[1]))
        return (work[0], work[1], work[0] + work[2], work[1] + work[3]) if work else None

    def _move_to(self, position):
        """Set the window's position and confirm it.

        Tk on Windows can drop a position given in the same update as a size
        change (after geometry('') or when the bar grows back to full size),
        leaving the window where it was. Settle, check, and set it once more.
        """
        root = self.root
        root.geometry(position)
        root.update_idletasks()
        if self._current_position() != position:
            root.geometry(position)
            root.update_idletasks()

    def _current_position(self):
        try:
            parsed = window_state.parse_geometry(self.root.geometry())
        except tk.TclError:
            return None
        return f'+{parsed[2]}+{parsed[3]}' if parsed else None

    def _remember_moved_position(self):
        """Save the bar's spot only when the user dragged it somewhere new."""
        try:
            if self.root.state() != 'normal':
                return  # a minimized bar reports a parking spot, not where the user put it
        except tk.TclError:
            return
        current = self._current_position()
        if current is None or self._placed is None or current == self._placed:
            return
        try:
            size = (self.root.winfo_width(), self.root.winfo_height())
            fallback = self._work_area(current, size)
            clamped = window_state.place_on_monitor(current, size, fallback_work_area=fallback)
            if clamped is None:
                return  # dragged off every monitor: keep the last good spot
        except (tk.TclError, TypeError, ValueError, IndexError):
            return
        current = clamped  # a bar left hanging over an edge comes back whole next time
        self.position = current
        if self.on_position is not None:
            try:
                self.on_position(current)
            except Exception:  # persisting is a comfort; it must never block restoring the window
                pass

    def _restore_geometry(self, geometry, minsize):
        """Refit saved geometry and minimum size if monitors changed while compact."""
        root = self.root
        parsed = window_state.parse_geometry(geometry)
        if parsed is None:
            return geometry, minsize
        try:
            rect = (parsed[2], parsed[3], parsed[2] + parsed[0], parsed[3] + parsed[1])
            work = root._screen_work_area(rect) if hasattr(root, '_screen_work_area') else None
            fallback = (work[0], work[1], work[0] + work[2], work[1] + work[3]) if work else None
            if window_state.is_geometry_visible(geometry, fallback_work_area=fallback):
                restored = window_state.fit_geometry(geometry, fallback_work_area=fallback)
            else:
                default = getattr(root, '_default_window_geometry', None)
                if isinstance(default, str) and window_state.parse_geometry(default) is not None:
                    restored = window_state.fit_geometry(default, fallback_work_area=fallback)
                elif fallback is not None:
                    restored = window_state.fit_geometry(geometry, fallback_work_area=fallback, os_name='posix')
                else:
                    restored = geometry
            restored_parsed = window_state.parse_geometry(restored)
            target_area = None
            if restored_parsed is not None:
                target_rect = (restored_parsed[2], restored_parsed[3],
                               restored_parsed[2] + restored_parsed[0], restored_parsed[3] + restored_parsed[1])
                target_area = window_state.monitor_work_area_for_rect(target_rect)
            if target_area is None:
                target_area = fallback
            if target_area is not None and minsize is not None:
                min_w, min_h = int(minsize[0]), int(minsize[1])
                area_w = max(1, target_area[2] - target_area[0])
                area_h = max(1, target_area[3] - target_area[1])
                sizes_fn = getattr(root, '_window_sizes', None)
                area_min = sizes_fn(target_area)[2:] if callable(sizes_fn) else None
                if (isinstance(area_min, tuple) and len(area_min) == 2
                        and all(isinstance(v, int) and v > 0 for v in area_min)):
                    min_w, min_h = min(min_w, area_min[0]), min(min_h, area_min[1])
                else:
                    min_w, min_h = min(min_w, area_w), min(min_h, area_h)
                minsize = (min_w, min_h)
            return restored, minsize
        except (tk.TclError, TypeError, ValueError, IndexError):
            return geometry, minsize

    def restore(self):
        root = self.root
        if not self.active:
            return
        self.active = False
        saved = self._saved
        self._remember_moved_position()
        root.attributes('-topmost', False)
        self.frame.grid_remove()
        root.rowconfigure(0, weight=0)
        for widget in self.full_widgets:
            widget.grid()
        root.resizable(True, True)
        geometry, minsize = self._restore_geometry(saved['geometry'], saved['minsize'])
        root.minsize(*minsize)
        if hasattr(root, '_window_min_size'):
            root._window_min_size = minsize
        root.geometry(geometry)
        parsed = window_state.parse_geometry(geometry)
        if parsed is not None:
            try:
                self._move_to(f'+{parsed[2]}+{parsed[3]}')
            except tk.TclError:
                pass
        if saved['zoomed']:
            root.state('zoomed')
        if hasattr(root, 'scenery'):
            root.scenery.schedule()
        root._schedule_layout()

    def status_changed(self):
        if self.active and self.root.status.get() in RESTORE_STATUSES:
            self.restore()
