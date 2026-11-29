"""Offline engine checks. Never contact ADB or install keyboard hooks."""
import contextlib
import ast
import io
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import E7ADBShopRefresh as engine
from e7_timing import MIN_TAP_DELAY


class StartupSelectionTests(unittest.TestCase):
    def test_friendship_is_opt_in_and_rejected_in_calibration_before_transport(self):
        with patch.object(engine.E7ADBShopRefresh,'checkScreenDimension'),patch.object(engine,'create_navigator'):
            app=engine.E7ADBShopRefresh(buy_friendship=True)
        self.assertEqual(app.storage.inventory['Friendship points'].price,18000)
        self.assertIsNone(app.storage.inventory['Friendship points'].image)
        with patch.object(engine.E7ADBShopRefresh,'checkScreenDimension') as capture:
            for kwargs in (dict(buy_friendship='yes'),dict(buy_friendship=True,debug=True)):
                with self.assertRaises(ValueError):engine.E7ADBShopRefresh(**kwargs)
            capture.assert_not_called()

    def test_item_choice_limits_inventory_and_needs_one_item(self):
        import numpy as np
        with patch.object(engine.E7ADBShopRefresh, 'checkScreenDimension'), patch.object(engine, 'create_navigator'), \
             patch.object(engine.cv2, 'imread', return_value=np.zeros((20, 20, 3), dtype=np.uint8)):
            for kwargs, names in ((dict(), ['Covenant bookmark', 'Mystic medal']),
                                  (dict(buy_covenant=False), ['Mystic medal']),
                                  (dict(buy_mystic=False), ['Covenant bookmark']),
                                  (dict(buy_covenant=False, buy_mystic=False, buy_friendship=True), ['Friendship points'])):
                with self.subTest(**kwargs):
                    self.assertEqual(list(engine.E7ADBShopRefresh(**kwargs).storage.inventory), names)
            for kwargs in (dict(buy_covenant=False, buy_mystic=False), dict(buy_covenant='no')):
                with self.subTest(**kwargs), self.assertRaises(ValueError):
                    engine.E7ADBShopRefresh(**kwargs)

    def test_calibration_and_normal_inventory_exclude_friendship(self):
        import numpy as np
        for debug in (False, True):
            with self.subTest(debug=debug), \
                 patch.object(engine.E7ADBShopRefresh, 'checkScreenDimension'), \
                 patch.object(engine, 'create_navigator'), \
                 patch.object(engine.cv2, 'imread', return_value=np.zeros((20, 20, 3), dtype=np.uint8)) as images, \
                 patch.object(engine.subprocess, 'run') as adb:
                app = engine.E7ADBShopRefresh(debug=debug)
                self.assertEqual(set(app.storage.inventory), {'Covenant bookmark', 'Mystic medal'})
                self.assertEqual(images.call_count, 2)
                self.assertFalse(any('fb.png' in str(call) for call in images.call_args_list))
                adb.assert_not_called()

    def test_adb_cli_passes_selected_timing_and_whole_budget(self):
        source=Path(engine.__file__).read_text(encoding='utf-8')
        main=ast.parse(source).body[-1]
        namespace=dict(vars(engine))
        namespace.update(getDevices=lambda *_:['emulator-5554'],run_refresh_engine=Mock(return_value=True),saveConfigFile=Mock())
        answers={'when you finish reading, press enter to continue!':'','Launch in debug mode? leave bank for no (yes/no): ':'no','Key: ':'esc','Enable randomize click (yes/no): ':'yes','Tap sleep(in seconds) Recommend - leave blank for 0.3 sec : ':'.3','Amount of skystone that you want to spend: ':'100','Press enter to start!':'','press enter to exit...':''}
        with patch.object(sys,'argv',['E7ADBShopRefresh.py','--tap-jitter','.1']),patch.object(engine.os.path,'isdir',return_value=True),patch.object(engine.os.path,'exists',return_value=False),patch('builtins.input',side_effect=lambda text:answers[text]),contextlib.redirect_stdout(io.StringIO()):
            exec(compile(ast.Module(body=main.body,type_ignores=[]),str(engine.__file__),'exec'),namespace)
        settings=namespace['run_refresh_engine'].call_args.kwargs
        self.assertEqual((settings['budget'],settings['tap_jitter'],settings['tap_sleep']),(100,.1,.3))
        self.assertIs(type(settings['budget']),int)
        self.assertEqual(namespace['saveConfigFile'].call_args.kwargs['tap_jitter'],.1)

    def test_existing_device_selection_advances_to_settings(self):
        # Execute the real entry point, with every ADB operation replaced.
        # Stop at the first settings question, before construction/game actions.
        class SettingsReached(Exception):
            pass

        prompts = []
        source = Path(engine.__file__).read_text(encoding='utf-8')
        for device in ('localhost:6520', 'emulator-5554'):
            with self.subTest(device=device):
                prompts.clear()
                def answer(prompt):
                    prompts.append(prompt)
                    if len(prompts) > 3:
                        self.fail('Existing-device selection repeated instead of advancing.')
                    if 'finish reading' in prompt:
                        return ''
                    if prompt == 'Device: ':
                        return device
                    if 'Launch in debug mode?' in prompt:
                        raise SettingsReached
                    self.fail(f'Unexpected startup prompt: {prompt}')

                def fake_adb(arguments, **kwargs):
                    self.assertEqual(arguments[-1], 'devices')
                    return SimpleNamespace(stdout='List of devices attached\nlocalhost:6520\tdevice\nemulator-5554\tdevice\n\n', returncode=0)

                with patch.object(engine.subprocess, 'run', side_effect=fake_adb) as adb, \
                        patch('builtins.input', side_effect=answer), \
                        patch.object(engine.os.path, 'isdir', return_value=True), \
                        patch.object(engine.os.path, 'exists', return_value=False), \
                        patch.object(sys, 'argv', ['E7ADBShopRefresh.py']), \
                        contextlib.redirect_stdout(io.StringIO()), \
                        self.assertRaises(SettingsReached):
                    exec(compile(source, str(engine.__file__), 'exec'),
                         {'__name__':'__main__', '__file__':str(engine.__file__)})
                self.assertEqual(prompts.count('Device: '), 1)
                self.assertEqual(adb.call_count, 2)


