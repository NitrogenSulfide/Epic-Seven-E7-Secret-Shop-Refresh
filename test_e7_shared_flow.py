"""Same action loop through fake ADB/Windows transports. Never access a game."""
import contextlib,gc,io,itertools,json,random,unittest
import threading
import tempfile
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import Mock,patch
import cv2
import numpy as np
from PIL import Image
from E7ADBShopRefresh import E7ADBShopRefresh,E7Inventory,E7Item
from e7_mouse_refresh import E7MouseShopRefresh
from e7_shop_flow import ObservedShopFlow
from e7_shop_navigation import create_navigator,REFERENCE_BOXES
from e7_mouse_confirmation import confirmation_matches,read_confirmation_text
from e7_frame import FrameGeometry,normalize_game_frame
from e7_history import append_session, read_sessions
from e7_native_mouse import MouseStopped,MouseRecheckRequired

def base_image():
    rgb=np.full((1080,1920,3),30,dtype=np.uint8)
    # Stable rendering detail makes this a valid, nonblank device capture.
    rgb[10:70,1700:1800]=(60,90,140)
    return rgb

ITEM_ROWS = (('Covenant bookmark','cov.png',184000,220),
             ('Mystic medal','mys.png',280000,470),
             ('Friendship points',None,18000,720))

def shop_image(with_items=False,names=None):
    rgb=base_image();nav=create_navigator('adb-assets').navigators[-1][1]
    for name in ('shop-title.png','refresh-label.png'):
        x,y,_,_=REFERENCE_BOXES[name];reference=nav.references[name]
        h,w=reference.shape;rgb[y:y+h,x:x+w]=reference[:,:,None]
    if with_items:
        for name,filename,_,y in ITEM_ROWS:
            if name not in (names if names is not None else ('Covenant bookmark','Mystic medal')):continue
            if filename is not None:
                icon=cv2.imread('adb-assets/'+filename);h,w=icon.shape[:2]
                rgb[y:y+h,800:800+w]=cv2.cvtColor(icon,cv2.COLOR_BGR2RGB)
            rgb[y+25:y+105,1570:1850]=(20,110,40)
    return rgb

def home_image(wallpaper,third='epic-pass'):
    rgb=wallpaper.copy()
    for name,y in (('sanctuary',296),('secret-shop',498),(third,598)):
        icon=cv2.imread('adb-assets/builtin-navigation/native-'+name+'-icon.png',cv2.IMREAD_GRAYSCALE)
        h,w=icon.shape;x=84-w//2;top=y-h//2
        rgb[top:top+h,x:x+w]=np.maximum(rgb[top:top+h,x:x+w],icon[:,:,None])
    return rgb

def dialog_image(operation):
    rgb=shop_image();rgb[300:920,550:1400]=90
    y=650 if operation=='refresh' else 720
    rgb[y:y+90,1040:1290]=(20,110,40)
    return rgb

