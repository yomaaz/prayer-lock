"""Prayer Lock for Windows.

Plays the adhan, locks every screen before iqamah until you confirm you
prayed (or have an emergency/excuse), asks about missed prayers after the PC
wakes up, and lives in the system tray with today's times and your streak.

Prayer-time maths, history and stats are shared with the Linux version
(prayer_lock.py); this file only contains the Windows desktop parts.
"""
import ctypes
import ctypes.wintypes as wt
import datetime as dt
import json
import os
import queue
import sys
import threading
import urllib.parse
import urllib.request

import tkinter as tk
from tkinter import ttk, messagebox

HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, HERE)
import prayer_lock as core  # noqa: E402  (shared maths / history / stats)

APP_NAME = "PrayerLock"
DATA = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)


def use_data_dir(path):
    """Point the shared core at our data folder."""
    global DATA
    DATA = path
    core.APP_DIR = path
    core.STATE_DIR = path
    core.STATE_FILE = os.path.join(path, "state.json")
    core.LOG_FILE = os.path.join(path, "history.csv")
    core.PANEL_FILE = os.path.join(path, "today.json")
    os.makedirs(os.path.join(path, "audio"), exist_ok=True)


use_data_dir(DATA)

DEFAULT_CONFIG = {
    "city": "", "latitude": 0.0, "longitude": 0.0,
    "method": "Muslim World League", "asr_method": "Standard",
    "minute_adjust": {"Fajr": 0, "Dhuhr": 0, "Asr": 0, "Maghrib": 0, "Isha": 0},
    "iqamah_minutes": {"Fajr": 25, "Dhuhr": 20, "Asr": 20, "Maghrib": 10, "Isha": 20},
    "warn_minutes_before_iqamah": 2,
    "lock_minutes_before_iqamah": 5,
    "prayed_button_minutes_after_iqamah": 5,
    "emergency_reminder_minutes": 30,
    "play_adhan": True,
    "force_system_volume": True,
    "adhan_system_volume": 1.0,
    "lock_enabled": True,
    "lock_transparency": 0,
}

# Masjid al-Haram recordings; start offset (ms) skips the silence before the voice
ADHAN = {
    "regular": ("https://archive.org/download/AlharamAlmakki_20150622_1657/AdhanAlmaghrip5-9-1436.mp3", 2650),
    "fajr": ("https://archive.org/download/AdhanAlharamAlmakki/adhanalfajr22101435.mp3", 1050),
}

COUNTRY_METHOD = {
    **dict.fromkeys(["SA", "YE", "OM", "BH"], "Umm al-Qura"),
    **dict.fromkeys(["US", "CA"], "ISNA"),
    **dict.fromkeys(["EG", "SD", "LY", "SY", "LB", "JO", "IQ", "PS"], "Egypt"),
    **dict.fromkeys(["PK", "IN", "BD", "AF", "LK", "NP"], "Karachi"),
    "AE": "Dubai", "KW": "Kuwait", "QA": "Qatar", "TR": "Turkey", "FR": "France (UOIF)", "RU": "Russia",
    **dict.fromkeys(["SG", "MY", "ID", "BN"], "Singapore"),
}

BG, FG, GOLD, MUTED, GREEN, RED = "#0b231d", "#ffffff", "#e8d9a8", "#b9c9c3", "#1f8a5b", "#a8473f"

# ---------------------------------------------------------------- Win32 helpers
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
winmm = ctypes.WinDLL("winmm")

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_int, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.c_void_p, MONITORENUMPROC, wt.LPARAM]
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.restype = wt.HWND
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.GetForegroundWindow.restype = wt.HWND
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE
kernel32.GetModuleHandleW.restype = wt.HMODULE
winmm.mciSendStringW.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.UINT, wt.HANDLE]
winmm.mciGetErrorStringW.argtypes = [wt.DWORD, wt.LPWSTR, wt.UINT]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


def dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def monitors():
    """[(x, y, w, h)] for every monitor, primary first."""
    out = []

    def cb(_h, _hdc, rect, _lp):
        r = rect.contents
        out.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return 1

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    out.sort(key=lambda m: (m[0] != 0 or m[1] != 0))  # the primary monitor starts at 0,0
    return out or [(0, 0, 1280, 720)]


def hwnd_of(win):
    return user32.GetAncestor(win.winfo_id(), 2)  # GA_ROOT


def force_foreground(win):
    try:
        hwnd = hwnd_of(win)
        user32.keybd_event(0x12, 0, 0, 0)  # tap Alt: lets us take focus
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(0x12, 0, 2, 0)
    except Exception:
        pass


class KeyBlocker:
    """Low-level keyboard hook that swallows Win, Alt+Tab, Alt+Esc, Alt+F4,
    Ctrl+Esc and Ctrl+Shift+Esc while the lock is up. (Ctrl+Alt+Del can't be
    blocked on Windows - by design.)"""

    def __init__(self):
        self.thread = None
        self.tid = None
        self.ok = False

    def _proc(self, code, wparam, lparam):
        if code == 0 and wparam in (0x100, 0x101, 0x104, 0x105):
            k = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            alt = bool(k.flags & 0x20)
            ctrl = bool(user32.GetAsyncKeyState(0x11) & 0x8000)
            vk = k.vkCode
            if vk in (0x5B, 0x5C):                       # Windows keys
                return 1
            if alt and vk in (0x09, 0x1B, 0x73):         # Alt+Tab / Alt+Esc / Alt+F4
                return 1
            if ctrl and vk == 0x1B:                      # Ctrl+Esc, Ctrl+Shift+Esc
                return 1
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _run(self, ready):
        self.tid = kernel32.GetCurrentThreadId()
        self._cb = HOOKPROC(self._proc)
        hook = user32.SetWindowsHookExW(13, self._cb, kernel32.GetModuleHandleW(None), 0)
        self.ok = bool(hook)
        ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if hook:
            user32.UnhookWindowsHookEx(hook)

    def start(self):
        if self.thread:
            return self.ok
        ready = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(ready,), daemon=True)
        self.thread.start()
        ready.wait(3)
        return self.ok

    def stop(self):
        if self.thread and self.tid:
            user32.PostThreadMessageW(self.tid, 0x0012, 0, 0)  # WM_QUIT
            self.thread.join(2)
        self.thread = None
        self.tid = None