class EngineTests(unittest.TestCase):
    def make_engine(self):
        app = engine.E7ADBShopRefresh.__new__(engine.E7ADBShopRefresh)
        app.loop_active, app.end_of_refresh = True, False
        app.stop_refresh_key, app.refresh_count = '`', 0
        app.tap_sleep, app.debug, app.budget = .3, False, 12
        app.random_offset = False
        app.screenwidth, app.screenheight = 1920, 1080
        app.adb_path, app.device_args = 'NEVER-RUN-ADB', []
        from e7_frame import FrameGeometry
        import numpy as np
        app._adb_geometry=FrameGeometry((1920,1080),(0,0,1920,1080))
        app._rgb=np.full((1080,1920,3),30,dtype=np.uint8)
        app._item=app._item_name=None
        app._capture_resumed=False
        app._save_home_failure=Mock(return_value=False)
        app.storage = engine.E7Inventory()
        app.storage.writeToCSV = Mock()
        app.storage.inventory = {'Covenant bookmark': engine.E7Item(count=0), 'Mystic medal': engine.E7Item(count=0)}
        app.generateOffset = lambda: (0, 0)
        app.navigation = Mock()
        app.navigation.verification_details.return_value = 'title=0.500 (unverified); refresh=0.400 (unverified)'
        app.takeScreenshot = lambda: 'fake'
        return app

    def test_tap_delay_variation_is_bounded_and_keeps_baseline(self):
        app = self.make_engine()
        app.random_offset = True
        for baseline, variation in ((.3, .03), (2., .05), (.01, .001), (0., 0.)):
            app.tap_sleep = baseline
            with patch.object(engine.random, 'uniform', side_effect=[-variation, variation]) as rng:
                # Draws never go below the 0.3 s floor.
                self.assertAlmostEqual(app.generateTapDelay(), max(MIN_TAP_DELAY, baseline - variation))
                self.assertAlmostEqual(app.generateTapDelay(), min(2., max(MIN_TAP_DELAY, baseline + variation)))
                self.assertEqual(rng.call_args_list, [unittest.mock.call(-variation, variation)] * 2)
            self.assertEqual(app.tap_sleep, baseline)

    def test_tap_delay_is_fixed_without_randomization_or_during_calibration(self):
        app = self.make_engine()
        for randomized, debug in ((False, False), (False, True), (True, True)):
            app.random_offset, app.debug = randomized, debug
            with patch.object(engine.random, 'uniform') as rng:
                self.assertEqual(app.generateTapDelay(), .3)
                rng.assert_not_called()

    def test_adjustable_timing_supports_point_one_and_limits_short_delays(self):
        app=self.make_engine();app.random_offset=True;app.tap_jitter=.1
        for baseline,variation in ((.3,.1),(.04,.02),(.01,.005)):
            app.tap_sleep=baseline
            with patch.object(engine.random,'uniform',side_effect=[-variation,variation]) as rng:
                self.assertAlmostEqual(app.generateTapDelay(),max(MIN_TAP_DELAY,baseline-variation))
                self.assertAlmostEqual(app.generateTapDelay(),max(MIN_TAP_DELAY,baseline+variation))
                self.assertEqual(rng.call_args_list,[unittest.mock.call(-variation,variation)]*2)
        app.tap_jitter=0
        self.assertEqual(app.generateTapDelay(),max(MIN_TAP_DELAY,app.tap_sleep))

    def test_invalid_budget_or_jitter_fails_before_any_adb_operation(self):
        for budget,jitter in ((3.5,.1),(0,.1),(12,float('nan')),(12,.11)):
            with patch.object(engine.subprocess,'run') as adb,self.assertRaises(ValueError):
                engine.E7ADBShopRefresh(budget=budget,tap_jitter=jitter)
            adb.assert_not_called()

    def test_key_poll_yields_and_detects_stop(self):
        app = self.make_engine()
        monitor=Mock();monitor.pressed.side_effect=[False,False,True]
        with patch.object(engine,'stop_key_monitor') as factory, patch.object(engine.time, 'sleep') as sleep, contextlib.redirect_stdout(io.StringIO()) as output:
            factory.return_value.__enter__.return_value=monitor
            monitor.backend='Windows global hotkey'
            monitor.detected_by='injected keyboard event';monitor.injected=True
            app.checkKeyPress()
        self.assertEqual(monitor.pressed.call_count, 3)
        self.assertEqual(sleep.call_args_list, [unittest.mock.call(.02)] * 2)
        self.assertFalse(app.loop_active)
        self.assertIn('Shop refresh terminated!', output.getvalue())
        self.assertIn('"source": "injected keyboard event"',output.getvalue())

    def test_normal_end_does_not_claim_stop_key(self):
        app = self.make_engine()
        app.end_of_refresh = True
        with patch.object(engine,'stop_key_monitor') as key, contextlib.redirect_stdout(io.StringIO()) as output:
            app.checkKeyPress()
        key.assert_not_called()
        self.assertEqual(output.getvalue(), '')

    def test_live_stats_after_each_purchase_and_refresh(self):
        app = self.make_engine()
        app.budget = 3  # Single-refresh boundary case; no live game actions.
        positions = iter([(10, 10), (20, 20), None, None, None, None, None, None])
        with patch.object(app, 'clickShop'), patch.object(app, 'takeScreenshot', return_value='fake'), patch.object(app, 'findItemPosition', side_effect=lambda *_: next(positions)), patch.object(app, 'clickBuy', return_value=True), patch.object(app, 'clickRefresh', return_value=True), patch.object(app, '_scroll_missed', return_value=False), patch.object(app, 'printResult'), patch.object(app.storage, 'writeToCSV'), patch.object(engine.subprocess, 'run'), patch.object(engine.time, 'sleep'), contextlib.redirect_stdout(io.StringIO()) as output:
            app.refreshShop()
        stats = [json.loads(line.split(' ', 1)[1]) for line in output.getvalue().splitlines() if line.startswith('E7GUI_STATS ')]
        self.assertEqual([(s['covenant'], s['mystic'], s['skystone_spent']) for s in stats], [(0, 0, 0), (1, 0, 0), (1, 1, 0), (1, 1, 3), (1, 1, 3)])

    def test_stop_between_refresh_taps_does_not_count(self):
        app = self.make_engine()
        def stop_after_tap(*args, **kwargs):
            app.loop_active = False
        with patch.object(engine.subprocess, 'run', side_effect=stop_after_tap) as adb, patch.object(engine.time, 'sleep'):
            self.assertFalse(app._calibration_clickRefresh())
        self.assertEqual(adb.call_count, 1)
        self.assertEqual(app.refresh_count, 0)

    def test_buy_checks_both_adb_taps_and_stop(self):
        app = self.make_engine()
        with patch.object(engine.subprocess, 'run') as adb, patch.object(engine.time, 'sleep'):
            self.assertTrue(app._calibration_clickBuy((10, 10)))
        self.assertEqual(adb.call_count, 2)
        self.assertTrue(all(call.kwargs['check'] for call in adb.call_args_list))
        app.loop_active = False
        with patch.object(engine.subprocess, 'run') as adb:
            self.assertFalse(app._calibration_clickBuy((10, 10)))
        adb.assert_not_called()

    def test_adb_buy_and_refresh_resample_delay_for_each_tap(self):
        for action in ('buy','refresh'):
            app=self.make_engine();app.random_offset=True
            with patch.object(engine.subprocess, 'run'), patch.object(engine.random, 'uniform', side_effect=[-.03,.03]), patch.object(engine.time, 'sleep') as sleep:
                self.assertTrue(app._calibration_clickBuy((10,10)) if action=='buy' else app._calibration_clickRefresh())
            self.assertEqual([round(call.args[0],2) for call in sleep.call_args_list[:2]],[.3,.33])
            self.assertEqual(app.tap_sleep,.3)

    def test_adb_failure_does_not_count_purchase(self):
        app = self.make_engine()
        error = engine.subprocess.CalledProcessError(1, 'fake adb')
        with patch.object(engine.subprocess, 'run', side_effect=error), patch.object(engine.time, 'sleep'):
            with self.assertRaises(engine.subprocess.CalledProcessError):
                app._calibration_clickBuy((10, 10))
        self.assertEqual(app.storage.inventory['Covenant bookmark'].count, 0)

    def test_start_cleans_up_poll_thread_after_failure(self):
        app = self.make_engine()
        app.keyboard_thread = threading.Thread(target=app.checkKeyPress)
        with patch.object(engine,'stop_key_monitor') as factory, patch.object(app, 'refreshShop', side_effect=RuntimeError('fake failure')):
            factory.return_value.__enter__.return_value.pressed.return_value=False
            factory.return_value.__enter__.return_value.backend='Windows global hotkey'
            with self.assertRaises(RuntimeError):
                app.start()
        self.assertTrue(app.end_of_refresh)
        self.assertFalse(app.keyboard_thread.is_alive())

    def test_unavailable_global_stop_key_blocks_refresh_before_input(self):
        app=self.make_engine();app._stop_key_ready=threading.Event()
        app.keyboard_thread=threading.Thread(target=app.checkKeyPress)
        with patch.object(engine,'stop_key_monitor',side_effect=ValueError('Stop key already registered')),patch.object(app,'refreshShop') as refresh,contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(engine.MouseStopped,'already registered'):app.start()
        refresh.assert_not_called();self.assertFalse(app.keyboard_thread.is_alive())

    def test_shop_already_open_sends_no_navigation_tap(self):
        app = self.make_engine()
        app.navigation.shop_visible.return_value = True
        with patch.object(engine.subprocess, 'run') as adb:
            self.assertTrue(app.clickShop())
        adb.assert_not_called()

    def test_normal_adb_and_mouse_use_the_same_observed_home_flow(self):
        from e7_mouse_refresh import E7MouseShopRefresh
        from e7_shop_flow import ObservedShopFlow
        self.assertIs(engine.E7ADBShopRefresh.clickShop,ObservedShopFlow.clickShop)
        self.assertIs(E7MouseShopRefresh.clickShop,ObservedShopFlow.clickShop)

    def test_buy_and_refresh_reject_wrong_screen_before_tap(self):
        app = self.make_engine()
        app._item=object()
        app.navigation.require_shop.side_effect = RuntimeError('Wrong screen')
        with patch.object(engine.subprocess, 'run') as adb:
            with self.assertRaisesRegex(RuntimeError, 'Wrong screen'):
                app.clickBuy((10,10))
            with self.assertRaisesRegex(RuntimeError, 'Wrong screen'):
                app.clickRefresh()
        adb.assert_not_called()


if __name__ == '__main__':
    unittest.main()
