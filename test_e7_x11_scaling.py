import unittest
from unittest.mock import patch

import e7_shop_refresh_gui as gui


class FakeFont:
    rendered = 100

    def __init__(self, *_args, **_kwargs):
        pass

    def actual(self, _key):
        return self.rendered


class FakeTk:
    def __init__(self, scaling):
        self.scaling = scaling

    def call(self, *args):
        if len(args) == 3:
            self.scaling = args[2]
        return self.scaling


class FakeApp:
    _match_x11_font_scaling = gui.RefreshGui._match_x11_font_scaling

    def __init__(self, scaling=96 / 72):
        self.tk = FakeTk(scaling)


class X11FontScalingTest(unittest.TestCase):
    def run_with(self, rendered):
        app = FakeApp()
        with patch.object(gui.tkfont, 'Font', FakeFont), patch.object(FakeFont, 'rendered', rendered):
            app._match_x11_font_scaling()
        return app.tk.scaling

    def test_xft_dpi_192_on_96_dpi_server_doubles_tk_scaling(self):
        self.assertAlmostEqual(self.run_with(200), 2 * 96 / 72)

    def test_fractional_desktop_scale(self):
        self.assertAlmostEqual(self.run_with(125), 1.25 * 96 / 72)

    def test_matching_fonts_leave_scaling_alone(self):
        self.assertAlmostEqual(self.run_with(100), 96 / 72)
        self.assertAlmostEqual(self.run_with(105), 96 / 72)

    def test_negative_pixel_size_and_absurd_factors(self):
        self.assertAlmostEqual(self.run_with(-200), 96 / 72)
        self.assertAlmostEqual(self.run_with(1000), 96 / 72)


if __name__ == '__main__':
    unittest.main()