class SharedFlowTests(unittest.TestCase):
    def make_app(self,mode,width=1920,wallpaper=None,items=False,height=None,buy_friendship=False,offered=None,home_control='epic-pass'):
        app=(E7ADBShopRefresh if mode=='adb' else E7MouseShopRefresh).__new__(E7ADBShopRefresh if mode=='adb' else E7MouseShopRefresh)
        app.loop_active=True;app.end_of_refresh=False;app.debug=False;app.budget=6
        app.tap_sleep=.3;app.random_offset=True;app.tap_jitter=.1
        app.x_offset,app.y_offset=75,25;app.screenwidth,app.screenheight=1920,1080
        app.refresh_count=0;app._rgb=None;app._item=app._item_name=None;app._scan_page=1
        app._adb_geometry=None;app._capture_resumed=False
        app.adb_path='NEVER-RUN-ADB';app.device_args=['-s','fake-device']
        app.navigation=create_navigator('adb-assets')
        app.storage=E7Inventory()
        for name,filename,price,_ in ITEM_ROWS:
            if name=='Friendship points' and not buy_friendship:continue
            app.storage.inventory[name]=E7Item(cv2.imread('adb-assets/'+filename,cv2.IMREAD_GRAYSCALE) if filename else None,price)
        return self.attach_fake_shop(app, mode, width, wallpaper, items, height, offered, home_control)

    def attach_fake_shop(self, app, mode, width=1920, wallpaper=None, items=False, height=None, offered=None, home_control='epic-pass'):
        # Each fake app and its transport closures refer to each other, so a
        # finished one (about 100 MB of frames and templates) waits for a full
        # garbage collection. Collect now, or a long matrix grows past 2 GB.
        gc.collect()
        app.read_navigation_text=Mock(return_value=dict(text='',words=[]))
        app.storage.writeToCSV=Mock();app._save_home_failure=Mock(return_value=False);app._save_confirmation_failure=Mock(return_value=False)
        wallpaper=base_image() if wallpaper is None else wallpaper
        state=dict(screen='hidden',bought=set(),refreshes=0,events=[],pending=None,page=1)
        # Mouse mode polls the shop list until it rests, which on this fake
        # (it draws only the offered rows, so often fewer than three Buy
        # buttons) is the full poll cap: about 25 captures of the same screen
        # per settle. Redraw only when the screen changes; redrawing it per
        # capture read the icons from disk thousands of times and took a slow
        # CI machine past its per-job limit. One frame is kept, so memory
        # stays flat across long matrices.
        last=[None,None]
        def image():
            key=(state['screen'],state['page'],frozenset(state['bought']),
                 bool(state.get('name_text')),bool(state.get('keep_purchased_controls')))
            if last[0]!=key:
                last[:]=key,draw()
            return last[1]
        def draw():
            screen=state['screen']
            names=offered[state['page']-1] if offered is not None else None
            rgb=wallpaper if screen=='hidden' else home_image(wallpaper,home_control) if screen=='home' else shop_image(items,names) if screen=='shop' else dialog_image(screen)
            if screen=='shop' and state['page']==2:
                # The scrolled list shows other rows; keep item and Buy areas.
                rgb=rgb.copy();rgb[110:1080,1330:1480]=np.clip(rgb[110:1080,1330:1480].astype(np.int16)+60,0,255).astype(np.uint8)
            if screen=='shop' and items and state.get('name_text'):
                # Item names as the game draws them: white, greyed once bought.
                rgb=rgb.copy()
                for name,_,_,y in ITEM_ROWS:
                    rgb[y:y+30,1040:1300]=135 if name in state['bought'] else 255
            if screen=='shop' and items:
                for name,_,_,y in ITEM_ROWS:
                    if name in state['bought'] and not state.get('keep_purchased_controls'):
                        rgb[y:y+115,780:1030]=30;rgb[y+25:y+105,1570:1850]=30
            return Image.fromarray(rgb).resize((width,height or round(width*9/16)),Image.Resampling.LANCZOS)
        def click(x,y):
            screen=state['screen'];state['events'].append((screen,x,y))
            if screen=='hidden':state['screen']='home'
            elif screen=='home':state['screen']='shop'
            elif screen=='shop':
                state['pending']=app._item_name if x>1400 else None
                state['screen']='buy' if state['pending'] else 'refresh'
            elif screen=='buy':state['bought'].add(state['pending']);state['screen']='shop'
            elif screen=='refresh':state['refreshes']+=1;state['bought'].clear();state['screen']='shop';state['page']=1
        def text(_):
            if state['screen']=='refresh':return 'Use Skystone to refresh? Cancel Confirm'
            name=state['pending'];price=next(price for item,_,price,_ in ITEM_ROWS if item==name)
            return f'Cancel Buy {name if name=="Friendship points" else name+"s"} {price:,}'
        def shop_ocr():
            names=offered[state['page']-1] if offered is not None else ()
            if state['screen']!='shop' or 'Friendship points' not in names or 'Friendship points' in state['bought']:
                return dict(words=[])
            return dict(words=[dict(text=text,box=box) for text,box in (
                ('Currency',[1035,660,1135,685]),('Friendship',[1035,710,1180,742]),
                ('Points',[1190,710,1320,742]),('18,000',[1684,673,1786,704]),
                ('Buy',[1711,755,1757,787]))])
        app._fake_shop_ocr=shop_ocr
        def scroll():
            state['events'].append(('drag',));state['page']=2
        app.read_confirmation_text=Mock(side_effect=text)
        if mode=='adb':
            def runner(command,**kwargs):
                self.assertTrue(kwargs['check']);self.assertEqual(kwargs['timeout'],10)
                if 'screencap' in command:
                    ok,data=cv2.imencode('.png',cv2.cvtColor(np.asarray(image()),cv2.COLOR_RGB2BGR));self.assertTrue(ok)
                    return SimpleNamespace(stdout=data.tobytes(),returncode=0)
                if 'tap' in command:
                    # Device coordinates must map back to the normalized target.
                    x,y=map(int,command[-2:]);click(x*1920/width,y*1080/round(width*9/16))
                elif 'swipe' in command:scroll()
                else:self.fail('Unexpected device operation')
                return SimpleNamespace(returncode=0)
            app._adb_runner=Mock(side_effect=runner)
        else:
            app.mouse=Mock();app.mouse.pause_revision=0;app.mouse.screenshot.side_effect=image
            app.mouse.native_stove=mode=='mouse-stove'
            app.mouse.click.side_effect=click;app.mouse.drag.side_effect=lambda *_args,**_kwargs:scroll()
        return app,state

    def make_capped_adb_shop(self, gold_cap, offered, **buy_options):
        with patch.object(E7ADBShopRefresh, 'checkScreenDimension'):
            app = E7ADBShopRefresh(budget=6, gold_cap=gold_cap, adb_runner=Mock(), **buy_options)
        app._stop_key_ready.set()  # run_capped_shop uses a fake keyboard monitor.
        return self.attach_fake_shop(app, 'adb', items=True, offered=offered)

    def test_event_home_opens_observed_shop_in_adb_google_and_stove_without_refresh(self):
        for mode,width,height in (('adb',1920,1080),('mouse',1280,720),('mouse-stove',3840,2019)):
            with self.subTest(mode=mode):
                app,state=self.make_app(mode,width,height=height,home_control='event')
                state['screen']='home'
                with patch('e7_shop_flow.time.sleep'),contextlib.redirect_stdout(io.StringIO()):
                    self.assertTrue(app.clickShop())
                self.assertEqual(state['screen'],'shop');self.assertEqual(state['refreshes'],0)
                self.assertEqual(len(state['events']),1)
                _,x,y=state['events'][0];self.assertLess(abs(x-84)+abs(y-498),8)
                app.read_navigation_text.assert_not_called()
                app._save_home_failure.assert_not_called()

    def run_capped_shop(self, app, state):
        app._stop_requested = threading.Event()
        app.keyboard_thread = Mock()
        app.wait = Mock()
        state['screen'] = 'shop'
        del app.storage.writeToCSV  # Exercise the real history writer in the temporary directory.
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            history = Path(folder) / 'history.csv'
            with patch('E7ADBShopRefresh.append_session', side_effect=lambda _, row: append_session(history, row)), \
                 patch('e7_shop_flow.np.linspace', return_value=np.array([1.])), \
                 patch('e7_shop_flow.read_ui_text', side_effect=lambda *a, **kw: app._fake_shop_ocr()), \
                 contextlib.redirect_stdout(output):
                app.start()
            [session] = read_sessions(history)
        self.assertEqual(session['Outcome'], 'stopped')
        events = [json.loads(line.split(' ', 1)[1]) for line in output.getvalue().splitlines()
                  if line.startswith('E7GUI_GOLD_LIMIT_REACHED ')]
        self.assertEqual(events, [{'reason': session['Reason']}])
        self.assertEqual(int(session['Gold spent']), app.storage.getTotalCost())
        return session['Reason']

    def test_gold_cap_leaves_over_budget_buy_on_its_page_and_stops(self):
        covenant, mystic = 'Covenant bookmark', 'Mystic medal'
        for mode, offered, page in (('adb', ((covenant, mystic), ()), 1),
                                    ('mouse', ((covenant,), (mystic,)), 2)):
            with self.subTest(mode=mode):
                app, state = self.make_app(mode, items=True, offered=offered)
                app.gold_cap = 184000 + 280000 - 1
                self.assertEqual(self.run_capped_shop(app, state), 'Gold limit reached: next buy would cost 280,000')
                self.assertEqual((state['screen'], state['page'], state['refreshes']), ('shop', page, 0))
                self.assertEqual(state['bought'], {covenant})
                self.assertEqual(app.storage.getTotalCost(), 184000)
                self.assertEqual([event[0] for event in state['events']], ['shop', 'buy'] + ['drag'] * (page - 1))

    def test_gold_cap_refresh_uses_only_selected_prices_and_allows_exactly_enough(self):
        offered = (tuple(row[0] for row in ITEM_ROWS), ())
        for name, _, price, _ in ITEM_ROWS:
            for remaining in (price - 1, price):
                with self.subTest(name=name, remaining=remaining):
                    app, state = self.make_capped_adb_shop(
                        price + remaining, offered, buy_covenant=name == 'Covenant bookmark',
                        buy_mystic=name == 'Mystic medal', buy_friendship=name == 'Friendship points')
                    self.assertEqual(list(app.storage.inventory), [name])
                    reason = self.run_capped_shop(app, state)
                    buys = 2 if remaining == price else 1
                    spent = buys * price
                    self.assertEqual((state['refreshes'], app.storage.getTotalCost()), (buys - 1, spent))
                    self.assertEqual(state['bought'], {name})
                    self.assertEqual(reason, f'Gold limit reached: {spent:,} of {app.gold_cap:,} spent')

    def test_zero_gold_cap_stops_without_buying_or_refreshing(self):
        for name, _, price, _ in ITEM_ROWS:
            with self.subTest(name=name):
                app, state = self.make_capped_adb_shop(0, ((name,), ()), buy_friendship=True)
                reason = self.run_capped_shop(app, state)
                self.assertEqual(reason, f'Gold limit reached: next buy would cost {price:,}')
                self.assertEqual((state['screen'], state['events'], state['bought']), ('shop', [], set()))
                self.assertEqual((state['refreshes'], app.storage.getTotalCost()), (0, 0))
                self.assertTrue(app.end_of_refresh)
                self.assertFalse(app.loop_active)
                app.keyboard_thread.join.assert_called_once_with(timeout=1)

    def test_gold_cap_blocks_buy_during_final_skystone_scan(self):
        app, state = self.make_app('mouse', items=True, offered=(('Mystic medal',), ()))
        app.budget, app.gold_cap = 3, 280000 + 184000
        self.assertEqual(self.run_capped_shop(app, state), 'Gold limit reached: next buy would cost 280,000')
        self.assertEqual((state['refreshes'], state['bought'], app.storage.getTotalCost()), (1, set(), 280000))

    def test_affordable_buy_with_changed_confirmation_spends_nothing(self):
        app, state = self.make_app('adb', items=True)
        app.gold_cap = 184000
        state['screen'] = 'shop'
        app.read_confirmation_text.side_effect = ['Cancel Buy Covenant Bookmarks 184,000',
                                                  'Cancel Buy Mystic Medals 280,000']
        with patch('e7_shop_flow.read_ui_text', return_value=dict(words=[])), patch('e7_shop_flow.time.sleep'), \
             contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(MouseStopped, 'confirmation changed'):
            app.refreshShop()
        self.assertEqual([event[0] for event in state['events']], ['shop'])
        self.assertEqual((state['bought'], state['refreshes'], app.storage.getTotalCost()), (set(), 0, 0))

    def test_native_maximized_hidden_home_purchases_and_repeated_refreshes(self):
        for width,height in ((1920,1010),(3840,2019),(1920,1035)):
            with self.subTest(size=(width,height)):
                wallpaper=np.random.default_rng(width+height).integers(10,65,(1080,1920,3),dtype=np.uint8)
                app,state=self.make_app('mouse-stove',width,wallpaper,items=True,height=height)
                with patch('e7_shop_flow.hidden_home_matches',return_value=False),patch('e7_shop_flow.read_ui_text',return_value=dict(text='',words=[])),patch('e7_shop_flow.time.sleep'),contextlib.redirect_stdout(io.StringIO()):
                    app.refreshShop()
                self.assertEqual(state['refreshes'],2)
                self.assertEqual([item.count for item in app.storage.inventory.values()],[3,3])
                self.assertEqual([event[0] for event in state['events'][:2]],['hidden','home'])
                app._save_confirmation_failure.assert_not_called()

    def test_native_layout_exception_still_rejects_unsupported_shapes(self):
        for size in ((500,300),(1920,800),(1080,1920)):
            with self.subTest(size=size),self.assertRaises(MouseStopped):
                normalize_game_frame(Image.new('RGB',size),native_stove=True)
        for enabled in (False,None):
            with self.subTest(native_stove=enabled),self.assertRaises(MouseStopped):
                normalize_game_frame(Image.new('RGB',(1920,1010)),native_stove=enabled)

    # One test per transport, so the parallel runner can spread the matrix
    # across workers (a slow CI machine took most of the per-job limit for all three).
    def test_hidden_ui_and_two_consecutive_refreshes_over_adb_at_seeded_sizes(self):
        self._check_hidden_ui_and_two_consecutive_refreshes('adb')

    def test_hidden_ui_and_two_consecutive_refreshes_with_google_mouse_at_seeded_sizes(self):
        self._check_hidden_ui_and_two_consecutive_refreshes('mouse-google')

    def test_hidden_ui_and_two_consecutive_refreshes_with_stove_mouse_at_seeded_sizes(self):
        self._check_hidden_ui_and_two_consecutive_refreshes('mouse-stove')

    def _check_hidden_ui_and_two_consecutive_refreshes(self,mode):
        widths=[800,1238,1920]+[random.Random(seed).randint(1000,2600) for seed in (7,41)]
        for width in widths:
            with self.subTest(mode=mode,width=width):
                rng=np.random.default_rng(width);wallpaper=rng.integers(10,65,(1080,1920,3),dtype=np.uint8)
                app,state=self.make_app(mode,width,wallpaper)
                # Disable private wallpaper matching: exercise the generic reveal.
                with patch('e7_shop_flow.hidden_home_matches',return_value=False),patch('e7_shop_flow.read_ui_text',return_value=dict(text='',words=[])),patch('e7_shop_flow.time.sleep'),contextlib.redirect_stdout(io.StringIO()):
                    app.refreshShop()
                self.assertEqual(app.refresh_count,2);self.assertEqual(state['refreshes'],2)
                self.assertEqual([event[0] for event in state['events'] if event[0]!='drag'],['hidden','home','shop','refresh','shop','refresh'])
                app._save_confirmation_failure.assert_not_called()

    def test_both_currencies_are_bought_once_before_each_refresh_in_both_transports(self):
        for mode in ('adb','mouse'):
            app,state=self.make_app(mode,items=True);state['screen']='shop'
            with patch('e7_shop_flow.read_ui_text',return_value=dict(text='',words=[])),patch('e7_shop_flow.time.sleep'),contextlib.redirect_stdout(io.StringIO()):
                app.refreshShop()
            self.assertEqual(state['refreshes'],2)
            # Final generated inventory is checked even when the budget is exhausted.
            self.assertEqual([item.count for item in app.storage.inventory.values()],[3,3])
            self.assertEqual(sum(event[0]=='buy' for event in state['events']),6)

    def test_adb_dropped_swipe_is_dragged_again_before_page_two(self):
        # An emulator can drop a swipe; page two must not be page one again.
        app,state=self.make_app('adb',items=True);state['screen']='shop'
        runner=app._adb_runner.side_effect;swipes=[]
        def dropping(command,**kwargs):
            if 'swipe' in command:
                swipes.append(command)
                if len(swipes)==1:return SimpleNamespace(returncode=0)
            return runner(command,**kwargs)
        app._adb_runner.side_effect=dropping
        output=io.StringIO()
        with patch('e7_shop_flow.read_ui_text',return_value=dict(text='',words=[])),patch('e7_shop_flow.time.sleep'),contextlib.redirect_stdout(output):
            app.refreshShop()
        self.assertIn('The list did not scroll; dragging once more.',output.getvalue())
        self.assertEqual(state['refreshes'],2)
        self.assertEqual([item.count for item in app.storage.inventory.values()],[3,3])

    def test_confirmation_validator_rejects_mixed_items_and_conflicting_prices(self):
        for text,operation,item in (
            ('Cancel Confirm Refresh 30 Skystone 3','refresh',None),
            ('Cancel Buy Mystic Medals 280,000 Covenant Bookmarks 184,000','buy','Covenant bookmark'),
            ('Cancel Buy Covenant Bookmarks 184,000 280,000','buy','Covenant bookmark'),
            ('Cancel Buy Covenant Equipment 184,000','buy','Covenant bookmark'),
            ('Not enough Gold Cancel Buy Mystic Medals 280,000','buy','Mystic medal')):
            self.assertFalse(confirmation_matches(text,operation,item),text)

    def test_new_session_skips_previously_purchased_friendship_and_continues_across_clients(self):
        offered=(('Friendship points',),('Friendship points',))
        for mode,width,height in (('adb',1920,1080),('mouse-google',1280,720),('mouse-stove',3840,2019)):
            with self.subTest(mode=mode):
                app,state=self.make_app(mode,width,items=True,height=height,buy_friendship=True,offered=offered)
                state['screen']='shop';state['bought'].add('Friendship points')
                original=app._fake_shop_ocr
                def ocr(*unused,**kwargs):
                    if state['screen']=='shop' and 'Friendship points' in state['bought']:
                        return dict(words=[dict(text=text,box=box) for text,box in (
                            ('Currency',[1035,660,1135,685]),('Friendship',[1035,710,1180,742]),
                            ('Points',[1190,710,1320,742]),('Purchased',[1590,755,1790,787]))])
                    return original()
                with patch('e7_shop_flow.read_ui_text',side_effect=ocr),patch('e7_shop_flow.time.sleep'),contextlib.redirect_stdout(io.StringIO()):
                    app.refreshShop()
                self.assertEqual(state['refreshes'],2)
                self.assertEqual(app.storage.inventory['Friendship points'].count,2)
                self.assertEqual(sum(event[0]=='buy' for event in state['events']),2)
                app._save_confirmation_failure.assert_not_called()

    # One test per transport, so the parallel runner can spread the 21-case matrix
    # across workers (one test for both took a slow CI machine past the per-job limit).
    def test_friendship_and_every_mixed_inventory_are_bought_once_per_refresh_over_adb(self):
        self._check_friendship_and_every_mixed_inventory('adb')

    def test_friendship_and_every_mixed_inventory_are_bought_once_per_refresh_with_mouse(self):
        self._check_friendship_and_every_mixed_inventory('mouse')

    def _check_friendship_and_every_mixed_inventory(self,mode):
        names=[row[0] for row in ITEM_ROWS]
        combinations=[group for size in range(1,4) for group in itertools.combinations(names,size)]
        for group in combinations:
            # Also exercise first-page-only, lower-page-only, and overlap.
            for offered in ((group,group),((),group),(group,())):
                with self.subTest(mode=mode,offered=offered):
                    app,state=self.make_app(mode,items=True,buy_friendship=True,offered=offered)
                    state['screen']='shop'
                    output=io.StringIO()
                    # Generated icons are exactly 1:1. Other shared tests
                    # exercise real rescaling; this matrix checks combinations.
                    with patch('e7_shop_flow.np.linspace',return_value=np.array([1.])),patch('e7_shop_flow.read_ui_text',side_effect=lambda *_,**kwargs:app._fake_shop_ocr()),patch('e7_shop_flow.time.sleep'),contextlib.redirect_stdout(output):
                        app.refreshShop()
                    self.assertEqual(state['refreshes'],2)
                    self.assertEqual([item.count for item in app.storage.inventory.values()],
                                     [3 if name in group else 0 for name in names])
                    self.assertEqual(sum(event[0]=='buy' for event in state['events']),3*len(group))
                    self.assertEqual(app.storage.getTotalCost(),3*sum(price for name,_,price,_ in ITEM_ROWS if name in group))
                    stats=[json.loads(line[12:]) for line in output.getvalue().splitlines() if line.startswith('E7GUI_STATS ')]
                    self.assertEqual(stats[-1]['friendship'],3 if names[2] in group else 0)
                    app._save_confirmation_failure.assert_not_called()

    def test_mixed_available_rows_and_purchased_updates_in_ocr_fallback_with_friendship_on_or_off(self):
        names=tuple(row[0] for row in ITEM_ROWS)
        for enabled in (False,True):
            for mode in ('adb','mouse-google','mouse-stove'):
                with self.subTest(enabled=enabled,mode=mode):
                    app,state=self.make_app(mode,items=True,buy_friendship=enabled,offered=(names,names))
                    app.budget=3;state['screen']='shop'
                    for item in app.storage.inventory.values():
                        if item.image is not None:
                            # Deliberately too large at every matching scale:
                            # exercise the shared OCR fallback for Covenant and
                            # Mystic rather than the icon fast path.
                            item.image=np.zeros((1600,600),dtype=np.uint8)
                    def ocr(*unused,**kwargs):
                        words=[]
                        for name,filename,price,y in ITEM_ROWS:
                            prefix,noun=name.lower().split(' ',1)
                            words.extend(dict(text=text,box=box) for text,box in (
                                ('currency' if filename is None else 'summon',[1035,y-60,1135,y-35]),
                                (prefix,[1035,y-10,1180,y+22]),(noun,[1190,y-10,1335,y+22])))
                            if name in state['bought']:
                                words.append(dict(text='Purchased',box=[1590,y+35,1790,y+67]))
                            else:
                                words.extend(dict(text=text,box=box) for text,box in (
                                    (f'{price:,}',[1684,y-47,1786,y-16]),('Buy',[1711,y+35,1757,y+67])))
                        return dict(words=words)
                    with patch('e7_shop_flow.read_ui_text',side_effect=ocr),patch('e7_shop_flow.time.sleep'),contextlib.redirect_stdout(io.StringIO()):
                        app.refreshShop()
                    expected=[2,2]+([2] if enabled else [])
                    self.assertEqual([item.count for item in app.storage.inventory.values()],expected)
                    self.assertEqual(state['refreshes'],1)
                    self.assertEqual(sum(event[0]=='buy' for event in state['events']),sum(expected))
                    self.assertEqual(app.storage.getTotalCost(),2*(184000+280000+(18000 if enabled else 0)))
                    app._save_confirmation_failure.assert_not_called()

    def test_prebought_zero_stock_keeps_icon_and_buy_but_available_currencies_are_bought(self):
        names=tuple(row[0] for row in ITEM_ROWS)
        for mode in ('adb','mouse-google','mouse-stove'):
            for prebought in names:
                with self.subTest(mode=mode,prebought=prebought):
                    app,state=self.make_app(mode,items=True,buy_friendship=True,offered=(names,names))
                    app.budget=3;state['screen']='shop';state['bought'].add(prebought);state['keep_purchased_controls']=True
                    def ocr(*unused,**kwargs):
                        words=[]
                        for name,filename,price,y in ITEM_ROWS:
                            prefix,noun=name.lower().split(' ',1)
                            words.extend(dict(text=text,box=box) for text,box in (
                                ('currency' if filename is None else 'summon',[1035,y-60,1135,y-35]),
                                (prefix,[1035,y-10,1180,y+22]),(noun,[1190,y-10,1335,y+22]),
                                (f'{price:,}',[1684,y-47,1786,y-16]),('Buy',[1711,y+35,1757,y+67]),
                                ('0/1' if name in state['bought'] else '1/1',[1580,y+35,1628,y+67]),
                                ('Only',[1035,y+40,1085,y+70]),('1',[1094,y+40,1103,y+70]),('available',[1114,y+40,1220,y+70])))
                        return dict(words=words)
                    with patch('e7_shop_flow.read_ui_text',side_effect=ocr),patch('e7_shop_flow.time.sleep'),contextlib.redirect_stdout(io.StringIO()):
                        app.refreshShop()
                    expected=[1 if name==prebought else 2 for name in names]
                    self.assertEqual([item.count for item in app.storage.inventory.values()],expected)
                    self.assertEqual(state['refreshes'],1)
                    self.assertEqual(sum(event[0]=='buy' for event in state['events']),sum(expected))
                    self.assertEqual(app.storage.getTotalCost(),sum(price*count for (_,_,price,_),count in zip(ITEM_ROWS,expected)))

    def test_prebought_row_greyed_out_is_skipped_when_its_stock_is_unreadable(self):
        # Reported 2026-11-14 (W11 STOVE): a Covenant row bought before the
        # session kept its icon and green Buy button, the 0/1 inset was not
        # read, and the run clicked Buy and stopped at the confirmation.
        names=('Covenant bookmark','Mystic medal')
        for mode in ('adb','mouse-google','mouse-stove'):
            for prebought in names:
                with self.subTest(mode=mode,prebought=prebought):
                    app,state=self.make_app(mode,items=True,offered=(names,names))
                    app.budget=3;state['screen']='shop';state['bought'].add(prebought)
                    state['keep_purchased_controls']=True;state['name_text']=True
                    out=io.StringIO()
                    with patch('e7_shop_flow.read_ui_text',return_value=dict(words=[])),patch('e7_shop_flow.time.sleep'),contextlib.redirect_stdout(out):
                        app.refreshShop()
                    expected=[1 if name==prebought else 2 for name in names]
                    self.assertEqual([item.count for item in app.storage.inventory.values()],expected)
                    self.assertEqual(state['refreshes'],1)
                    self.assertIn(f'The {prebought} row is greyed out',out.getvalue())
                    app._save_confirmation_failure.assert_not_called()

    def test_friendship_is_ignored_when_not_selected_even_in_mixed_lists(self):
        names=tuple(row[0] for row in ITEM_ROWS)
        for mode in ('adb','mouse'):
            app,state=self.make_app(mode,items=True,offered=(names,names));state['screen']='shop'
            with patch('e7_shop_flow.read_ui_text',return_value=dict(text='',words=[])),patch('e7_shop_flow.time.sleep'),contextlib.redirect_stdout(io.StringIO()):
                app.refreshShop()
            self.assertEqual([item.count for item in app.storage.inventory.values()],[3,3])
            self.assertEqual(sum(event[0]=='buy' for event in state['events']),6)

    def test_friendship_confirmation_requires_name_price_and_no_conflicting_item(self):
        self.assertTrue(confirmation_matches('Cancel Buy Friendship Points 18,000','buy','Friendship points'))
        for text in ('Cancel Buy Friendship Equipment 18,000','Cancel Buy Friendship Points 180,000',
                     'Cancel Buy Friendship Bookmarks 18,000',
                     'Cancel Buy Covenant Bookmarks 18,000','Not enough Gold Cancel Buy Friendship Points 18,000',
                     'Cancel Buy Friendship Points 18,000 Mystic Medals','Cancel Buy Friendship Points 18,000 184,000'):
            self.assertFalse(confirmation_matches(text,'buy','Friendship points'),text)
        for item in ('Covenant bookmark','Mystic medal'):
            self.assertFalse(confirmation_matches(f'Cancel Buy {item}s 184,000 Friendship Bookmarks','buy',item))
        self.assertFalse(confirmation_matches('Cancel Confirm Use Skystone to refresh? Friendship','refresh'))

    def test_rejected_dialogs_and_stop_prevent_confirmation_through_both_transports(self):
        for mode in ('adb','mouse'):
            for text in ('Cancel Confirm Refresh 30 Skystone 3','Not enough Skystone Cancel Confirm Refresh 3 Skystone'):
                with self.subTest(mode=mode,text=text):
                    app,state=self.make_app(mode);state['screen']='shop'
                    app.read_confirmation_text=Mock(return_value=text)
                    # A clock that keeps advancing: the 5 s deadline expires after real reads.
                    clock=itertools.count()
                    with patch('e7_shop_flow.time.sleep'),patch('e7_shop_flow.time.monotonic',side_effect=lambda:next(clock)),self.assertRaises(MouseStopped):
                        app.clickRefresh()
                    # The dialog was read and rejected; the deadline did not expire first.
                    self.assertTrue(app.read_confirmation_text.called)
                    self.assertEqual([event[0] for event in state['events']],['shop'])
                    self.assertEqual(state['refreshes'],0)
            app,state=self.make_app(mode);state['screen']='shop'
            original=app.tap
            def stop_after_input(x,y):original(x,y);app.loop_active=False
            app.tap=stop_after_input
            with patch('e7_shop_flow.time.sleep'):self.assertFalse(app.clickRefresh())
            self.assertEqual(state['refreshes'],0);self.assertEqual(len(state['events']),1)

    def test_foreground_ocr_does_not_combine_dimmed_inventory_with_dialog(self):
        rgb=base_image();rgb[450:480,1000:1100]=230;rgb[500:530,1000:1100]=55
        result=dict(words=[dict(text='Mystic',box=[1000,450,1100,480]),dict(text='Covenant',box=[1000,500,1100,530])])
        with patch('e7_mouse_confirmation.read_ui_text',return_value=result):
            self.assertEqual(read_confirmation_text(rgb),'mystic')

    def test_adb_viewport_change_or_unreadable_capture_sends_no_action(self):
        app,state=self.make_app('adb');app.takeScreenshot();app._adb_geometry=FrameGeometry((800,450),(0,0,800,450))
        with self.assertRaisesRegex(MouseStopped,'viewport changed'):app.takeScreenshot()
        self.assertEqual(state['events'],[])
        app._adb_runner=Mock(return_value=SimpleNamespace(stdout=b'invalid png'))
        with self.assertRaisesRegex(MouseStopped,'unreadable'):app.takeScreenshot()

    def test_normal_adb_and_mouse_share_every_screen_action(self):
        for name in ('clickShop','_confirm','_home_menu_target','_click_button'):
            self.assertIs(getattr(E7ADBShopRefresh,name),getattr(ObservedShopFlow,name))
            self.assertIs(getattr(E7MouseShopRefresh,name),getattr(ObservedShopFlow,name))

    def test_normalized_mapping_retains_crop_and_rejects_invalid_targets(self):
        image=Image.new('RGB',(1280,800));image.paste(Image.fromarray(shop_image()).resize((1280,720)),(0,40))
        _,geometry=normalize_game_frame(image)
        self.assertEqual(geometry.bounds,(0,40,1280,760));self.assertEqual(geometry.point(960,540),(640,400))
        for point in ((-1,0),(1920,10),(float('nan'),20)):
            with self.assertRaises(MouseStopped):geometry.point(*point)
        with self.assertRaises(MouseStopped):normalize_game_frame(Image.new('RGB',(500,300)))
        with self.assertRaises(MouseStopped):normalize_game_frame(Image.new('RGB',(1920,800),(50,60,70)))