# ---------------------------------------------------------------- audio
MCI_ERRORS = []


def mci(cmd):
    buf = ctypes.create_unicode_buffer(256)
    err = winmm.mciSendStringW(cmd, buf, 255, None)
    if err:
        msg = ctypes.create_unicode_buffer(256)
        winmm.mciGetErrorStringW(err, msg, 255)
        MCI_ERRORS.append(f"{cmd.split()[0]} -> {err}: {msg.value}")
        del MCI_ERRORS[:-10]
    return err, buf.value


class Volume:
    """System speaker volume via pycaw (optional - skipped if unavailable)."""

    def __init__(self):
        self.ep = None
        try:
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
            dev = AudioUtilities.GetSpeakers()
            ep = getattr(dev, "EndpointVolume", None)
            if ep is None:
                from comtypes import CLSCTX_ALL, cast, POINTER
                ep = cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None),
                          POINTER(IAudioEndpointVolume))
            self.ep = ep
        except Exception:
            self.ep = None

    def peak(self):
        """Current output level 0..1 (is anything making sound?)."""
        try:
            from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
            from comtypes import CLSCTX_ALL, cast, POINTER
            dev = AudioUtilities.GetSpeakers()
            raw = getattr(dev, "_dev", dev)
            m = cast(raw.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None), POINTER(IAudioMeterInformation))
            return max(m.GetPeakValue() for _ in range(3) if not threading.Event().wait(0.08))
        except Exception:
            return 0.0

    def get(self):
        if not self.ep:
            return None
        try:
            return self.ep.GetMasterVolumeLevelScalar(), bool(self.ep.GetMute())
        except Exception:
            return None

    def set(self, level, muted):
        if not self.ep:
            return
        try:
            self.ep.SetMute(1 if muted else 0, None)
            self.ep.SetMasterVolumeLevelScalar(float(level), None)
        except Exception:
            pass


class Player:
    """Plays the adhan with MCI; falls back to Windows Media Player if MCI can't."""

    def __init__(self):
        self.open = False
        self.wmp = None
        self.saved = None
        self.vol = None
        self.backend = None

    def _play_wmp(self, path, start_ms):
        try:
            import comtypes.client
            self.wmp = self.wmp or comtypes.client.CreateObject("WMPlayer.OCX")
            self.wmp.settings.volume = 100
            self.wmp.URL = path
            self.wmp.controls.play()
            self.wmp.controls.currentPosition = start_ms / 1000.0
            self.backend = "wmp"
            return True
        except Exception as e:
            MCI_ERRORS.append(f"wmp -> {e!r}")
            return False

    def play(self, prayer, cfg):
        self.stop()
        name = "fajr" if prayer == "Fajr" else "regular"
        path = os.path.join(DATA, "audio", f"adhan_{name}.mp3")
        if not os.path.exists(path):
            return False
        if cfg.get("force_system_volume", True):
            self.vol = self.vol or Volume()
            self.saved = self.vol.get()
            if self.saved:
                self.vol.set(max(self.saved[0], cfg.get("adhan_system_volume", 1.0)), False)
        self.open = False
        if mci(f'open "{path}" type mpegvideo alias adhan')[0] == 0:
            mci("set adhan time format milliseconds")
            mci("setaudio adhan volume to 1000")
            self.open = mci(f"play adhan from {ADHAN[name][1]}")[0] == 0
            self.backend = "mci" if self.open else None
            if not self.open:
                mci("close adhan")
        if not self.open:
            self.open = self._play_wmp(path, ADHAN[name][1])
        if not self.open and self.saved and self.vol:
            self.vol.set(*self.saved)
            self.saved = None
        return self.open

    def playing(self):
        if not self.open:
            return False
        if self.backend == "wmp":
            try:
                return self.wmp.playState in (3, 6, 9)  # playing / buffering / transitioning
            except Exception:
                return False
        return mci("status adhan mode")[1] == "playing"

    def stop(self):
        if self.open:
            if self.backend == "wmp":
                try:
                    self.wmp.controls.stop()
                except Exception:
                    pass
            else:
                mci("stop adhan")
                mci("close adhan")
        self.open = False
        self.backend = None
        if self.saved and self.vol:
            self.vol.set(*self.saved)
        self.saved = None


SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow",
                "ApplicationManager_ImmersiveShellWindow", "TopLevelWindowForOverflowXamlIsland"}


def close_all_apps(only_pids=None):
    """Politely close every other app window (sends WM_CLOSE, like clicking X).
    only_pids limits it to those processes (used by the self-test)."""
    me = os.getpid()
    targets = []

    def cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):    # GW_OWNER: skip owned popups
            return True
        if user32.GetWindowTextLengthW(hwnd) == 0:
            return True
        if user32.GetWindowLongW(hwnd, -20) & 0x80:                        # WS_EX_TOOLWINDOW
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == me or (only_pids is not None and pid.value not in only_pids):
            return True
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if cls.value in SKIP_CLASSES:
            return True
        cloaked = ctypes.c_int(0)
        try:
            ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)  # hidden UWP shells
        except Exception:
            pass
        if not cloaked.value:
            targets.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    for hwnd in targets:
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    return len(targets)


SAVED_AUDIO = lambda: os.path.join(DATA, "saved_audio.json")  # noqa: E731


