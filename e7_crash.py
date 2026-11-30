"""Unhandled exception hooks, anonymized crash logs, and non-recursive crash dialog."""
from __future__ import annotations

from pathlib import Path
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import uuid

from e7_i18n import t
from e7_report import MAX_CHARS, anonymize, build_crash_report
from e7_titlebar import use_dark_title_bar

# Extra crash logs written while a crash dialog is already open.
MAX_LOGS_WHILE_OPEN = 3


def is_control_exception(exc_type, exc_value):
    """True for KeyboardInterrupt and SystemExit, which must never be swallowed."""
    if isinstance(exc_value, (KeyboardInterrupt, SystemExit)):
        return True
    return isinstance(exc_type, type) and issubclass(exc_type, (KeyboardInterrupt, SystemExit))


def write_crash_log(text, folders, *, now=None):
    """Write anonymized crash text to the first writable folder; returns Path or None."""
    if isinstance(folders, (str, Path)):
        candidates = (Path(folders),)
    else:
        candidates = tuple(Path(folder) for folder in folders if folder is not None)
    stamp = time.strftime('%Y%m%d-%H%M%S', time.localtime(now)) if now is not None else time.strftime('%Y%m%d-%H%M%S')
    filename = f'crash-{stamp}-{uuid.uuid4().hex[:8]}.log'
    for folder in candidates:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / filename
            target.write_text(text, encoding='utf-8')
            return target
        except OSError:
            continue
    return None