class SameConfirmationTests(unittest.TestCase):
    """The Confirm retry: confirm once more only on the very dialog that was clicked."""

    BOX = (900,700,1100,760)

    def flow(self,frames,*,resumed=(),stop_after=None):
        flow = SimpleNamespace(loop_active=True,_item_name='Covenant bookmark',_rgb=None,_capture_resumed=False,
                               read_confirmation_text=lambda frame:'text',_poll_wait=lambda action:None)
        frames, shots = iter(frames), [0]
        def take():
            shots[0] += 1
            flow._rgb = next(frames)
            flow._capture_resumed = shots[0] in resumed
            if stop_after is not None and shots[0] >= stop_after:
                flow.loop_active = False
        flow.takeScreenshot = take
        return flow

    def call(self,flow,*,settled,clock=None):
        frame = np.zeros((1080,1920,3),dtype=np.uint8)
        with patch('e7_shop_flow.confirmation_button',return_value=self.BOX),                 patch('e7_shop_flow.button_settled',return_value=settled),                 patch('e7_shop_flow.confirmation_matches',return_value=True),                 patch('e7_shop_flow.time.monotonic',side_effect=clock or itertools.count(0,.25)):
            return ObservedShopFlow._same_confirmation_open(flow,'buy',frame,self.BOX)

    def test_animating_dialog_held_in_place_is_confirmed_once_more(self):
        frames = [np.full((1080,1920,3),n,dtype=np.uint8) for n in range(20)]
        self.assertEqual(self.call(self.flow(frames),settled=False),self.BOX)

    def test_any_pause_gives_up(self):
        frames = [np.zeros((1080,1920,3),dtype=np.uint8)]*20
        for shot in (1,2,3):
            with self.subTest(shot=shot):
                self.assertIsNone(self.call(self.flow(frames,resumed={shot}),settled=shot==1 or shot==2))
        self.assertIsNone(self.call(self.flow(frames,resumed={3}),settled=False))

    def test_stop_during_a_capture_gives_up(self):
        frames = [np.zeros((1080,1920,3),dtype=np.uint8)]*20
        for shot in (1,2):
            with self.subTest(shot=shot):
                self.assertIsNone(self.call(self.flow(frames,stop_after=shot),settled=True))

    def test_moved_button_gives_up(self):
        frames = [np.zeros((1080,1920,3),dtype=np.uint8)]*20
        moved = (950,700,1150,760)
        with patch('e7_shop_flow.confirmation_button',side_effect=[self.BOX,self.BOX,moved]),                 patch('e7_shop_flow.button_settled',return_value=False),                 patch('e7_shop_flow.confirmation_matches',return_value=True),                 patch('e7_shop_flow.time.monotonic',side_effect=itertools.count(0,.25)):
            self.assertIsNone(ObservedShopFlow._same_confirmation_open(
                self.flow(frames),'buy',np.zeros((1080,1920,3),dtype=np.uint8),self.BOX))


