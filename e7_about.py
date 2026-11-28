"""Local welcome, attribution and licence view; links open only on user clicks."""
from pathlib import Path
import os
import tkinter as tk
from tkinter import ttk
import webbrowser
from e7_appearance import profile_avatar
from e7_i18n import t

class AboutDialog(tk.Toplevel):
    def __init__(self, app, project, first_time=False):
        super().__init__(app)
        self.app = app
        self.app_asset_dir = project/'e7_gui_assets'
        self.title(t('about.welcome_title') if first_time else t('about.title'))
        self.transient(app)
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.bind('<Escape>', lambda _: self.close())
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.colored = []
        self.readers = []
        dp = app._dp
        header = tk.Frame(self, padx=dp(20), pady=dp(16))
        header.grid(row=0, column=0, sticky='ew')
        self.colored.append(header)
        self.avatar_image = profile_avatar(self,project/'e7_gui_assets',dp(72))
        text_column = 1 if self.avatar_image else 0
        header.columnconfigure(text_column,weight=1)
        if self.avatar_image:
            avatar = tk.Label(header,image=self.avatar_image,borderwidth=0)
            avatar.grid(row=0,column=0,rowspan=3,padx=(0,dp(16)),sticky='n')
            self.colored.append(avatar)
        for row, (text, font) in enumerate(((t('about.app_name'), ('Segoe UI',18,'bold')),
                           (t('about.byline'), app.heading_font),
                           (f'{read_document(project / "VERSION").strip()} · {"Windows" if os.name == "nt" else "Linux"}', app.ui_font))):
            label = tk.Label(header, text=text, font=font, anchor='w')
            label.grid(row=row,column=text_column,sticky='ew',pady=(0,dp(3)))
            self.colored.append(label)
        notebook = ttk.Notebook(self)
        notebook.grid(row=1, column=0, sticky='nsew', padx=dp(20))
        self.notebook = notebook
        tested_clients = t('about.tested_clients')
        overview = t('about.overview', tested_clients=tested_clients)
        for title, contents in ((t('about.overview_tab'),overview),
                                (t('about.quickstart_tab'),t('about.quickstart') + tested_clients),
                                (t('about.release_notes_tab'),read_document(project/'CHANGELOG.txt')),
                                (t('about.full_credits_tab'),read_document(project/'CREDITS.txt')),
                                (t('about.licence_tab'),read_document(project/'LICENSE'))):
            panel = ttk.Frame(notebook, padding=dp(8))
            panel.columnconfigure(0, weight=1)
            panel.rowconfigure(0, weight=1)
            reader = tk.Text(panel, wrap='word', font=app.ui_font,
                             relief='flat', borderwidth=0, padx=dp(8), pady=dp(8),
                             width=40, height=8, takefocus=True)
            reader.grid(row=0,column=0,sticky='nsew')
            scrollbar = ttk.Scrollbar(panel,command=reader.yview)
            scrollbar.grid(row=0,column=1,sticky='ns')
            reader.configure(yscrollcommand=scrollbar.set)
            reader.insert('1.0',contents)
            reader.configure(state='disabled')
            self.readers.append(reader)
            notebook.add(panel,text=title)
        footer = ttk.Frame(self,padding=dp(20))
        footer.grid(row=2,column=0,sticky='ew')
        footer.columnconfigure(0,weight=1)
        self.startup_check = ttk.Checkbutton(footer,text=t('about.show_on_startup'),
                                             variable=app.credits_on_startup,
                                             command=app._save_credits_preference,
                                             style='Large.TCheckbutton')
        self.startup_check.grid(row=0,column=0,columnspan=3,sticky='w',pady=(0,dp(2)))
        # Once a day the app asks GitHub for the latest version number; nothing is downloaded.
        self.update_check = ttk.Checkbutton(footer,text=t('update.check_on_startup'),
                                            variable=app.check_updates,
                                            command=app._save_update_preference,
                                            style='Large.TCheckbutton')
        self.update_check.grid(row=1,column=0,columnspan=3,sticky='w')
        update_row = ttk.Frame(footer)
        update_row.grid(row=2,column=0,columnspan=3,sticky='ew',pady=(dp(2),dp(10)))
        update_row.columnconfigure(1,weight=1)
        self.check_now_button = ttk.Button(update_row,text=t('update.check_now'),command=self.check_now,cursor='hand2')
        self.check_now_button.grid(row=0,column=0,sticky='w')
        self.update_status = tk.StringVar()
        ttk.Label(update_row,textvariable=self.update_status,wraplength=dp(460)).grid(row=0,column=1,sticky='w',padx=(dp(10),0))
        links = ttk.Frame(footer)
        links.grid(row=3,column=0,sticky='w')
        ttk.Button(links,text=t('about.upstream_project'),command=lambda: webbrowser.open('https://github.com/Solunium/Epic-Seven-E7-Secret-Shop-Refresh')).pack(side='left')
        self.continue_button = ttk.Button(footer,text=t('about.continue') if first_time else t('common.close'),command=self.close,style='Accent.TButton')
        self.continue_button.grid(row=3,column=2,sticky='e',padx=(dp(8),0))
        self.apply_theme(app.dark_mode.get())
        left,top,width,height = app._screen_work_area()
        w,h = min(dp(700),width-dp(48)),min(dp(720),height-dp(48))
        self.minsize(min(dp(600),w),min(dp(420),h))
        x = max(left,min(app.winfo_rootx()+(app.winfo_width()-w)//2,left+width-w))
        y = max(top,min(app.winfo_rooty()+(app.winfo_height()-h)//2,top+height-h))
        self.geometry(f'{w}x{h}+{x}+{y}')

    def apply_theme(self,dark):
        bg,field,fg = ('#111827','#1e293b','#e2e8f0') if dark else ('#f3f5f8','#ffffff','#1e293b')
        self.configure(bg=bg)
        for widget in self.colored:
            widget.configure(bg=bg)
            if isinstance(widget,tk.Label):
                widget.configure(fg=fg)
        for reader in self.readers:
            reader.configure(bg=field,fg=fg,insertbackground=fg,selectbackground='#2563eb',selectforeground='white')

    def check_now(self):
        if self.app._start_update_check(manual=True):
            self.check_now_button.configure(state='disabled')
            self.update_status.set(t('update.checking'))

    def show_update_result(self, result, current):
        self.check_now_button.configure(state='normal')
        self.update_status.set(t('update.button_hint', version=result.latest) if result.status == 'newer' else
                               t('update.up_to_date', version=current) if result.status == 'current' else
                               t('update.unsupported') if result.status == 'unsupported' else
                               t('update.unreachable'))

    def close(self):
        self.app.credits_seen.set(True)
        self.app._save_credits_preference()
        self.app.about_window = None
        self.destroy()


def read_document(path: Path):
    try:
        return path.read_text(encoding='utf-8-sig')
    except (OSError,UnicodeError):
        return t('about.document_unavailable', name=path.name)


class UpdateDialog(tk.Toplevel):
    """Asks before opening the release page; choice is 'open', 'skip' or None (Later)."""

    def __init__(self, master, latest, current, *, scale):
        super().__init__(master)
        self.choice = None
        dp = scale
        self.withdraw()  # shown once laid out and centred
        self.title(t('update.title'))
        self.resizable(False, False)
        self.configure(bg=ttk.Style(self).lookup('TFrame', 'background') or None)
        if master.winfo_viewable():
            self.transient(master)
        body = ttk.Frame(self, padding=dp(18))
        body.grid(sticky='nsew')
        ttk.Label(body, text=t('update.title'), wraplength=dp(420),
                  font=('Segoe UI', 11, 'bold')).grid(row=0, column=0, sticky='w')
        ttk.Label(body, text=t('update.prompt', latest=latest, current=current),
                  wraplength=dp(420)).grid(row=1, column=0, sticky='w', pady=(dp(6), 0))
        buttons = ttk.Frame(body)
        buttons.grid(row=2, column=0, sticky='e', pady=(dp(16), 0))
        self.later_button = ttk.Button(buttons, text=t('update.later'), command=self.destroy,
                                       padding=(dp(12), dp(6)), cursor='hand2')
        self.later_button.grid(row=0, column=0, padx=(0, dp(8)))
        self.skip_button = ttk.Button(buttons, text=t('update.skip'), command=lambda: self._choose('skip'),
                                      padding=(dp(12), dp(6)), cursor='hand2')
        self.skip_button.grid(row=0, column=1, padx=(0, dp(8)))
        self.open_button = ttk.Button(buttons, text=t('update.open'), command=lambda: self._choose('open'),
                                      style='Accent.TButton', padding=(dp(12), dp(6)), cursor='hand2',
                                      default='active')
        self.open_button.grid(row=0, column=2)
        self.bind('<Return>', self._on_return)
        self.bind('<KP_Enter>', self._on_return)
        self.bind('<Escape>', lambda _event: self.destroy())
        self.protocol('WM_DELETE_WINDOW', self.destroy)
        self.update_idletasks()
        if master.winfo_viewable():
            x = master.winfo_rootx() + (master.winfo_width() - self.winfo_reqwidth()) // 2
            y = master.winfo_rooty() + (master.winfo_height() - self.winfo_reqheight()) // 3
        else:
            x = (self.winfo_screenwidth() - self.winfo_reqwidth()) // 2
            y = (self.winfo_screenheight() - self.winfo_reqheight()) // 3
        self.geometry(f'+{max(x, 0)}+{max(y, 0)}')
        self.deiconify()
        self.lift()
        try:
            if self.tk.call('tk', 'windowingsystem') == 'x11':
                self.wait_visibility()  # X11 maps windows asynchronously; a grab needs a viewable window
            self.grab_set()
        except tk.TclError:
            pass
        self.open_button.focus_set()

    def _choose(self, choice):
        self.choice = choice
        self.destroy()

    def _on_return(self, event):
        """Enter presses the focused button (Open release page has focus at first)."""
        if isinstance(event.widget, ttk.Button):
            event.widget.invoke()
        else:
            self.open_button.invoke()