class CrashDialog(tk.Toplevel):
    """Non-recursive unexpected-error dialog with one-click anonymized Copy report."""

    def __init__(self, master, report_text, log_path=None, *, scale=None, dark=False, on_close=None):
        super().__init__(master)
        self._report_text = report_text
        self._on_close = on_close
        self._closed = False
        dp = scale if scale is not None else (lambda value: max(1, round(value)))
        self.withdraw()
        self.title(t('crash.title'))
        self.resizable(True, True)
        bg, field, fg = ('#111827', '#1e293b', '#e2e8f0') if dark else ('#f3f5f8', '#ffffff', '#1e293b')
        self.configure(bg=bg)
        try:
            if master.winfo_viewable():
                self.transient(master)
        except tk.TclError:
            pass
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        body = ttk.Frame(self, padding=dp(18))
        body.grid(row=0, column=0, sticky='nsew')
        body.columnconfigure(0, weight=1)
        body.rowconfigure(2, weight=1)
        ttk.Label(body, text=t('crash.heading'), font=('Segoe UI', 12, 'bold')).grid(
            row=0, column=0, sticky='w')
        if log_path is not None:
            intro = t('crash.message', path=anonymize(str(log_path)))
        else:
            intro = t('crash.message_no_file')
        ttk.Label(body, text=intro, wraplength=dp(520), justify='left').grid(
            row=1, column=0, sticky='w', pady=(dp(6), dp(10)))
        preview_frame = ttk.Frame(body)
        preview_frame.grid(row=2, column=0, sticky='nsew')
        preview_frame.columnconfigure(0, weight=1)
        preview_frame.rowconfigure(0, weight=1)
        self.report_view = tk.Text(
            preview_frame, wrap='word', width=68, height=12,
            font=('Consolas', 10), bg=field, fg=fg, insertbackground=fg,
            selectbackground='#2563eb', selectforeground='#ffffff',
            relief='flat', borderwidth=1, padx=dp(8), pady=dp(8),
        )
        self.report_view.grid(row=0, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(preview_frame, command=self.report_view.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        self.report_view.configure(yscrollcommand=scroll.set)
        self.report_view.insert('1.0', report_text)
        self.report_view.configure(state='disabled')
        buttons = ttk.Frame(body)
        buttons.grid(row=3, column=0, sticky='e', pady=(dp(14), 0))
        self.copy_button = ttk.Button(
            buttons, text=t('diagnostics.copy_report'), command=self._copy_report,
            style='Accent.TButton', padding=(dp(12), dp(6)), cursor='hand2', default='active',
        )
        self.copy_button.grid(row=0, column=0, padx=(0, dp(8)))
        self.close_button = ttk.Button(
            buttons, text=t('common.close'), command=self.destroy,
            padding=(dp(12), dp(6)), cursor='hand2',
        )
        self.close_button.grid(row=0, column=1)
        self.bind('<Escape>', lambda _event: self.destroy())
        self.protocol('WM_DELETE_WINDOW', self.destroy)
        self.update_idletasks()
        try:
            if master.winfo_viewable():
                x = master.winfo_rootx() + (master.winfo_width() - self.winfo_reqwidth()) // 2
                y = master.winfo_rooty() + (master.winfo_height() - self.winfo_reqheight()) // 3
            else:
                x = (self.winfo_screenwidth() - self.winfo_reqwidth()) // 2
                y = (self.winfo_screenheight() - self.winfo_reqheight()) // 3
        except tk.TclError:
            x, y = 120, 120
        self.geometry(f'+{max(x, 0)}+{max(y, 0)}')
        self.deiconify()
        use_dark_title_bar(self, dark)
        self.lift()
        self.copy_button.focus_set()

    def _copy_report(self):
        try:
            self.clipboard_clear()
            self.clipboard_append(self._report_text)
            self.copy_button.configure(text=t('diagnostics.report_copied'))
            self.after(2500, lambda: self.winfo_exists() and self.copy_button.configure(text=t('diagnostics.copy_report')))
        except tk.TclError:
            pass

    def destroy(self):
        if not self._closed:
            self._closed = True
            if self._on_close is not None:
                try:
                    self._on_close()
                except Exception:
                    pass
        try:
            super().destroy()
        except tk.TclError:
            pass


class CrashHandler:
    """Coordinates sys, threading, and Tk exception hooks with single-dialog suppression."""

    def __init__(self, *, version='unknown', logs_folders=None, app=None,
                 on_fatal_cleanup=None, dialog_factory=None, main_thread_id=None):
        self.version = version
        self.logs_folders = logs_folders
        self.app = app
        self.on_fatal_cleanup = on_fatal_cleanup
        self.dialog_factory = dialog_factory
        self._main_thread_id = threading.get_ident() if main_thread_id is None else main_thread_id
        self._lock = threading.Lock()
        self._dialog_open = False
        self._logs_while_open = 0
        self._local = threading.local()
        self._installed = False
        self._prev_sys_hook = None
        self._prev_thread_hook = None
        self.last_log_path = None
        self.last_report = ''

    def attach_app(self, app):
        self.app = app

    def install(self):
        if self._installed:
            return
        self._prev_sys_hook = sys.excepthook
        self._prev_thread_hook = getattr(threading, 'excepthook', None)
        sys.excepthook = self._sys_excepthook
        if hasattr(threading, 'excepthook'):
            threading.excepthook = self._threading_excepthook
        self._installed = True

    def uninstall(self):
        if not self._installed:
            return
        if sys.excepthook == self._sys_excepthook and self._prev_sys_hook is not None:
            sys.excepthook = self._prev_sys_hook
        if (hasattr(threading, 'excepthook')
                and threading.excepthook == self._threading_excepthook
                and self._prev_thread_hook is not None):
            threading.excepthook = self._prev_thread_hook
        self._installed = False

    def _sys_excepthook(self, exc_type, exc_value, exc_tb):
        if is_control_exception(exc_type, exc_value):
            if self._prev_sys_hook is not None:
                self._prev_sys_hook(exc_type, exc_value, exc_tb)
            else:
                sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        self.handle_exception(exc_type, exc_value, exc_tb, context='Unhandled exception', fatal=True)

    def _threading_excepthook(self, args):
        if is_control_exception(args.exc_type, args.exc_value):
            if self._prev_thread_hook is not None:
                self._prev_thread_hook(args)
            return
        thread_name = getattr(getattr(args, 'thread', None), 'name', '') or 'worker'
        self.handle_exception(
            args.exc_type, args.exc_value, args.exc_traceback,
            context=f'Thread {thread_name}', fatal=False, from_thread=True,
        )

    def handle_tk_exception(self, exc_type, exc_value, exc_tb):
        if is_control_exception(exc_type, exc_value):
            if exc_value is not None:
                raise exc_value.with_traceback(exc_tb)
            raise exc_type
        return self.handle_exception(exc_type, exc_value, exc_tb, context='Tk callback', fatal=False)

    def _candidate_folders(self):
        source = self.logs_folders
        if callable(source):
            try:
                source = source()
            except Exception:
                source = ()
        if isinstance(source, (str, Path)):
            return (Path(source),)
        return tuple(Path(folder) for folder in (source or ()) if folder is not None)

    def _app_context(self):
        app = self.app
        if app is None:
            return '', '', ''
        mode = state = log = ''
        # Tk variables are read only on the main thread: from a worker the call is
        # handed to the main thread and would hang if that thread is blocked.
        on_main = threading.get_ident() == self._main_thread_id
        try:
            mode = app.control_mode.get() if on_main and hasattr(app, 'control_mode') else ''
        except Exception:
            pass
        try:
            state = app.status.get() if on_main and hasattr(app, 'status') else ''
        except Exception:
            pass
        try:
            log = str(getattr(app, 'raw_output', '') or '')
        except Exception:
            pass
        return mode, state, log

    def handle_exception(self, exc_type, exc_value, exc_tb, *, context='Unhandled exception',
                         fatal=False, from_thread=False):
        if is_control_exception(exc_type, exc_value):
            return None
        if getattr(self._local, 'busy', False):
            return None
        with self._lock:
            # A handler failing on every Configure/Motion event must not write
            # hundreds of logs while the first report is still on screen.
            if self._dialog_open and not fatal:
                self._logs_while_open += 1
                if self._logs_while_open > MAX_LOGS_WHILE_OPEN:
                    return None
        self._local.busy = True
        try:
            if fatal and self.on_fatal_cleanup is not None:
                try:
                    self.on_fatal_cleanup()
                except Exception:
                    pass
            mode, state, log = self._app_context()
            full_log = build_crash_report(
                version=self.version, exc_type=exc_type, exc_value=exc_value, exc_tb=exc_tb,
                context=context, mode=mode, state=state, log=log, max_chars=None,
            )
            log_path = write_crash_log(full_log, self._candidate_folders())
            report = build_crash_report(
                version=self.version, exc_type=exc_type, exc_value=exc_value, exc_tb=exc_tb,
                context=context, mode=mode, state=state, log=log, log_file=log_path, max_chars=MAX_CHARS,
            )
            self.last_log_path = log_path
            self.last_report = report
            with self._lock:
                if self._dialog_open:
                    return log_path
                self._dialog_open = True
            if from_thread or threading.get_ident() != self._main_thread_id:
                scheduled = False
                if self.app is not None:
                    try:
                        self.app.after(0, lambda r=report, p=log_path: self._open_dialog(r, p, blocking=False))
                        scheduled = True
                    except (RuntimeError, tk.TclError, AttributeError):
                        scheduled = False
                if not scheduled:
                    self._release_dialog()
                return log_path
            self._open_dialog(report, log_path, blocking=fatal)
            return log_path
        finally:
            self._local.busy = False

    def _release_dialog(self):
        with self._lock:
            self._dialog_open = False
            self._logs_while_open = 0

    def _open_dialog(self, report, log_path, *, blocking=False):
        if self.dialog_factory is not None:
            try:
                self.dialog_factory(report, log_path, on_close=self._release_dialog, blocking=blocking)
            except Exception:
                self._release_dialog()
            return
        temp_root = None
        master = None
        scale = None
        dark = False
        try:
            if self.app is not None and hasattr(self.app, 'winfo_exists') and self.app.winfo_exists():
                master = self.app
                scale = getattr(self.app, '_dp', None)
                dark = bool(self.app.dark_mode.get()) if hasattr(self.app, 'dark_mode') else False
            else:
                temp_root = tk.Tk()
                temp_root.withdraw()
                master = temp_root
            dialog = CrashDialog(
                master, report, log_path, scale=scale, dark=dark, on_close=self._release_dialog,
            )
            if blocking:
                try:
                    master.wait_window(dialog)
                finally:
                    self._release_dialog()
                    if temp_root is not None:
                        try:
                            temp_root.destroy()
                        except tk.TclError:
                            pass
            elif temp_root is not None:
                dialog.wait_window()
                self._release_dialog()
                try:
                    temp_root.destroy()
                except tk.TclError:
                    pass
        except Exception:
            self._release_dialog()
            if temp_root is not None:
                try:
                    temp_root.destroy()
                except tk.TclError:
                    pass
            try:
                summary = (t('crash.message', path=anonymize(str(log_path)))
                           if log_path is not None else t('crash.message_no_file'))
                messagebox.showerror(t('crash.title'), summary)
            except Exception:
                pass