def quiet_for_lock(vol):
    """Pause whatever is playing (media key) and mute until unlock."""
    if vol.peak() > 0.01:
        user32.keybd_event(0xB3, 0, 0, 0)   # VK_MEDIA_PLAY_PAUSE
        user32.keybd_event(0xB3, 0, 2, 0)
    saved = vol.get()
    if saved and not os.path.exists(SAVED_AUDIO()):
        with open(SAVED_AUDIO(), "w") as f:
            json.dump(saved, f)
        vol.set(saved[0], True)


def restore_audio(vol):
    try:
        with open(SAVED_AUDIO()) as f:
            level, muted = json.load(f)
        vol.set(level, muted)
        os.remove(SAVED_AUDIO())
    except FileNotFoundError:
        pass
    except Exception:
        try:
            os.remove(SAVED_AUDIO())
        except Exception:
            pass


def download_audio():
    for name, (url, _) in ADHAN.items():
        path = os.path.join(DATA, "audio", f"adhan_{name}.mp3")
        if os.path.exists(path) and os.path.getsize(path) > 100_000:
            continue
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "PrayerLock"})
            with urllib.request.urlopen(req, timeout=60) as r, open(path + ".part", "wb") as f:
                f.write(r.read())
            os.replace(path + ".part", path)
        except Exception:
            pass


# ---------------------------------------------------------------- config / autostart
def config_path():
    return os.path.join(DATA, "config.json")


def load_cfg():
    try:
        with open(config_path(), encoding="utf-8") as f:
            c = json.load(f)
        return {**DEFAULT_CONFIG, **c}
    except Exception:
        return None


def save_cfg(c):
    with open(config_path(), "w", encoding="utf-8") as f:
        json.dump(c, f, indent=2, ensure_ascii=False)


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def launch_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pyw}" "{os.path.abspath(__file__)}"'


def set_autostart(on):
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass


def get_autostart():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def geocode(q):
    url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
        {"name": q, "count": 8, "language": "en"})
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "PrayerLock"}), timeout=15) as r:
        res = json.load(r).get("results") or []
    return [{"lat": x["latitude"], "lon": x["longitude"], "cc": x.get("country_code", ""),
             "name": ", ".join(v for v in (x["name"], x.get("admin1", ""), x.get("country", "")) if v)}
            for x in res]


# ---------------------------------------------------------------- UI pieces
def fmt(t):
    return t.strftime("%I:%M %p").lstrip("0")


def label(parent, text, size, color=FG, bold=False, italic=False, wrap=0):
    style = (" bold" if bold else "") + (" italic" if italic else "")
    return tk.Label(parent, text=text, bg=BG, fg=color, font=f"{{Segoe UI}} {size}{style}",
                    wraplength=wrap or 0, justify="center")


class FlatButton(tk.Label):
    """Coloured button (native Windows buttons ignore background colours)."""

    def __init__(self, parent, text, command, bg, fg, font, padx=20, pady=8, border=None,
                 disabled_bg=None, hover_bg=None):
        super().__init__(parent, text=text, bg=bg, fg=fg, font=font, padx=padx, pady=pady, cursor="hand2",
                         highlightthickness=1 if border else 0,
                         highlightbackground=border or bg, highlightcolor=border or bg)
        self.command, self.enabled = command, True
        self._bg, self._fg = bg, fg
        self._disabled_bg, self._hover_bg = disabled_bg or bg, hover_bg or bg
        self.bind("<Button-1>", lambda e: self.enabled and self.command())
        self.bind("<Enter>", lambda e: self.enabled and self.config(bg=self._hover_bg))
        self.bind("<Leave>", lambda e: self.enabled and self.config(bg=self._bg))

    def set_enabled(self, on):
        if on == self.enabled:
            return
        self.enabled = on
        self.config(bg=self._bg if on else self._disabled_bg, fg=self._fg if on else "#7d8f89",
                    cursor="hand2" if on else "arrow")


