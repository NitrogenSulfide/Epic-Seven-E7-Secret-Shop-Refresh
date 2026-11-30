"""Static, locally composited scenery for Tk; no window or desktop transparency."""
import time
import tkinter as tk
from tkinter import ttk

try:
    from PIL import Image, ImageDraw, ImageOps, ImageTk
except ImportError:
    Image = None


def avatar_icon(master, asset_dir, size):
    if Image is None:
        return None
    try:
        with Image.open(asset_dir / 'blue-natto-minimal-mark.png') as source:
            icon = source.convert('RGBA').resize((size, size), Image.Resampling.LANCZOS)
        return ImageTk.PhotoImage(icon, master=master)
    except OSError:
        return None


def github_icon(master, asset_dir, size, dark, color=None):
    if Image is None:
        return None
    filename = 'github-white.png' if dark else 'github-black.png'
    try:
        with Image.open(asset_dir / filename) as source:
            icon = source.convert('RGBA')
            icon.thumbnail((size, size), Image.Resampling.LANCZOS)
            if color:
                tinted = Image.new('RGBA', icon.size, color)
                tinted.putalpha(icon.getchannel('A'))
                icon = tinted
        return ImageTk.PhotoImage(icon, master=master)
    except OSError:
        return None


def star_icon(master, size, dark):
    if Image is None:
        return None
    import math
    s = size * 4
    image = Image.new('RGBA', (s, s))
    draw = ImageDraw.Draw(image)
    color = '#fbbf24' if dark else '#d97706'
    cx, cy = s * .5, s * .52
    outer, inner = s * .42, s * .19
    points = []
    for index in range(10):
        angle = math.radians(-90 + index * 36)
        radius = outer if index % 2 == 0 else inner
        points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    draw.polygon(points, fill=color)
    return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=master)


