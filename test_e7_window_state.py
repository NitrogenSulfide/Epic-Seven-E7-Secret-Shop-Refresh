"""Linux multi-monitor work areas: RandR monitors, dead zones beside a shorter monitor, fallbacks."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import e7_window_state as ws

try:
    import Xlib.display  # noqa: F401  (python-xlib: Linux requirements only)
except ImportError:
    Xlib = None

# A 1920 x 1080 monitor left of a taller 2560 x 1440 one: below the left one is a dead zone.
LEFT, RIGHT = (0, 0, 1920, 1080), (1920, 0, 4480, 1440)


def randr_display(*, monitors=None, crtcs=None, workarea=None, randr=True):
    """A fake python-xlib Display: RandR 1.5 monitors, or only CRTCs (RandR before 1.5)."""
    display = Mock()
    display.has_extension.return_value = randr
    root = Mock(spec=['xrandr_get_monitors', 'xrandr_get_screen_resources', 'get_full_property']
                if monitors is not None else ['xrandr_get_screen_resources', 'get_full_property'])
    display.screen.return_value.root = root
    if monitors is not None:
        root.xrandr_get_monitors.return_value = SimpleNamespace(monitors=[
            SimpleNamespace(x=l, y=t, width_in_pixels=r - l, height_in_pixels=b - t) for l, t, r, b in monitors])
    crtc_infos = [SimpleNamespace(x=l, y=t, width=r - l, height=b - t, mode=1) for l, t, r, b in crtcs or ()]
    crtc_infos.append(SimpleNamespace(x=0, y=0, width=0, height=0, mode=0))  # a disabled output
    root.xrandr_get_screen_resources.return_value = SimpleNamespace(crtcs=list(range(len(crtc_infos))),
                                                                   config_timestamp=7)
    display.xrandr_get_crtc_info.side_effect = lambda crtc, stamp: crtc_infos[crtc]
    display.intern_atom.side_effect = lambda name: name

    def prop(atom, _type):
        if atom == '_NET_WORKAREA' and workarea is not None:
            return SimpleNamespace(value=list(workarea))
        if atom == '_NET_CURRENT_DESKTOP' and workarea is not None:
            return SimpleNamespace(value=[0])
        return None
    root.get_full_property.side_effect = prop
    return display


class PickWorkAreaTests(unittest.TestCase):
    def test_the_monitor_showing_most_of_the_window_wins(self):
        self.assertEqual(ws.pick_work_area([LEFT, RIGHT], rect=(100, 100, 900, 700)), LEFT)
        self.assertEqual(ws.pick_work_area([LEFT, RIGHT], rect=(1500, 100, 2500, 900)), RIGHT)  # across the seam

    def test_a_window_in_the_dead_zone_falls_to_the_pointer_then_the_first_monitor(self):
        dead = (100, 1100, 900, 1400)  # below the shorter left monitor: on no monitor
        self.assertEqual(ws.pick_work_area([LEFT, RIGHT], rect=dead, point=(3000, 200)), RIGHT)
        self.assertEqual(ws.pick_work_area([LEFT, RIGHT], rect=dead), LEFT)
        self.assertEqual(ws.pick_work_area([LEFT, RIGHT], point=(1919, 5)), LEFT)
        self.assertIsNone(ws.pick_work_area([], rect=dead, point=(0, 0)))

    def test_dead_zone_geometry_is_not_visible_and_seam_windows_fit_their_monitor(self):
        dead = '800x300+100+1100'
        area = ws.pick_work_area([LEFT, RIGHT], rect=(100, 1100, 900, 1400), point=(10, 10))
        self.assertFalse(ws.is_geometry_visible(dead, fallback_work_area=area, os_name='posix'))
        # The whole-screen box (what Tk reports) wrongly said it was visible.
        self.assertTrue(ws.is_geometry_visible(dead, fallback_work_area=(0, 0, 4480, 1440), os_name='posix'))
        seam = '1000x800+1500+100'
        area = ws.pick_work_area([LEFT, RIGHT], rect=(1500, 100, 2500, 900))
        self.assertEqual(ws.fit_geometry(seam, fallback_work_area=area, os_name='posix'), '1000x800+1920+100')
        tall = '1200x1300+2000+50'  # fits the taller monitor only
        area = ws.pick_work_area([LEFT, RIGHT], rect=(2000, 50, 3200, 1350))
        self.assertEqual(ws.fit_geometry(tall, fallback_work_area=area, os_name='posix'), tall)


@unittest.skipIf(Xlib is None, 'python-xlib is not installed')
class X11MonitorTests(unittest.TestCase):
    def test_randr_15_monitors_are_read_and_the_display_closed(self):
        display = randr_display(monitors=[LEFT, RIGHT])
        self.assertEqual(ws.x11_monitor_work_areas(display), [LEFT, RIGHT])
        display.close.assert_not_called()  # a borrowed display stays open
        with patch('Xlib.display.Display', return_value=display):
            self.assertEqual(ws.x11_monitor_work_areas(), [LEFT, RIGHT])
        display.close.assert_called_once_with()

    def test_older_randr_uses_active_crtcs_and_mirrors_count_once(self):
        display = randr_display(crtcs=[LEFT, RIGHT, LEFT])
        self.assertEqual(ws.x11_monitor_work_areas(display), [LEFT, RIGHT])

    def test_one_monitor_is_trimmed_to_the_panel_free_work_area(self):
        display = randr_display(monitors=[LEFT], workarea=(0, 0, 1920, 1040, 0, 0, 1920, 1040))
        self.assertEqual(ws.x11_monitor_work_areas(display), [(0, 0, 1920, 1040)])
        # Several monitors: _NET_WORKAREA spans them all, so it is not applied.
        display = randr_display(monitors=[LEFT, RIGHT], workarea=(0, 0, 4480, 1040))
        self.assertEqual(ws.x11_monitor_work_areas(display), [LEFT, RIGHT])

    def test_no_randr_no_server_or_an_x_error_means_unknown(self):
        self.assertEqual(ws.x11_monitor_work_areas(randr_display(randr=False)), [])
        with patch('Xlib.display.Display', side_effect=Exception('Can\'t connect to display ":99"')):
            self.assertEqual(ws.x11_monitor_work_areas(), [])
        broken = randr_display(crtcs=[LEFT])
        broken.screen.return_value.root.xrandr_get_screen_resources.side_effect = Exception('BadRequest')
        self.assertEqual(ws.x11_monitor_work_areas(broken), [])


@unittest.skipIf(os.name == 'nt', 'Linux work areas; Windows asks SystemParametersInfo')
class RestoreWorkAreaTests(unittest.TestCase):
    # A staggered seam: the right monitor starts 500 px lower. The saved window shows more
    # of itself on the right monitor, but only the left one shows its title bar.
    STAGGERED = [(0, 0, 1200, 1080), (1200, 500, 3120, 1580)]
    SAVED = '1200x900+900+100'

    def test_the_monitor_that_shows_the_title_bar_wins_over_the_bigger_overlap(self):
        self.assertEqual(ws.pick_work_area(self.STAGGERED, rect=(900, 100, 2100, 1000)), self.STAGGERED[1])
        self.assertEqual(ws.pick_restore_work_area(self.STAGGERED, self.SAVED), self.STAGGERED[0])
        self.assertEqual(ws.fit_geometry(self.SAVED, fallback_work_area=self.STAGGERED[0], os_name='posix'),
                         '1200x900+0+100')

    def test_the_biggest_overlap_still_wins_when_both_show_the_title_bar(self):
        self.assertEqual(ws.pick_restore_work_area([LEFT, RIGHT], '1000x700+1500+100'), RIGHT)

    def test_nothing_when_no_monitor_shows_it_or_it_is_too_small(self):
        self.assertIsNone(ws.pick_restore_work_area(self.STAGGERED, '800x600+5000+5000'))
        self.assertIsNone(ws.pick_restore_work_area(self.STAGGERED, self.SAVED, min_size=(1300, 700)))
        self.assertIsNone(ws.pick_restore_work_area([], self.SAVED))
        self.assertIsNone(ws.pick_restore_work_area(self.STAGGERED, 'not a geometry'))

    @unittest.skipIf(os.name == 'nt', 'Windows checks its own monitors')
    def test_the_gui_restores_the_saved_window_on_a_staggered_seam(self):
        import e7_shop_refresh_gui as gui
        app = Mock()
        app._dp.side_effect = lambda value: value
        # Tk's own pick (largest overlap): the lower right monitor, too low for the title bar.
        app._screen_work_area.return_value = (1200, 500, 1920, 1080)
        app._window_geometry, app._window_maximized = self.SAVED, False
        app._restore_work_area.side_effect = lambda *args: gui.RefreshGui._restore_work_area(app, *args)
        app._window_sizes.side_effect = lambda area: gui.RefreshGui._window_sizes(app, area)
        with patch.object(gui.window_state, 'x11_monitor_work_areas', return_value=self.STAGGERED):
            gui.RefreshGui._fit_initial_window(app)
        app.geometry.assert_called_once_with('1200x900+0+100')
        self.assertEqual(app._window_geometry, self.SAVED)  # kept, not reset to the default

    # An 800x600 monitor beside a bigger one that starts lower: Tk's pick is the big one,
    # but only the small one shows the saved window's title bar.
    SMALL, BIG = (0, 0, 800, 600), (800, 400, 2720, 1480)

    def test_each_monitor_can_have_its_own_minimum_size(self):
        self.assertIsNone(ws.pick_restore_work_area([self.SMALL, self.BIG], '780x540+10+10', min_size=(1100, 700)))
        own = {self.SMALL: (752, 520), self.BIG: (1100, 700)}
        self.assertEqual(ws.pick_restore_work_area([self.SMALL, self.BIG], '780x540+10+10',
                                                   min_size=own.__getitem__), self.SMALL)

    @unittest.skipIf(os.name == 'nt', 'Windows checks its own monitors')
    def test_restoring_onto_a_smaller_monitor_uses_that_monitors_minimum_size(self):
        import e7_shop_refresh_gui as gui
        app = Mock()
        app._dp.side_effect = lambda value: value
        app._screen_work_area.return_value = (800, 400, 1920, 1080)  # Tk's pick: the big monitor
        app._window_geometry, app._window_maximized = '1150x750+500+50', False
        app._restore_work_area.side_effect = lambda *args: gui.RefreshGui._restore_work_area(app, *args)
        app._window_sizes.side_effect = lambda area: gui.RefreshGui._window_sizes(app, area)
        with patch.object(gui.window_state, 'x11_monitor_work_areas', return_value=[self.SMALL, self.BIG]):
            gui.RefreshGui._fit_initial_window(app)
        app.geometry.assert_called_once_with('800x600+0+0')
        app.minsize.assert_called_once_with(752, 520)  # not the big monitor's 1100x700
        self.assertEqual(app._window_min_size, (752, 520))
        self.assertEqual(app._window_geometry, '1150x750+500+50')


class GuiScreenWorkAreaTests(unittest.TestCase):
    def work_area(self, monitors, *, window=None, pointer=None, rect=None):
        import e7_shop_refresh_gui as gui
        app = Mock()
        app._work_area_source = 'x11'  # the RandR path, on Windows hosts too
        app._window_rect.return_value = window
        app._pointer_position.return_value = pointer
        app.winfo_screenwidth.return_value, app.winfo_screenheight.return_value = 4480, 1440
        with patch.object(gui.window_state, 'x11_monitor_work_areas', return_value=monitors):
            return gui.RefreshGui._screen_work_area(app, rect)

    def test_the_window_or_its_saved_spot_picks_the_monitor(self):
        self.assertEqual(self.work_area([LEFT, RIGHT], window=(2000, 100, 3000, 900), pointer=(10, 10)),
                         (1920, 0, 2560, 1440))
        self.assertEqual(self.work_area([LEFT, RIGHT], window=None, pointer=(10, 10)), (0, 0, 1920, 1080))
        # An explicit spot (the compact bar's) wins over the main window.
        self.assertEqual(self.work_area([LEFT, RIGHT], window=(0, 0, 800, 600), rect=(3000, 10, 3600, 70)),
                         (1920, 0, 2560, 1440))

    def test_unknown_monitors_fall_back_to_the_whole_screen(self):
        self.assertEqual(self.work_area([], window=(0, 0, 800, 600)), (0, 0, 4480, 1440))

    def test_windows_never_asks_randr(self):
        import e7_shop_refresh_gui as gui
        app = Mock()
        app._work_area_source = 'windows'
        with patch.object(gui.window_state, 'x11_monitor_work_areas') as randr:
            area = gui.RefreshGui._screen_work_area(app)
        randr.assert_not_called()
        app._window_rect.assert_not_called()
        self.assertEqual(len(area), 4)


if __name__ == '__main__':
    unittest.main()