class LockScreen:
    """Full-screen lock on every monitor; buttons on the primary one."""

    def __init__(self, app, prayer, delay_seconds, on_done, iqamah=None, missed_adhan=None):
        self.app, self.on_done, self.finished = app, on_done, False
        self.unlock_at = dt.datetime.now() + dt.timedelta(seconds=max(0, delay_seconds))
        mons = monitors()
        self.windows = []
        for i, (x, y, w, h) in enumerate(mons):
            win = tk.Toplevel(app.root, bg=BG)
            win.overrideredirect(True)
            win.geometry(f"{w}x{h}{x:+d}{y:+d}")
            win.attributes("-topmost", True)
            win.protocol("WM_DELETE_WINDOW", lambda: None)
            self.windows.append(win)
            if i:
                box = tk.Frame(win, bg=BG)
                box.place(relx=.5, rely=.5, anchor="center")
                label(box, f"صلاة {core.ARABIC.get(prayer, '')}", 40, GOLD, bold=True).pack()
                label(box, f"It's time for {prayer}", 26, bold=True).pack(pady=(16, 0))
        t = max(0, min(80, int((app.cfg or {}).get("lock_transparency", 0) or 0)))
        if t:
            for w in self.windows:
                w.attributes("-alpha", 1 - t / 100)  # see what you left the PC on
        self.main = self.windows[0]
        wrap = int(mons[0][2] * 0.7)

        self.page_main = tk.Frame(self.main, bg=BG)
        self.page_main.place(relx=.5, rely=.5, anchor="center")
        label(self.page_main, f"صلاة {core.ARABIC.get(prayer, '')}", 44, GOLD, bold=True).pack()
        title = (f"Did you pray {prayer}?" if missed_adhan else
                 f"It's time for {prayer} — Iqamah at {fmt(iqamah)}" if iqamah else f"It's time for {prayer}")
        label(self.page_main, title, 28, bold=True).pack(pady=(6, 0))
        sub = (f"Your PC was asleep/off when {prayer} came in at {fmt(missed_adhan)}. "
               "If you haven't prayed yet, go pray now, then confirm." if missed_adhan else
               "Get up, make wudu and pray. The PC will unlock after you confirm.")
        label(self.page_main, sub, 14, MUTED, wrap=wrap).pack(pady=(12, 0))
        self.clock = label(self.page_main, "", 15, GOLD)
        self.clock.pack(pady=(10, 0))
        label(self.page_main, "“Indeed, prayer has been decreed upon the believers a decree of specified times.”"
              " — An-Nisa 4:103", 12, "#8fb3a7", italic=True, wrap=wrap).pack(pady=(10, 26))
        self.prayed = FlatButton(self.page_main, "I prayed", lambda: self.finish("prayed"), GREEN, FG,
                                 "{Segoe UI} 18 bold", padx=40, pady=12, disabled_bg="#2b3d37", hover_bg="#26a56d")
        self.prayed.pack()
        FlatButton(self.page_main, "I have an emergency / excuse", self.show_emergency, BG, "#e7a6a0",
                   "{Segoe UI} 12", padx=22, pady=8, border="#7a3f3a", hover_bg="#13302a").pack(pady=(14, 0))
        FlatButton(self.page_main, "Close all apps", self.close_apps, BG, MUTED, "{Segoe UI} 11",
                   padx=18, pady=6, border="#3e5a51", hover_bg="#13302a").pack(pady=(10, 0))
        self.close_status = label(self.page_main, "", 11, MUTED)
        self.close_status.pack(pady=(6, 0))

        self.page_emerg = tk.Frame(self.main, bg=BG)
        label(self.page_emerg, "Emergency / Excuse", 28, bold=True).pack()
        label(self.page_emerg, "Allah knows what is in your heart. What is the reason? (optional)", 14, MUTED
              ).pack(pady=(12, 10))
        self.reason = tk.Entry(self.page_emerg, font="{Segoe UI} 14", width=44, relief="flat")
        self.reason.pack(ipady=6)
        label(self.page_emerg, "Don't forget to pray as soon as you are able — you'll get a reminder.", 13, MUTED
              ).pack(pady=(12, 16))
        row = tk.Frame(self.page_emerg, bg=BG)
        row.pack()
        FlatButton(row, "Back", self.show_main, BG, MUTED, "{Segoe UI} 12", padx=24, pady=8,
                   border="#3e5a51", hover_bg="#13302a").pack(side="left", padx=8)
        FlatButton(row, "Confirm emergency / excuse", lambda: self.finish("emergency", self.reason.get()), RED, FG,
                   "{Segoe UI} 13", padx=24, pady=9, hover_bg="#bf544b").pack(side="left", padx=8)

        self.tick()

    def close_apps(self):
        n = close_all_apps()
        self.close_status.config(text=f"Closed {n} window{'' if n == 1 else 's'}. Apps with unsaved work may ask "
                                      "you after you unlock." if n else "No open apps to close.")

    def show_emergency(self):
        self.page_main.place_forget()
        self.page_emerg.place(relx=.5, rely=.5, anchor="center")
        self.reason.focus_force()

    def show_main(self):
        self.page_emerg.place_forget()
        self.page_main.place(relx=.5, rely=.5, anchor="center")

    def tick(self):
        if self.finished:
            return
        now = dt.datetime.now()
        left = int((self.unlock_at - now).total_seconds())
        if left > 0:
            self.clock.config(text=f"{fmt(now)}   ·   button unlocks in {left // 60}:{left % 60:02d}")
            self.prayed.set_enabled(False)
        else:
            self.clock.config(text=fmt(now))
            self.prayed.set_enabled(True)
        for w in self.windows:
            w.attributes("-topmost", True)
            w.lift()
        if user32.GetForegroundWindow() not in [hwnd_of(w) for w in self.windows]:
            force_foreground(self.main)
        self.app.root.after(700, self.tick)

    def finish(self, result, text=""):
        if self.finished:
            return
        self.finished = True
        for w in self.windows:
            w.destroy()
        self.on_done(result, text)


class AdhanPopup:
    """Small always-on-top card in the corner with a Stop Adhan button."""

    def __init__(self, app, title, body, watch=True):
        self.app = app
        x, y, w, h = monitors()[0]
        self.win = tk.Toplevel(app.root, bg="#12302a")
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        pw, ph = 380, 150
        self.win.geometry(f"{pw}x{ph}{x + w - pw - 24:+d}{y + h - ph - 70:+d}")
        tk.Label(self.win, text=title, bg="#12302a", fg=GOLD, font="{Segoe UI} 14 bold").pack(pady=(14, 2))
        tk.Label(self.win, text=body, bg="#12302a", fg=MUTED, font="{Segoe UI} 10", wraplength=pw - 30).pack()
        FlatButton(self.win, "Stop Adhan", self.stop, RED, FG, "{Segoe UI} 11 bold", padx=18, pady=5,
                   hover_bg="#bf544b").pack(pady=12)
        if watch:
            self.poll()

    def stop(self):
        self.app.player.stop()
        self.close()

    def close(self):
        if self.win:
            self.win.destroy()
            self.win = None

    def poll(self):
        if not self.win:
            return
        if not self.app.player.playing():
            self.app.player.stop()   # restores the volume
            self.close()
            return
        self.app.root.after(1000, self.poll)