def bug_icon(master, size):
    if Image is None:
        return None
    s = size * 3
    image = Image.new('RGBA', (s, s))
    draw = ImageDraw.Draw(image)
    blue, ink = '#60a5fa', '#2563eb'
    width = max(2, s // 14)
    for y in (.37, .55, .73):
        draw.line((s*.12, s*y, s*.88, s*y), fill=blue, width=width)
    draw.line((s*.35,s*.08,s*.43,s*.25), fill=blue, width=width)
    draw.line((s*.65,s*.08,s*.57,s*.25), fill=blue, width=width)
    draw.ellipse((s*.29,s*.21,s*.71,s*.89), fill=blue)
    draw.line((s*.5,s*.42,s*.5,s*.79), fill=ink, width=max(2,s//20))
    return ImageTk.PhotoImage(image.resize((size,size), Image.Resampling.LANCZOS), master=master)


def update_icon(master, size, color='#ffffff'):
    """Two arrows chasing each other round a circle: the classic "update" sign."""
    if Image is None:
        return None
    import math
    s = size * 4
    image = Image.new('RGBA', (s, s))
    draw = ImageDraw.Draw(image)
    width = max(2, round(s * .11))
    box = (s*.16, s*.16, s*.84, s*.84)
    radius = s * .34
    centre = s * .5
    for start, end in ((200, 335), (20, 155)):  # degrees, clockwise from 3 o'clock (PIL's arcs)
        draw.arc(box, start, end, fill=color, width=width)
        a = math.radians(end)
        tip_x, tip_y = centre + radius * math.cos(a), centre + radius * math.sin(a)
        heading = a + math.pi / 2  # clockwise tangent
        head = s * .2
        back = (tip_x - head * .55 * math.cos(heading), tip_y - head * .55 * math.sin(heading))
        side = (math.cos(a) * head * .5, math.sin(a) * head * .5)
        draw.polygon([(tip_x + head * .45 * math.cos(heading), tip_y + head * .45 * math.sin(heading)),
                      (back[0] + side[0], back[1] + side[1]), (back[0] - side[0], back[1] - side[1])], fill=color)
    return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=master)


def coffee_icon(master, size):
    if Image is None:
        return None
    s = size * 3
    image = Image.new('RGBA', (s, s))
    draw = ImageDraw.Draw(image)
    blue = '#60a5fa'
    draw.arc((s*.59, s*.31, s*.93, s*.71), 270, 90, fill=blue, width=max(2, s//12))
    draw.rounded_rectangle((s*.13, s*.27, s*.70, s*.79), radius=s*.12, fill=blue)
    draw.line((s*.10, s*.90, s*.82, s*.90), fill=blue, width=max(2, s//14))
    return ImageTk.PhotoImage(image.resize((size, size), Image.Resampling.LANCZOS), master=master)


def theme_icon(master, size, dark):
    if Image is None:
        return None
    canvas = Image.new('RGBA', (size*3, size*3))
    draw = ImageDraw.Draw(canvas)
    color = '#fbbf24' if dark else '#334155'
    s = size*3
    if dark:
        draw.ellipse((s*.30,s*.30,s*.70,s*.70), fill=color)
        import math
        for angle in range(0,360,45):
            a = math.radians(angle)
            draw.line((s*(.5+.31*math.cos(a)),s*(.5+.31*math.sin(a)),
                       s*(.5+.43*math.cos(a)),s*(.5+.43*math.sin(a))), fill=color, width=max(2,s//16))
    else:
        draw.ellipse((s*.16,s*.12,s*.84,s*.87), fill=color)
        draw.ellipse((s*.38,s*.03,s*.96,s*.66), fill=(0,0,0,0))
    return ImageTk.PhotoImage(canvas.resize((size,size), Image.Resampling.LANCZOS), master=master)


def currency_icons(master, assets, size):
    if Image is None:
        return {}
    icons = {}
    for key, name in (('mystic','mystic-medal.png'),('covenant','covenant-bookmark.png'),('spent','skystone.png'),('friendship','friendship-points-heart.png'),
                      ('gold','gold-coin.png')):
        path = assets/name
        if path.is_file():
            with Image.open(path) as original:
                image = original.convert('RGBA')
                # Transparent padding in the supplied currency images should
                # not make one counter's icon appear much smaller than another.
                bounds = image.getbbox()
                if bounds:
                    image = image.crop(bounds)
                image.thumbnail((size,size), Image.Resampling.LANCZOS)
                tile = Image.new('RGBA',(size,size))
                tile.alpha_composite(image,((size-image.width)//2,(size-image.height)//2))
                icons[key] = ImageTk.PhotoImage(tile,master=master)
    return icons


def profile_avatar(master, assets, size):
    if Image is None:
        return None
    try:
        with Image.open(assets/'blue-natto-avatar.png') as source:
            avatar = ImageOps.fit(source.convert('RGBA'), (size,size), Image.Resampling.LANCZOS)
        mask = Image.new('L', (size,size))
        ImageDraw.Draw(mask).ellipse((0,0,size-1,size-1), fill=255)
        avatar.putalpha(mask)
        return ImageTk.PhotoImage(avatar,master=master)
    except (OSError,tk.TclError):
        return None


# Scenery renders once a resize has paused this long, and at least this often
# during one long continuous resize.
SCENERY_SETTLE_MS = 90
SCENERY_MAX_WAIT_MS = 400


class Scenery:
    """Align tinted image crops across otherwise opaque ttk frames and labels.

    Fields/tables remain solid for legibility. Crop images have zero layout
    minimums, so they never change geometry or create resize feedback loops.
    The original files stay intact; all blending is an in-memory UI render.
    """
    def __init__(self, root, assets):
        self.root, self.assets = root, assets
        self.widgets = []
        self.checkbox_styles = {}
        self.job = None
        self.cache_key = None
        self.renders = 0
        self.render_calls = 0
        self.checkbox_theme = None
        self.pending_since = 0.0
        self.job_immediate = False
        self._corner_cache = {}
        self.enabled = True
        self.styles = {}  # widget -> (scenery style, original style) for the plain-background switch
        self.layer_image = None
        self.backdrop_key = None
        self.layer = tk.Label(root,borderwidth=0,highlightthickness=0)
        self.layer.place(x=0,y=0,relwidth=1,relheight=1)
        self.layer.lower()
        if Image is None:
            return
        self.sources = {}
        for dark, filename in ((False,'background-day-hd.png'),(True,'background-night-hd.png')):
            path = assets/filename
            if path.is_file():
                with Image.open(path) as source:
                    scene = source.convert('RGB')
                    self.sources[dark] = Image.blend(Image.new('RGB', scene.size, '#111827' if dark else '#f3f5f8'),
                                                    scene, .23 if dark else .20)
        style = ttk.Style(root)
        def visit(parent):
            for widget in parent.winfo_children():
                visit(widget)
                if widget.winfo_class() not in ('TFrame','TLabel','TCheckbutton'):
                    continue
                if str(widget.cget('style')).startswith('Tile.'):
                    continue  # Item and mode tiles are solid cards, like buttons.
                cards = getattr(root, 'metric_cards', ())
                if self._inside_card(widget) and widget not in cards and widget.master not in cards:
                    continue  # Cards are solid surfaces; their metric tiles are drawn below.
                ancestor = widget.master
                while ancestor is not root and ancestor.winfo_class() != 'TLabelframe':
                    ancestor = ancestor.master
                if ancestor is not root:
                    continue  # Keep the estimate's solid reading surface intact.
                original = widget.cget('style') or widget.winfo_class()
                name = f'Scenery{len(self.widgets)}.{original}'
                element = f'Scenery{len(self.widgets)}.image'
                # Tiny 1px image elements tile millions of times on a HiDPI
                # window before the first composition. Use a cheap large
                # placeholder; its zero layout minimum still claims no space.
                # Pillow writes each new crop straight into this Tk photo (see _fill).
                photo = ImageTk.PhotoImage('RGB',(128,128),master=root)
                style.element_create(element,'image',photo,sticky='nswe',width=0,height=0)
                children = [('Label.padding',{'sticky':'nswe','children':[('Label.label',{'sticky':'nswe'})]})] if widget.winfo_class() == 'TLabel' else []
                if widget.winfo_class() == 'TCheckbutton':
                    children = style.layout(original)
                    self.checkbox_styles[widget] = (name,element,original)
                options = {'sticky':'nswe'}
                if children:
                    options['children'] = children
                style.layout(name,[(element,options)])
                self.styles[widget] = (name, widget.cget('style'))
                widget.configure(style=name)
                self.widgets.append([widget,photo,None])
        visit(root)
        root.bind('<Configure>',self.schedule,add='+')

    def _cards(self):
        return tuple(getattr(self.root, 'scenery_cards', ()))

    def _inside_card(self, widget):
        """True for widgets on one of the solid rounded cards (sidebar, dashboard)."""
        cards = self._cards()
        ancestor = widget.master
        while ancestor is not None:
            if ancestor in cards:
                return True
            ancestor = ancestor.master
        return False

    def _corners(self, radius, line):
        """Antialiased fill and outline masks for one 2r x 2r rounded square, cached.

        Cards are a plain rectangle plus four corner quadrants, so only the
        corners need supersampling; resizing a card never redraws them.
        """
        key = (radius, line)
        cached = self._corner_cache.get(key)
        if cached is None:
            scale, size = 3, 2*radius
            masks = []
            for outline in (False, True):
                big = Image.new('L', (size*scale, size*scale), 0)
                box = (0, 0, size*scale-1, size*scale-1)
                if outline:
                    ImageDraw.Draw(big).rounded_rectangle(box, radius=radius*scale, outline=255, width=line*scale)
                else:
                    ImageDraw.Draw(big).rounded_rectangle(box, radius=radius*scale, fill=255)
                masks.append(big.resize((size, size), Image.Resampling.LANCZOS))
            cached = self._corner_cache[key] = tuple(masks)
        return cached

    def _rounded(self, base, w, h, fill, border, radius):
        """Paint a rounded rectangle over base (smooth corners from the corner cache)."""
        line = max(1, self.root._dp(1))
        radius = min(radius, w//2, h//2)
        if radius < 1:
            base.paste(fill, (0, 0, w, h))
            return base
        fill_corners, edge_corners = self._corners(radius, line)
        mask = Image.new('L', (w, h), 255)
        edge = Image.new('L', (w, h), 0)
        edge.paste(255, (0, 0, w, line))
        edge.paste(255, (0, h-line, w, h))
        edge.paste(255, (0, 0, line, h))
        edge.paste(255, (w-line, 0, w, h))
        r = radius
        for (sx, sy), (dx, dy) in (((0, 0), (0, 0)), ((r, 0), (w-r, 0)), ((0, r), (0, h-r)), ((r, r), (w-r, h-r))):
            quadrant = (sx, sy, sx+r, sy+r)
            mask.paste(fill_corners.crop(quadrant), (dx, dy))
            edge.paste(edge_corners.crop(quadrant), (dx, dy))
        base.paste(Image.new('RGB', (w, h), fill), (0, 0), mask)
        base.paste(Image.new('RGB', (w, h), border), (0, 0), edge)
        return base

    def _fill(self, photo, image):
        """Resize a Pillow-made Tk photo and write image into it, without a temporary copy."""
        photo.tk.call(str(photo), 'configure', '-width', image.width, '-height', image.height)
        photo.paste(image)

    def set_enabled(self, enabled):
        """Plain background (F6): swap every see-through widget back to its own
        solid ttk style and hide the artwork layer, or restore both. Live, no restart."""
        enabled = bool(enabled)
        if enabled == self.enabled:
            return
        self.enabled = enabled
        if not enabled:
            self.close()
            self.layer.place_forget()
        for widget, (name, original) in self.styles.items():
            if widget.winfo_exists():
                widget.configure(style=name if enabled else original)
        if enabled:
            self.layer.place(x=0,y=0,relwidth=1,relheight=1)
            self.layer.lower()
            for item in self.widgets:
                item[2] = None  # crops were not kept current while plain
            self.cache_key = None
            self.schedule()

    def schedule(self, event=None):
        if Image is None or not getattr(self,'sources',{}) or not self.enabled:
            return
        tracker = getattr(self.root, 'tracker', None)
        if tracker is not None and tracker.active:
            return  # The full window is hidden; render once it returns.
        # Root moves do not change the relative artwork coordinates.
        if event is not None and event.widget is self.root and self.cache_key == (
                self.root.winfo_width(), self.root.winfo_height(), self.root.dark_mode.get()):
            return
        # Wait until the size settles: one render after the last change instead
        # of a render every few frames while the edge is still being dragged.
        # A long continuous drag still refreshes every SCENERY_MAX_WAIT_MS.
        now = time.monotonic()
        if self.job is not None:
            if self.job_immediate:
                return  # an immediate render is already queued
            if event is not None and now - self.pending_since >= SCENERY_MAX_WAIT_MS/1000:
                return  # the pending render runs soon enough
            self.root.after_cancel(self.job)  # re-arm, or expedite for a direct request
        else:
            self.pending_since = now
        self.job_immediate = event is None
        self.job = self.root.after(SCENERY_SETTLE_MS if event is not None else 0, self.render)

    def render(self):
        if self.job is not None:
            self.root.after_cancel(self.job)
        self.job = None
        if not self.enabled:
            return
        self.render_calls += 1
        dark = self.root.dark_mode.get()
        if dark not in self.sources:
            return
        width,height = self.root.winfo_width(),self.root.winfo_height()
        if width < 20 or height < 20:
            return
        key = (width,height,dark)
        # The artwork is fitted once to the screen (or a larger window) and
        # pinned to the window's top-left corner. Resizing then only reveals
        # more or less of it, so widgets that did not move keep their crops
        # and the full-window layer is never rewritten while dragging an edge.
        screen_w, screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        # Past the screen size (a larger second monitor), grow in quarter-screen
        # steps so dragging an edge there does not re-fit the art every pixel.
        def cover(size, screen):
            return size if size <= screen else screen + -(-(size - screen) // (screen // 4 or 1)) * (screen // 4 or 1)
        backdrop_key = (cover(width, screen_w), cover(height, screen_h), dark)
        if self.backdrop_key is not None and backdrop_key[2] == self.backdrop_key[2]:
            # Never shrink: a smaller window just shows less of the same art.
            backdrop_key = (max(backdrop_key[0], self.backdrop_key[0]), max(backdrop_key[1], self.backdrop_key[1]), dark)
        if backdrop_key != self.backdrop_key:
            # Tint is already composed; soft background artwork needs no sharp
            # Lanczos resampling.
            self.backdrop = ImageOps.fit(self.sources[dark], backdrop_key[:2], Image.Resampling.BILINEAR)
            if self.layer_image is None:
                self.layer_image = ImageTk.PhotoImage('RGB', backdrop_key[:2], master=self.root)
                self.layer.configure(image=self.layer_image, anchor='nw')
            self._fill(self.layer_image, self.backdrop)
            self.backdrop_key = backdrop_key
        if key != self.cache_key:
            self.cache_key = key
            self.renders += 1
        style = ttk.Style(self.root)
        if self.checkbox_theme != dark:
            for widget,(name,element,original) in self.checkbox_styles.items():
                style.layout(name,[(element,{'sticky':'nswe','children':style.layout(original)})])
            self.checkbox_theme = dark
        # The settings canvas only applies its forced content width on a redraw.
        update = getattr(self.root, "_update_settings_scroll", None)
        if update is not None:
            update()
        rx,ry = self.root.winfo_rootx(),self.root.winfo_rooty()
        for item in self.widgets:
            widget,photo,previous = item
            if not widget.winfo_exists() or not widget.winfo_ismapped():
                continue
            x,y = widget.winfo_rootx()-rx,widget.winfo_rooty()-ry
            w,h = widget.winfo_width(),widget.winfo_height()
            rectangle = (x,y,w,h,self.backdrop_key)
            if rectangle == previous or w < 1 or h < 1:
                continue
            crop = self.backdrop.crop((x,y,x+w,y+h))
            panel = ttk.Style(self.root).lookup('TFrame', 'background') or ('#111827' if dark else '#f3f5f8')
            border = '#475569' if dark else '#cbd5e1'
            tile = '#1e293b' if dark else '#ffffff'
            cards = self.root.metric_cards
            if widget in self._cards():
                crop = self._rounded(crop, w, h, panel, border, self.root._dp(14))
            elif widget in cards and self._inside_card(widget):
                # A metric tile on the solid dashboard card.
                crop = self._rounded(Image.new('RGB', (w, h), panel), w, h, tile, border, self.root._dp(8))
            elif widget.master in cards and self._inside_card(widget):
                crop = Image.new('RGB', (w, h), tile)
            elif widget in cards or widget.master in cards:
                crop = Image.blend(crop,Image.new('RGB',(w,h),'#1e293b' if dark else '#ffffff'),.72)
                if widget in cards:
                    draw = ImageDraw.Draw(crop)
                    draw.rounded_rectangle((0,0,w-1,h-1),radius=self.root._dp(8),outline='#475569' if dark else '#cbd5e1')
            self._fill(photo, crop)
            # ttk image elements don't repaint when their source pixels change.
            # Reapply the existing style after filling the crop, without
            # changing its geometry or the widget's options.
            widget.configure(style=widget.cget('style'))
            item[2] = rectangle

    def close(self):
        if self.job is not None:
            self.root.after_cancel(self.job)
            self.job = None


class ThemeHint:
    def __init__(self, button, text):
        self.button,self.text = button,text
        self.job,self.window = None,None
        button.bind('<Enter>',self.enter,add='+')
        button.bind('<Leave>',self.hide,add='+')
        button.bind('<ButtonPress>',self.hide,add='+')
        button.bind('<FocusIn>',self.enter,add='+')
        button.bind('<FocusOut>',self.hide,add='+')

    def enter(self,event=None):
        self.hide()
        self.job = self.button.after(500,self.show)

    def show(self):
        self.job = None
        self.window = tk.Toplevel(self.button)
        self.window.overrideredirect(True)
        self.window.geometry(f'+{self.button.winfo_rootx()-100}+{self.button.winfo_rooty()+self.button.winfo_height()+6}')
        tk.Label(self.window,text=self.text(),bg='#0f172a',fg='white',padx=10,pady=6).pack()

    def hide(self,event=None):
        if self.job is not None:
            self.button.after_cancel(self.job)
            self.job = None
        if self.window is not None:
            self.window.destroy()
            self.window = None