class RowRecheckTests(unittest.TestCase):
    def test_tilted_ocr_word_bounds_are_mapped_back_to_level_ui(self):
        from e7_mouse_confirmation import level_box
        self.assertEqual(level_box([1,2,3,4],None,(100,50)),[1,2,3,4])
        self.assertEqual(level_box([1,2,3,4],0,(100,50)),[1,2,3,4])
        # Google Play Games purchased Friendship row: the 2x row crop at
        # (1010,894)-(1880,1080) read at -4 degrees placed Buy ~22px low.
        # The level whole-list read of the same frame had Buy at
        # (1772,997)-(1820,1031); stock pairing allows 12px.
        x1,y1,x2,y2=level_box([1516,250,1618,324],-4.0,(1740,372))
        buy=[x1/2+1010,y1/2+894,x2/2+1010,y2/2+894]
        self.assertLessEqual(max(abs(a-b) for a,b in zip(buy,(1772,997,1820,1031))),12)

    def recheck_app(self,outcomes):
        from e7_shop_flow import UnclearShopRow
        app=E7ADBShopRefresh.__new__(E7ADBShopRefresh)
        app.loop_active=True
        results=iter(outcomes)
        def find(frame,image):
            result=next(results)
            if result=='unclear':raise UnclearShopRow('The shop button stock is ambiguous. Stopped before scrolling or refreshing.')
            return result
        app.findItemPosition=Mock(side_effect=find)
        app.takeScreenshot=Mock(return_value='fresh')
        app._wait_observed=Mock()
        app.navigation=Mock()
        return app

    def test_unclear_row_is_reread_from_a_fresh_capture_without_input(self):
        app=self.recheck_app(['unclear',None])
        self.assertIsNone(app._find_item_rechecked('first','template'))
        self.assertEqual([c.args[0] for c in app.findItemPosition.call_args_list],['first','fresh'])
        app.navigation.require_shop.assert_called_once_with('fresh')
        app=self.recheck_app(['unclear',(1796,1014)])
        self.assertEqual(app._find_item_rechecked('first','template'),(1796,1014))

    def test_persistently_unclear_row_still_stops_and_other_stops_are_not_retried(self):
        from e7_shop_flow import UnclearShopRow
        app=self.recheck_app(['unclear']*3)
        with self.assertRaises(UnclearShopRow):app._find_item_rechecked('first','template')
        self.assertEqual(app.findItemPosition.call_count,3)
        app=self.recheck_app([])
        app.findItemPosition=Mock(side_effect=MouseStopped('The selected game lost focus.'))
        with self.assertRaises(MouseStopped):app._find_item_rechecked('first','template')
        app.takeScreenshot.assert_not_called()

    def shop_recheck_app(self,visible,fast=True):
        app=E7ADBShopRefresh.__new__(E7ADBShopRefresh)
        app.loop_active,app.fast_waits=True,fast
        app.navigation=Mock();app.navigation.shop_visible=Mock(side_effect=lambda frame:frame in visible)
        app._settled_screenshot=Mock(side_effect=['fresh1','fresh2'])
        app.takeScreenshot=Mock(side_effect=['fresh1','fresh2'])
        app._wait_observed=Mock()
        return app

    def test_unverified_shop_frame_is_reread_before_the_page_scan(self):
        # Windows windowed 2026-11-14: a pointer pause during the page-two
        # scroll settle left one frame without the shop title (title=0.199).
        app=self.shop_recheck_app({'fresh1'})
        with patch('builtins.print') as printed:
            self.assertEqual(app._shop_rechecked('first'),'fresh1')
        self.assertIn('checking again',printed.call_args.args[0])
        app._settled_screenshot.assert_called_once_with(1,'shop recheck')
        app.navigation.require_shop.assert_not_called()
        app=self.shop_recheck_app({'first'})
        self.assertEqual(app._shop_rechecked('first'),'first')
        app._settled_screenshot.assert_not_called()
        app=self.shop_recheck_app({'fresh2'},fast=False)
        with patch('builtins.print'):self.assertEqual(app._shop_rechecked('first'),'fresh2')
        self.assertEqual(app._wait_observed.call_count,2)

    def test_shop_missing_on_every_reread_still_stops_with_details(self):
        app=self.shop_recheck_app(set())
        app.navigation.require_shop=Mock(side_effect=RuntimeError('Secret Shop screen could not be verified (test).'))
        with patch('builtins.print'),self.assertRaisesRegex(RuntimeError,'could not be verified'):
            app._shop_rechecked('first')
        self.assertEqual(app._settled_screenshot.call_count,2)
        app.navigation.require_shop.assert_called_once_with('fresh2')
        app=self.shop_recheck_app(set());app._settled_screenshot=Mock(return_value=None)
        with patch('builtins.print'):self.assertIsNone(app._shop_rechecked('first'))
        app.navigation.require_shop.assert_not_called()

if __name__=='__main__':unittest.main()