class SetupWindow:
    """City / method / iqamah settings. Shown on first run and from the tray."""

    def __init__(self, app, first_run=False, on_saved=None):
        self.app, self.on_saved, self.first_run = app, on_saved, first_run
        c = load_cfg() or dict(DEFAULT_CONFIG)
        self.cfg, self.results, self.picked = c, [], None
        w = self.win = tk.Toplevel(app.root)
        w.title("Prayer Lock — Settings")
        w.resizable(False, False)
        w.attributes("-topmost", True)
        pad = {"padx": 14, "pady": 4}
        f = ttk.Frame(w, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="🕌 Prayer Lock", font="{Segoe UI} 16 bold").grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(f, text="1. Your city").grid(row=1, column=0, sticky="w", pady=(12, 2))
        self.q = ttk.Entry(f, width=34)
        self.q.grid(row=2, column=0, columnspan=3, sticky="we")
        self.q.insert(0, c.get("city", "").split(",")[0])
        self.q.bind("<Return>", lambda e: self.search())
        ttk.Button(f, text="Search", command=self.search).grid(row=2, column=3, sticky="e", padx=(6, 0))
        self.lb = tk.Listbox(f, height=5, width=56, exportselection=False)
        self.lb.grid(row=3, column=0, columnspan=4, sticky="we", pady=4)
        self.lb.bind("<<ListboxSelect>>", self.pick)
        self.place_lbl = ttk.Label(f, text=f"Current: {c['city']}" if c.get("city") else "Search for your city above.",
                                   foreground="#555")
        self.place_lbl.grid(row=4, column=0, columnspan=4, sticky="w")

        ttk.Label(f, text="2. Calculation method").grid(row=5, column=0, sticky="w", pady=(12, 2))
        self.method = ttk.Combobox(f, values=list(core.METHODS), state="readonly", width=30)
        self.method.set(c.get("method", "Muslim World League"))
        self.method.grid(row=6, column=0, columnspan=4, sticky="w")

        ttk.Label(f, text="3. Asr").grid(row=7, column=0, sticky="w", pady=(12, 2))
        self.asr = tk.StringVar(value=c.get("asr_method", "Standard"))
        ttk.Radiobutton(f, text="Standard (Shafi'i, Maliki, Hanbali)", variable=self.asr, value="Standard"
                        ).grid(row=8, column=0, columnspan=2, sticky="w")
        ttk.Radiobutton(f, text="Hanafi", variable=self.asr, value="Hanafi").grid(row=8, column=2, sticky="w")

        ttk.Label(f, text="4. Minutes between adhan and iqamah").grid(row=9, column=0, sticky="w", pady=(12, 2))
        grid = ttk.Frame(f)
        grid.grid(row=10, column=0, columnspan=4, sticky="w")
        self.iq = {}
        for i, p in enumerate(core.PRAYERS):
            ttk.Label(grid, text=p).grid(row=0, column=i, padx=4)
            sb = ttk.Spinbox(grid, from_=0, to=90, width=5)
            sb.set(c["iqamah_minutes"].get(p, 20))
            sb.grid(row=1, column=i, padx=4)
            self.iq[p] = sb

        ttk.Label(f, text="5. Lock screen see-through").grid(row=13, column=0, sticky="w", pady=(12, 2))
        self.trans = tk.IntVar(value=int(c.get("lock_transparency", 0) or 0))
        self.trans_lbl = ttk.Label(f, width=22)
        ttk.Scale(f, from_=0, to=80, variable=self.trans, length=220,
                  command=lambda v: self._trans_text()).grid(row=14, column=0, columnspan=3, sticky="w")
        self.trans_lbl.grid(row=14, column=3, sticky="w")
        self._trans_text()

        self.auto = tk.BooleanVar(value=get_autostart() or first_run)
        ttk.Checkbutton(f, text="Start Prayer Lock when Windows starts", variable=self.auto
                        ).grid(row=15, column=0, columnspan=4, sticky="w", pady=(14, 0))
        ttk.Button(f, text="Save", command=self.save).grid(row=16, column=3, sticky="e", pady=(14, 0))
        if not first_run:
            w.protocol("WM_DELETE_WINDOW", w.destroy)
        else:
            w.protocol("WM_DELETE_WINDOW", self.cancel_first_run)
        self.q.focus_force()

    def _trans_text(self):
        v = int(float(self.trans.get()))
        self.trans_lbl.config(text="Solid" if v == 0 else f"{v}% see-through")

    def cancel_first_run(self):
        if messagebox.askyesno("Prayer Lock", "Quit setup? Prayer Lock needs your city to work.", parent=self.win):
            self.app.quit()

    def search(self):
        q = self.q.get().strip()
        if not q:
            return
        try:
            self.results = geocode(q)
        except Exception:
            messagebox.showerror("Prayer Lock", "Couldn't reach the city search. Check your internet.", parent=self.win)
            return
        self.lb.delete(0, "end")
        for r in self.results:
            self.lb.insert("end", r["name"])
        if not self.results:
            self.lb.insert("end", "No matches — try another spelling")
        else:
            self.lb.selection_set(0)
            self.pick()

    def pick(self, *_):
        sel = self.lb.curselection()
        if not sel or sel[0] >= len(self.results):
            return
        self.picked = self.results[sel[0]]
        self.place_lbl.config(text=f"Selected: {self.picked['name']}")
        suggested = COUNTRY_METHOD.get(self.picked["cc"].upper(), "Muslim World League")
        self.method.set(suggested)

    def save(self):
        c = self.cfg
        if self.picked:
            c.update(city=self.picked["name"], latitude=self.picked["lat"], longitude=self.picked["lon"])
        if not c.get("city"):
            messagebox.showwarning("Prayer Lock", "Please search for and pick your city first.", parent=self.win)
            return
        c["method"] = self.method.get()
        c["asr_method"] = self.asr.get()
        c["lock_transparency"] = int(float(self.trans.get()))
        try:
            c["iqamah_minutes"] = {p: int(sb.get()) for p, sb in self.iq.items()}
        except ValueError:
            messagebox.showwarning("Prayer Lock", "Iqamah minutes must be numbers.", parent=self.win)
            return
        save_cfg(c)
        try:
            set_autostart(self.auto.get())
        except Exception:
            pass
        self.win.destroy()
        if self.on_saved:
            self.on_saved()


# ---------------------------------------------------------------- tray
def make_icon_image(size=64):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, size - 2, size - 2), fill=(31, 138, 91, 255))
    d.ellipse((14, 12, size - 14, size - 12), fill=(255, 255, 255, 255))
    d.ellipse((22, 9, size - 7, size - 15), fill=(31, 138, 91, 255))
    return img


class Tray:
    def __init__(self, app):
        import pystray
        self.app = app
        M = pystray.MenuItem
        send = app.events.put
        times = [M(lambda i, n=n: self.app.time_line(n), None, enabled=False) for n in range(5)]
        stats = [M(lambda i, n=n: self.app.stats_line(n), None, enabled=False,
                   visible=lambda i, n=n: bool(self.app.stats_line(n))) for n in range(6)]
        self.icon = pystray.Icon(APP_NAME, make_icon_image(), "Prayer Lock", pystray.Menu(
            M("Play Adhan", lambda: send(("play",))),
            M("Stop Adhan", lambda: send(("stop",))),
            pystray.Menu.SEPARATOR, *times,
            pystray.Menu.SEPARATOR, *stats,
            pystray.Menu.SEPARATOR,
            M("Settings…", lambda: send(("settings",))),
            M("Reopen last prayer screen", lambda: send(("redo",))),
            M("Test the lock screen", lambda: send(("test",))),
            M("Prayer history", lambda: send(("history",))),
        ))

    def start(self):
        self.icon.run_detached()

    def update(self, title):
        try:
            self.icon.title = title[:120]
            self.icon.update_menu()
        except Exception:
            pass

    def notify(self, title, body):
        try:
            self.icon.notify(body, title)
        except Exception:
            pass

    def stop(self):
        try:
            self.icon.stop()
        except Exception:
            pass


# ---------------------------------------------------------------- app
class App:
    ADHAN_GRACE = dt.timedelta(minutes=3)
    MISSED_WINDOW = dt.timedelta(hours=18)
    MISSED_AFTER = dt.timedelta(minutes=2)

    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()
        try:
            from PIL import ImageTk
            self._icon = ImageTk.PhotoImage(make_icon_image(64))
            self.root.iconphoto(True, self._icon)  # all our windows use the app icon
        except Exception:
            pass
        self.events = queue.Queue()
        self.player = Player()
        self.blocker = KeyBlocker()
        self.lock = None
        self.popup = None
        self.tray = None
        self.cfg = None
        self.state = None
        self._stats = {}
        self._times = []

    # --- helpers for the tray menu
    def time_line(self, n):
        return self._times[n] if n < len(self._times) else ""

    def stats_line(self, n):
        lines = self._stats.get("lines", [])
        return lines[n] if n < len(lines) else ""

    def notify(self, title, body):
        if self.tray:
            self.tray.notify(title, body)

    def quit(self):
        self.player.stop()
        self.blocker.stop()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    # --- startup
    def run(self):
        self.cfg = load_cfg()
        if not self.cfg or not self.cfg.get("city"):
            SetupWindow(self, first_run=True, on_saved=self.start)
        else:
            self.start()
        self.root.mainloop()

    def start(self):
        self.cfg = load_cfg()
        restore_audio(Volume())  # in case we were closed while locked
        threading.Thread(target=download_audio, daemon=True).start()
        self.state = core.load_state()
        if not os.path.exists(core.STATE_FILE):
            self.seed_first_run()
        self.tray = Tray(self)
        self.tray.start()
        self.check()
        self.pump()

    def seed_first_run(self):
        now = dt.datetime.now()
        for day in (now.date() - dt.timedelta(days=1), now.date()):
            for prayer, adhan, iqamah in core.schedule(day, self.cfg):
                lock_at = iqamah - dt.timedelta(minutes=self.cfg["lock_minutes_before_iqamah"])
                key = f"{day.isoformat()}-{prayer}"
                for suffix, t in (("-adhan", adhan), ("-warn", lock_at), ("-lock", lock_at)):
                    if t <= now:
                        self.state["done"].append(key + suffix)
        core.save_state(self.state)

    def done(self, key):
        return key in self.state["done"]

    def mark(self, key):
        self.state["done"].append(key)
        core.save_state(self.state)

    # --- event pump (tray menu clicks arrive from another thread)
    def pump(self):
        try:
            while True:
                ev = self.events.get_nowait()
                if ev[0] == "play":
                    self.play_adhan(self.current_prayer(), manual=True)
                elif ev[0] == "stop":
                    self.player.stop()
                    if self.popup:
                        self.popup.close()
                elif ev[0] == "settings":
                    SetupWindow(self, on_saved=self.reload)
                elif ev[0] == "redo" and self.lock is None:
                    self.redo_last()
                elif ev[0] == "test" and self.lock is None:
                    self.show_lock("Test", 10, "test", test=True)
                elif ev[0] == "history":
                    if os.path.exists(core.LOG_FILE):
                        os.startfile(core.LOG_FILE)
                    else:
                        self.notify("Prayer Lock", "No prayers recorded yet.")
        except queue.Empty:
            pass
        self.root.after(200, self.pump)

    def redo_last(self):
        """Re-open the most recently answered prayer (e.g. emergency pressed by mistake)."""
        now = dt.datetime.now()
        for day in (now.date(), now.date() - dt.timedelta(days=1)):
            for prayer, _, _ in reversed(core.schedule(day, self.cfg)):
                key = f"{day.isoformat()}-{prayer}"
                if key + "-lock" in self.state["done"]:
                    self.state["done"].remove(key + "-lock")
                    self.state.setdefault("reopen", []).append(key)
                    core.save_state(self.state)
                    self.check()
                    return
        self.notify("Prayer Lock", "No answered prayer to reopen.")

    def reload(self):
        self.cfg = load_cfg()
        self.check()
        self.notify("Prayer Lock", f"Settings saved — {self.cfg['city']}")

    def current_prayer(self):
        now = dt.datetime.now()
        passed = [p for p, a, _ in core.schedule(now.date(), self.cfg) if a <= now]
        return passed[-1] if passed else "Isha"

    def play_adhan(self, prayer, manual=False, body=None):
        if not self.player.play(prayer, self.cfg):
            if manual:
                self.notify("Prayer Lock", "The adhan audio is still downloading — try again in a minute.")
            return
        if self.popup:
            self.popup.close()
        self.popup = AdhanPopup(self, f"Adhan — {prayer} ({core.ARABIC[prayer]})", body or "")

    # --- the scheduler (every 10 s)
    def check(self):
        try:
            c = load_cfg()
            if c:
                self.cfg = c
        except Exception:
            pass
        now = dt.datetime.now()
        cfg = self.cfg
        for day in (now.date() - dt.timedelta(days=1), now.date()):
            for prayer, adhan, iqamah in core.schedule(day, cfg):
                key = f"{day.isoformat()}-{prayer}"
                lock_at = iqamah - dt.timedelta(minutes=cfg["lock_minutes_before_iqamah"])
                warn = lock_at - dt.timedelta(minutes=cfg["warn_minutes_before_iqamah"])
                unlock_at = iqamah + dt.timedelta(minutes=cfg["prayed_button_minutes_after_iqamah"])
                if adhan <= now and not self.done(key + "-adhan"):
                    self.mark(key + "-adhan")
                    if now - adhan < self.ADHAN_GRACE:
                        body = f"Iqamah at {fmt(iqamah)}. The PC will lock at {fmt(lock_at)}."
                        self.notify(f"Adhan — {prayer}", body)
                        if cfg.get("play_adhan", True):
                            self.play_adhan(prayer, body=body)
                if warn <= now < lock_at and not self.done(key + "-warn"):
                    self.mark(key + "-warn")
                    self.notify(f"PC locks for {prayer} in {cfg['warn_minutes_before_iqamah']} min",
                                "Save your work — the PC is about to lock.")
                if lock_at <= now and not self.done(key + "-lock") and self.lock is None:
                    if now - lock_at < self.MISSED_WINDOW and cfg.get("lock_enabled", True):
                        delay = max(0, int((unlock_at - now).total_seconds()))
                        reopened = key in self.state.get("reopen", [])
                        missed = adhan if now - lock_at > self.MISSED_AFTER and not reopened else None
                        self.show_lock(prayer, delay, key, iqamah, missed)
                    else:
                        self.mark(key + "-lock")
        self.refresh_tray(now)
        if getattr(self, "_check_job", None):
            self.root.after_cancel(self._check_job)
        self._check_job = self.root.after(10_000, self.check)

    def refresh_tray(self, now):
        today = core.schedule(now.date(), self.cfg) + core.schedule(now.date() + dt.timedelta(days=1), self.cfg)
        active = next(((p, a, i) for p, a, i in today if a <= now < i), None)
        nxt = next(((p, a, i) for p, a, i in today if a > now), None)

        def left(t):
            s = int((t - now).total_seconds())
            h, m = s // 3600, -(-(s % 3600) // 60)
            return f"{h}h {m}m" if h else f"{max(1, m)}m"

        if active:
            title = f"{active[0]} iqamah {fmt(active[2])} · {left(active[2])}"
        elif nxt:
            title = f"{nxt[0]} {fmt(nxt[1])} · {left(nxt[1])}"
        else:
            title = "Prayer Lock"
        hl = (active or nxt or (None,))[0]
        self._times = [f"{'●' if p == hl else '   '} {p:<8} {fmt(a):>8}   ·   iqamah {fmt(i)}"
                       for p, a, i in today[:5]]
        st = core.compute_stats()
        pct = lambda a, b: f"{100 * a // b}%" if b else "—"
        days = lambda n: f"{n} day{'' if n == 1 else 's'}"
        lines = [f"🔥 Streak: {days(st['streak'])}  ·  Best: {days(st['best_streak'])}",
                 f"Today: {st['today']['prayed']}/5 prayed",
                 f"Last 7 days: {st['week']['prayed']} prayed · {pct(st['week']['on_time'], st['week']['answered'])} on time"]
        pp = [(p, v) for p, v in st["per_prayer_30"].items() if v["answered"] >= 3 and v["on_time"] < v["answered"]]
        if pp:
            p, v = min(pp, key=lambda x: x[1]["on_time"] / x[1]["answered"])
            lines.append(f"Needs work: {p} ({pct(v['on_time'], v['answered'])} on time)")
        lines.append(f"Total prayed: {st['all_time_prayed']}")
        self._stats = {"lines": lines}
        if self.tray:
            self.tray.update(title)

    def show_lock(self, prayer, delay, key=None, iqamah=None, missed_adhan=None, test=False):
        self.player.stop()
        if self.popup:
            self.popup.close()
        self.blocker.start()
        self.vol = getattr(self, "vol", None) or Volume()
        quiet_for_lock(self.vol)

        def on_done(result, text):
            self.blocker.stop()
            restore_audio(self.vol)
            self.lock = None
            if test:
                return
            if key in self.state.get("reopen", []):
                self.state["reopen"].remove(key)
            self.mark(key + "-lock")
            core.log_event(prayer, result + ("-late" if missed_adhan else ""), text, day=key[:10])
            if result == "emergency":
                self.root.after(self.cfg["emergency_reminder_minutes"] * 60_000, lambda: self.notify(
                    f"Reminder: have you prayed {prayer} yet?", "Pray as soon as you are able, in sha Allah."))
            else:
                st = core.compute_stats()
                extra = f" Streak: {st['streak']} day(s)." if st["streak"] else ""
                self.notify("JazakAllahu khayran",
                            f"May Allah accept your {prayer} prayer. Today: {st['today']['prayed']}/5.{extra}")
            self.root.after(2000, self.check)

        self.lock = LockScreen(self, prayer, delay, on_done, iqamah, missed_adhan)


# ---------------------------------------------------------------- self-test (used by the GitHub build)
def selftest(out):
    """Exercise the real UI on a Windows machine and save screenshots."""
    from PIL import ImageGrab
    os.makedirs(out, exist_ok=True)
    use_data_dir(os.path.join(out, "data"))
    res = {"ok": False, "steps": {}}

    def step(name, value=True):
        res["steps"][name] = value

    try:
        cfg = dict(DEFAULT_CONFIG, city="Makkah", latitude=21.4225, longitude=39.8262, method="Umm al-Qura")
        save_cfg(cfg)
        times = core.prayer_times(dt.date(2026, 12, 7), load_cfg())
        step("times", {k: v.strftime("%H:%M") for k, v in times.items()})
        step("monitors", monitors())
        app = App()
        app.cfg = load_cfg()
        app.state = core.load_state()
        step("keyboard_hook", app.blocker.start())
        app.blocker.stop()
        step("volume_api", Volume().get() is not None)
        step("mci_ok", mci("open new type waveaudio alias t")[0] == 0 and mci("close t")[0] == 0)
        download_audio()
        step("audio_downloaded", {n: os.path.getsize(os.path.join(DATA, "audio", f"adhan_{n}.mp3"))
                                  for n in ADHAN if os.path.exists(os.path.join(DATA, "audio", f"adhan_{n}.mp3"))})
        step("mp3_opens", app.player.play("Dhuhr", dict(cfg, force_system_volume=False)))
        app.root.update()
        import time
        time.sleep(2)
        step("audio_backend", app.player.backend)
        step("mp3_playing_after_2s", app.player.playing())
        step("mci_errors", list(MCI_ERRORS))
        app.player.stop()
        had = get_autostart()
        set_autostart(True)
        step("autostart_set", get_autostart())
        if not had:
            set_autostart(False)
        app.seed_first_run()
        app.check()
        step("scheduler_check", bool(app._times) and len(app._stats.get("lines", [])) >= 3)
        step("fresh_install_no_lock", app.lock is None)
        v = Volume()
        before = v.get()
        quiet_for_lock(v)
        step("muted_during_lock", bool(v.get() and v.get()[1]))
        restore_audio(v)
        step("audio_restored", v.get() == before)
        import subprocess
        np = subprocess.Popen(["notepad.exe"])
        time.sleep(3)
        # only target notepad here - closing *everything* would close the build machine's own console
        pids = {np.pid} | {int(l.split('","')[1]) for l in subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq notepad.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True).stdout.splitlines() if l.startswith('"')}
        step("close_all_apps_count", close_all_apps(only_pids=pids))
        time.sleep(2)
        step("notepad_closed", "notepad.exe" not in subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq notepad.exe"], capture_output=True, text=True).stdout.lower())
        if app.lock:
            raise RuntimeError("fresh install opened a lock")
        app.root.after_cancel(app._check_job)

        def grab(name):
            app.root.update()
            ImageGrab.grab(all_screens=True).save(os.path.join(out, name))
            step("shot_" + name)

        seq = []
        now = dt.datetime.now()
        seq.append(lambda: app.show_lock("Asr", 569, "x", iqamah=now + dt.timedelta(minutes=5), test=True))
        seq.append(lambda: grab("lock.png"))
        seq.append(lambda: app.lock.show_emergency())
        seq.append(lambda: grab("emergency.png"))
        seq.append(lambda: app.lock.finish("prayed"))
        seq.append(lambda: app.show_lock("Dhuhr", 0, "x", iqamah=now, missed_adhan=now - dt.timedelta(hours=1),
                                         test=True))
        seq.append(lambda: grab("missed.png"))
        seq.append(lambda: app.lock.finish("prayed"))
        seq.append(lambda: subprocess.Popen(["notepad.exe"]))
        seq.append(lambda: (app.cfg.__setitem__("lock_transparency", 40),
                            app.show_lock("Asr", 569, "x", iqamah=now + dt.timedelta(minutes=5), test=True)))
        seq.append(lambda: grab("lock_see_through.png"))
        seq.append(lambda: (app.lock.finish("prayed"), app.cfg.__setitem__("lock_transparency", 0),
                            subprocess.run(["taskkill", "/IM", "notepad.exe", "/F"], capture_output=True)))
        seq.append(lambda: setattr(app, "popup", AdhanPopup(
            app, "Adhan — Asr (العصر)", "Iqamah at 3:38 PM. The PC will lock at 3:33 PM.", watch=False)))
        seq.append(lambda: grab("adhan_popup.png"))
        seq.append(lambda: app.popup.close())
        seq.append(lambda: SetupWindow(app))
        seq.append(lambda: grab("settings.png"))

        def tray_test():
            app.tray = Tray(app)
            app.tray.start()
            app.refresh_tray(dt.datetime.now())
            step("tray", True)
        seq.append(tray_test)
        seq.append(lambda: res.update(ok=True))

        def run(i=0):
            if i < len(seq):
                try:
                    seq[i]()
                except Exception as e:
                    step(f"error_step_{i}", repr(e))
                    res["ok"] = False
                    return finish()
                app.root.after(1500, lambda: run(i + 1))
            else:
                finish()

        def finish():
            with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as f:
                json.dump(res, f, indent=2, ensure_ascii=False)
            try:
                app.quit()
            except Exception:
                pass

        app.root.after(500, run)
        app.root.mainloop()
    except Exception as e:
        import traceback
        res["error"] = traceback.format_exc()
        with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2, ensure_ascii=False)


def main():
    dpi_aware()
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        return selftest(sys.argv[2])
    global _MUTEX
    _MUTEX = kernel32.CreateMutexW(None, False, "Local\\PrayerLockSingleInstance")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS: already running
        ctypes.windll.user32.MessageBoxW(None, "Prayer Lock is already running — look for the green icon "
                                         "next to the clock.", "Prayer Lock", 0x40)
        return
    App().run()


if __name__ == "__main__":
    main()
