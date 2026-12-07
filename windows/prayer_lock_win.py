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
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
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
    """System speaker volume via pycaw (optional - skipped if unavailable).

    One shared instance for the whole app (Volume() always returns it): COM
    objects must be created and released on the main thread, and creating
    throw-away copies is how double-release crashes happen.
    """
    _one = None

    def __new__(cls):
        if cls._one is None:
            cls._one = super().__new__(cls)
            cls._one._setup()
        return cls._one

    def _setup(self):
        self.ep = self.meter = None
        try:
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume, IAudioMeterInformation
            from comtypes import CLSCTX_ALL
            dev = AudioUtilities.GetSpeakers()
            raw = getattr(dev, "_dev", dev)
            # QueryInterface (not cast) keeps COM reference counts right
            self.ep = raw.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)
            try:
                self.meter = raw.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None
                                          ).QueryInterface(IAudioMeterInformation)
            except Exception:
                self.meter = None
            self._dev = raw  # keep the device alive as long as its interfaces
        except Exception:
            self.ep = self.meter = None

    def peak(self):
        """Current output level 0..1 (is anything making sound?)."""
        if not self.meter:
            return 0.0
        try:
            return max(self.meter.GetPeakValue() for _ in range(3) if not threading.Event().wait(0.08))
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
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageGrab, ImageTk  # noqa: E402

PANEL, FIELD, LINE = "#0f2a23", "#0a1f1a", "#2c4a41"
_FONT_CACHE = {}


def fmt(t):
    return t.strftime("%I:%M %p").lstrip("0")


def font_family(*names):
    """First installed font from the list (Tk silently falls back otherwise)."""
    import tkinter.font as tkfont
    if "families" not in _FONT_CACHE:
        _FONT_CACHE["families"] = set(tkfont.families())
    return next((n for n in names if n in _FONT_CACHE["families"]), names[-1])


def ui_font():
    return font_family("Segoe UI Variable Display", "Segoe UI")


def arabic_font():
    return font_family("Sakkal Majalla", "Arabic Typesetting", "Segoe UI")


def hex_rgb(h, a=255):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def rounded(w, h, fill, outline=None, radius=None, width=1, ss=4):
    """Anti-aliased rounded rectangle (RGBA) - drawn big, then scaled down."""
    radius = h // 2 if radius is None else radius
    img = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle(
        (0, 0, w * ss - 1, h * ss - 1), radius * ss, fill=fill,
        outline=outline, width=max(1, width * ss) if outline else 0)
    return img.resize((w, h), Image.LANCZOS)


def gradient(w, h, inner="#14392f", outer="#030d0a"):
    """Soft radial gradient (centre a little above the middle)."""
    sw, sh = 160, 90
    small = Image.new("RGB", (sw, sh))
    a, b = hex_rgb(inner)[:3], hex_rgb(outer)[:3]
    px = small.load()
    for y in range(sh):
        for x in range(sw):
            d = min(1.0, (((x / sw - .5) * 1.6) ** 2 + ((y / sh - .32) * 1.3) ** 2) ** .5 / .85)
            px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * d) for i in range(3))
    return small.resize((w, h), Image.BICUBIC).filter(ImageFilter.GaussianBlur(2)).convert("RGBA")


def lock_background(x, y, w, h, transparency, shot=None):
    """Gradient, or a blurred + dimmed picture of what was on screen (see-through)."""
    bg = gradient(w, h)
    t = max(0, min(80, int(transparency or 0)))
    if t and shot is not None:
        try:
            part = shot.crop((x - shot.info.get("ox", 0), y - shot.info.get("oy", 0),
                              x - shot.info.get("ox", 0) + w, y - shot.info.get("oy", 0) + h)).convert("RGB")
            part = ImageEnhance.Brightness(part.filter(ImageFilter.GaussianBlur(3))).enhance(0.6).convert("RGBA")
            bg = Image.blend(bg, part, t / 100)
        except Exception:
            pass
    return bg


def grab_screen():
    """Picture of all monitors, remembering where the virtual desktop starts."""
    try:
        shot = ImageGrab.grab(all_screens=True)
        mons = monitors()
        shot.info["ox"] = min(m[0] for m in mons)
        shot.info["oy"] = min(m[1] for m in mons)
        return shot
    except Exception:
        return None


def dark_title_bar(win):
    try:
        hwnd = hwnd_of(win)
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4)  # immersive dark mode
    except Exception:
        pass


BUTTON_STYLES = {
    #            fill        hover       outline      text       disabled fill / text
    "primary": (GREEN,      "#27a96f",  None,        FG,        ("#22352f", "#6f857e")),
    "danger":  (RED,        "#c2564c",  None,        FG,        ("#3a2523", "#9a7a77")),
    "outline": ((0, 0, 0, 0), (232, 166, 160, 28), "#a5524b", "#f0b2ab", None),
    "ghost":   ((0, 0, 0, 0), (185, 201, 195, 22), "#3e5a51", MUTED, None),
}


class CButton:
    """Rounded, anti-aliased button drawn on a Canvas."""

    def __init__(self, canvas, x, y, w, h, text, command, style="primary", size=13, bold=True, tags=()):
        fill, hover, outline, fg, disabled = BUTTON_STYLES[style]
        to_rgba = lambda c: hex_rgb(c) if isinstance(c, str) else c  # noqa: E731
        self.c, self.command, self.enabled, self.fg = canvas, command, True, fg
        self.disabled_fg = disabled[1] if disabled else "#6f857e"
        self.imgs = {
            "normal": ImageTk.PhotoImage(rounded(w, h, to_rgba(fill), outline and to_rgba(outline))),
            "hover": ImageTk.PhotoImage(rounded(w, h, to_rgba(hover), outline and to_rgba(outline))),
            "disabled": ImageTk.PhotoImage(rounded(w, h, to_rgba(disabled[0] if disabled else fill),
                                                   outline and to_rgba(outline))),
        }
        self.img = canvas.create_image(x, y, image=self.imgs["normal"], tags=tags)
        self.txt = canvas.create_text(x, y, text=text, fill=fg, tags=tags,
                                      font=(ui_font(), size, "bold" if bold else "normal"))
        for item in (self.img, self.txt):
            canvas.tag_bind(item, "<Button-1>", lambda e: self.enabled and self.command())
            canvas.tag_bind(item, "<Enter>", lambda e: self._hover(True))
            canvas.tag_bind(item, "<Leave>", lambda e: self._hover(False))

    def _hover(self, on):
        if not self.enabled:
            return
        self.c.itemconfigure(self.img, image=self.imgs["hover" if on else "normal"])
        self.c.config(cursor="hand2" if on else "")

    def set_enabled(self, on):
        if on == self.enabled:
            return
        self.enabled = on
        self.c.itemconfigure(self.img, image=self.imgs["normal" if on else "disabled"])
        self.c.itemconfigure(self.txt, fill=self.fg if on else self.disabled_fg)
        if not on:
            self.c.config(cursor="")


def px(pt, s=1.0):
    """Font size in pixels (negative = pixels in Tk), scaled with the screen."""
    return -max(9, int(pt * 1.333 * s))


def shadow_text(canvas, x, y, text, font, fill, tags=(), width=0, shadow=True):
    """Text with a soft dark shadow so it stays readable on any background."""
    ids = []
    if shadow:
        for dx, dy in ((0, 2), (1, 1)):
            ids.append(canvas.create_text(x + dx, y + dy, text=text, font=font, fill="#020806",
                                          width=width or 0, justify="center", tags=tags))
    ids.append(canvas.create_text(x, y, text=text, font=font, fill=fill, width=width or 0,
                                  justify="center", tags=tags))
    return ids


class LockScreen:
    """Full-screen lock on every monitor; buttons on the primary one."""

    def __init__(self, app, prayer, delay_seconds, on_done, iqamah=None, missed_adhan=None):
        self.app, self.on_done, self.finished = app, on_done, False
        self.start = dt.datetime.now()
        self.unlock_at = self.start + dt.timedelta(seconds=max(0, delay_seconds))
        self.total = max(1, delay_seconds)
        t = (app.cfg or {}).get("lock_transparency", 0)
        shot = grab_screen() if t else None  # taken before our windows appear
        mons = monitors()
        self.windows, self.images = [], []
        UI, AR = ui_font(), arabic_font()
        for i, (x, y, w, h) in enumerate(mons):
            win = tk.Toplevel(app.root, bg="#030d0a")
            win.overrideredirect(True)
            win.geometry(f"{w}x{h}{x:+d}{y:+d}")
            win.attributes("-topmost", True)
            win.protocol("WM_DELETE_WINDOW", lambda: None)
            cv = tk.Canvas(win, width=w, height=h, highlightthickness=0, bd=0, bg="#030d0a")
            cv.pack(fill="both", expand=True)
            bg = lock_background(x, y, w, h, t, shot)
            s = max(0.6, min(2.0, h / 900, w / 1250))
            cx, cy = w // 2, h // 2
            if i == 0:
                pw, ph = int(min(920 * s, w * .74)), int(600 * s)
                self.W = w
                panel = rounded(pw, ph, (5, 20, 16, 165 if t else 90), (232, 217, 168, 45), radius=int(28 * s))
                bg.alpha_composite(panel, (cx - pw // 2, cy - ph // 2 + int(18 * s)))
            photo = ImageTk.PhotoImage(bg)
            self.images.append(photo)
            cv.create_image(0, 0, image=photo, anchor="nw")
            self.windows.append(win)
            if i:  # other monitors: just the reminder
                shadow_text(cv, cx, cy - 40 * s, f"صلاة {core.ARABIC.get(prayer, '')}", (AR, px(64, s), "bold"), GOLD)
                shadow_text(cv, cx, cy + 40 * s, f"It's time for {prayer}", (UI, px(26, s), "bold"), FG)
                continue
            self.cv, self.s, self.cx, self.cy = cv, s, cx, cy

        cv, s, cx, cy = self.cv, self.s, self.cx, self.cy
        Y = lambda off: cy + int(off * s)  # noqa: E731
        M = ("main",)
        wrap = int(min(860 * s, self.W * .66))
        shadow_text(cv, cx, Y(-248), "P R A Y E R   L O C K", (UI, px(10, s), "bold"), "#8fb3a7", M, shadow=False)
        shadow_text(cv, cx, Y(-184), f"صلاة {core.ARABIC.get(prayer, '')}", (AR, px(66, s), "bold"), GOLD, M)
        title = (f"Did you pray {prayer}?" if missed_adhan else
                 f"It's time for {prayer}" + (f"  ·  Iqamah {fmt(iqamah)}" if iqamah else ""))
        shadow_text(cv, cx, Y(-104), title, (UI, px(27, s), "bold"), FG, M)
        sub = (f"Your PC was asleep when {prayer} came in at {fmt(missed_adhan)}. Not prayed yet? Go pray now."
               if missed_adhan else
               "Get up, make wudu and pray. The PC unlocks after you confirm.")
        shadow_text(cv, cx, Y(-56), sub, (UI, px(14, s)), MUTED, M, width=wrap)
        self.clock = shadow_text(cv, cx, Y(-2), "", (UI, px(15, s), "bold"), GOLD, M)
        shadow_text(cv, cx, Y(36), "“Indeed, prayer has been decreed upon the believers a decree of specified "
                    "times.”  — An-Nisa 4:103", (UI, px(11, s), "italic"), "#8fb3a7", M, width=wrap)
        bw = int(270 * s)
        self.prayed = CButton(cv, cx, Y(104), bw, int(58 * s), "I prayed", lambda: self.finish("prayed"),
                              "primary", px(17, s), tags=M)
        # progress bar until "I prayed" unlocks
        self.bar_w = bw - int(30 * s)
        bar_y = Y(146)
        cv.create_image(cx, bar_y, image=self._keep(rounded(self.bar_w, 6, (255, 255, 255, 30))), tags=M)
        self.bar_full = rounded(self.bar_w, 6, hex_rgb(GOLD, 220))
        self.bar = cv.create_image(cx - self.bar_w // 2, bar_y, anchor="w", tags=M)
        CButton(cv, cx, Y(194), int(330 * s), int(44 * s), "I have an emergency / excuse", self.show_emergency,
                "outline", px(12, s), bold=False, tags=M)
        CButton(cv, cx, Y(246), int(190 * s), int(36 * s), "Close all apps", self.close_apps,
                "ghost", px(11, s), bold=False, tags=M)
        self.close_status = shadow_text(cv, cx, Y(282), "", (UI, px(11, s)), MUTED, M)

        E = ("emerg",)
        shadow_text(cv, cx, Y(-150), "Emergency / Excuse", (UI, px(28, s), "bold"), FG, E)
        shadow_text(cv, cx, Y(-100), "Allah knows what is in your heart. What is the reason? (optional)",
                    (UI, px(14, s)), MUTED, E, width=wrap)
        self.reason = tk.Entry(cv, font=(UI, px(14, s)), width=40, relief="flat", bg=FIELD, fg=FG,
                               insertbackground=FG, highlightthickness=1, highlightbackground=LINE,
                               highlightcolor=GOLD)
        cv.create_window(cx, Y(-40), window=self.reason, tags=E, height=int(44 * s), width=int(520 * s))
        shadow_text(cv, cx, Y(16), "Don't forget to pray as soon as you are able — you'll get a reminder.",
                    (UI, px(13, s)), MUTED, E, width=wrap)
        CButton(cv, cx - int(170 * s), Y(90), int(130 * s), int(48 * s), "Back", self.show_main,
                "ghost", px(12, s), bold=False, tags=E)
        CButton(cv, cx + int(80 * s), Y(90), int(300 * s), int(48 * s), "Confirm emergency / excuse",
                lambda: self.finish("emergency", self.reason.get()), "danger", px(13, s), tags=E)
        cv.itemconfigure("emerg", state="hidden")
        self.tick()

    def _keep(self, img):
        p = ImageTk.PhotoImage(img)
        self.images.append(p)
        return p

    def _set_text(self, ids, text):
        for i in ids:
            self.cv.itemconfigure(i, text=text)

    def close_apps(self):
        n = close_all_apps()
        self._set_text(self.close_status, f"Closed {n} window{'' if n == 1 else 's'}. Apps with unsaved work may "
                       "ask you after you unlock." if n else "No open apps to close.")

    def show_emergency(self):
        self.cv.itemconfigure("main", state="hidden")
        self.cv.itemconfigure("emerg", state="normal")
        self.reason.focus_force()

    def show_main(self):
        self.cv.itemconfigure("emerg", state="hidden")
        self.cv.itemconfigure("main", state="normal")

    def tick(self):
        if self.finished:
            return
        now = dt.datetime.now()
        left = int((self.unlock_at - now).total_seconds())
        if left > 0:
            self._set_text(self.clock, f"{fmt(now)}   ·   I prayed unlocks in {left // 60}:{left % 60:02d}")
            self.prayed.set_enabled(False)
        else:
            self._set_text(self.clock, fmt(now))
            self.prayed.set_enabled(True)
        done = 1 - max(0, left) / self.total
        wpx = max(1, int(self.bar_w * done))
        self._bar = ImageTk.PhotoImage(self.bar_full.crop((0, 0, wpx, 6)))
        self.cv.itemconfigure(self.bar, image=self._bar)
        show_taskbar(False)
        for w in self.windows:
            w.attributes("-topmost", True)
            w.lift()
        if user32.GetForegroundWindow() not in [hwnd_of(w) for w in self.windows]:
            force_foreground(self.main)
        self.app.root.after(700, self.tick)

    @property
    def main(self):
        return self.windows[0]

    def finish(self, result, text=""):
        if self.finished:
            return
        self.finished = True
        for w in self.windows:
            w.destroy()
        self.on_done(result, text)


class Card:
    """Small rounded, always-on-top card in the bottom-right corner."""
    KEY = "#010203"  # this colour is made transparent -> rounded corners

    def __init__(self, app, w=400, h=170):
        self.app = app
        k = self.k = max(1.0, app.root.winfo_fpixels("1i") / 96)  # Windows display scaling
        w, h = int(w * k), int(h * k)
        x, y, mw, mh = monitors()[0]
        self.win = tk.Toplevel(app.root, bg=self.KEY)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-transparentcolor", self.KEY)
        self.win.geometry(f"{w}x{h}{x + mw - w - int(20 * k):+d}{y + mh - h - int(64 * k):+d}")
        self.cv = tk.Canvas(self.win, width=w, height=h, bg=self.KEY, highlightthickness=0, bd=0)
        self.cv.pack()
        self.bg = ImageTk.PhotoImage(rounded(w, h, hex_rgb("#0f2a23", 250), (232, 217, 168, 70), radius=int(18 * k)))
        self.cv.create_image(0, 0, image=self.bg, anchor="nw")
        self.w, self.h = w, h
        x_btn = self.cv.create_text(w - self.p(20), self.p(20), text="✕", fill="#7d968f", font=(ui_font(), 11))
        self.cv.tag_bind(x_btn, "<Button-1>", lambda e: self.close())

    def p(self, v):
        return int(v * self.k)

    def header(self, kicker, title, body):
        UI, cv, p = ui_font(), self.cv, self.p
        cv.create_text(p(24), p(30), text=kicker, anchor="w", fill="#8fb3a7", font=(UI, 8, "bold"))
        cv.create_text(p(24), p(58), text=title, anchor="w", fill=GOLD, font=(UI, 14, "bold"))
        cv.create_text(p(24), p(84), text=body, anchor="nw", fill=MUTED, font=(UI, 10), width=self.w - p(48))

    def close(self):
        if self.win:
            self.win.destroy()
            self.win = None


class AdhanPopup(Card):
    def __init__(self, app, title, body, watch=True):
        super().__init__(app, 400, 176)
        p = self.p
        self.header("ADHAN  ·  الأذان", title, body)
        CButton(self.cv, self.w - p(92), self.h - p(32), p(140), p(38), "Stop Adhan", self.stop, "danger", 10)
        if watch:
            self.poll()

    def stop(self):
        self.app.player.stop()
        self.close()

    def poll(self):
        if not self.win:
            return
        if not self.app.player.playing():
            self.app.player.stop()   # restores the volume
            self.close()
            return
        self.app.root.after(1000, self.poll)


class UpdatePopup(Card):
    def __init__(self, app, rel):
        super().__init__(app, 400, 176)
        p = self.p
        self.header("UPDATE AVAILABLE", f"Prayer Lock {rel['version']}",
                    f"You have {core.VERSION}. Your settings and prayer history are kept.")
        CButton(self.cv, self.w - p(206), self.h - p(32), p(100), p(38), "Later", self.close, "ghost", 10, bold=False)
        CButton(self.cv, self.w - p(86), self.h - p(32), p(120), p(38), "Update",
                lambda: (self.close(), app.install_update(rel)), "primary", 10)


# ---------------------------------------------------------------- taskbar + updates
def taskbars():
    found = []

    def cb(hwnd, _):
        buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, buf, 64)
        if buf.value in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found


def show_taskbar(show):
    """Hide the taskbar(s) while locked so they can't be clicked; always shown again afterwards."""
    for hwnd in taskbars():
        user32.ShowWindow(hwnd, 5 if show else 0)  # SW_SHOW / SW_HIDE


def download_update(rel):
    """Download + verify the new PrayerLock.exe. Returns its path, or raises."""
    import hashlib
    a = rel["assets"].get("PrayerLock.exe")
    if not a:
        raise RuntimeError("this release has no PrayerLock.exe")
    path = os.path.join(DATA, f"PrayerLock-{rel['version']}.exe")
    req = urllib.request.Request(a["url"], headers={"User-Agent": "PrayerLock"})
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=60) as r, open(path + ".part", "wb") as f:
        while chunk := r.read(1 << 16):
            h.update(chunk)
            f.write(chunk)
    if a.get("sha256") and h.hexdigest().lower() != a["sha256"].lower():
        os.remove(path + ".part")
        raise RuntimeError("the download was corrupted (checksum mismatch)")
    os.replace(path + ".part", path)
    return path


def swap_and_restart(new_exe):
    """Small script: wait for us to exit, put the new exe in place, start it."""
    import subprocess
    exe = sys.executable
    bat = os.path.join(DATA, "update.cmd")
    with open(bat, "w", encoding="utf-8") as f:
        f.write(f"""@echo off
chcp 65001 >nul
:wait
tasklist /FI "PID eq {os.getpid()}" | find "{os.getpid()}" >nul && (timeout /t 1 /nobreak >nul & goto wait)
move /Y "{new_exe}" "{exe}" >nul || copy /Y "{new_exe}" "{exe}" >nul
start "" "{exe}"
del "%~f0"
""")
    subprocess.Popen(["cmd", "/c", bat], creationflags=0x08000000)  # CREATE_NO_WINDOW


def style_dark(root):
    """Dark ttk theme matching the lock screen."""
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    UI = ui_font()
    st.configure(".", background=PANEL, foreground=FG, fieldbackground=FIELD, bordercolor=LINE,
                 lightcolor=PANEL, darkcolor=PANEL, troughcolor=FIELD, focuscolor=GOLD,
                 selectbackground=GREEN, selectforeground=FG, insertcolor=FG, font=(UI, 10))
    st.configure("TFrame", background=PANEL)
    st.configure("TLabel", background=PANEL, foreground=FG)
    st.configure("Muted.TLabel", foreground="#8fb3a7")
    st.configure("Head.TLabel", foreground=GOLD, font=(UI, 11, "bold"))
    st.configure("Title.TLabel", foreground=FG, font=(UI, 18, "bold"))
    st.configure("TEntry", padding=6, fieldbackground=FIELD, foreground=FG, insertcolor=FG)
    st.map("TEntry", bordercolor=[("focus", GOLD)], lightcolor=[("focus", GOLD)])
    for w in ("TCombobox", "TSpinbox"):
        st.configure(w, padding=4, fieldbackground=FIELD, background=FIELD, foreground=FG, arrowcolor=GOLD,
                     arrowsize=13, insertcolor=FG)
        st.map(w, fieldbackground=[("readonly", FIELD)], foreground=[("readonly", FG)],
               background=[("active", "#163a31")], bordercolor=[("focus", GOLD)])
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", FG)
    root.option_add("*TCombobox*Listbox.selectBackground", GREEN)
    root.option_add("*TCombobox*Listbox.font", (UI, 10))
    for w in ("TRadiobutton", "TCheckbutton"):
        st.configure(w, background=PANEL, foreground=FG, indicatorbackground=FIELD, indicatorforeground=GOLD,
                     indicatormargin=4, padding=2)
        st.map(w, background=[("active", PANEL)], indicatorbackground=[("selected", GREEN)])
    st.configure("TButton", padding=(14, 7), background="#173a31", foreground=FG, borderwidth=0)
    st.map("TButton", background=[("active", "#1f4a3f")])
    st.configure("Accent.TButton", padding=(22, 8), background=GREEN, foreground=FG, font=(UI, 10, "bold"))
    st.map("Accent.TButton", background=[("active", "#27a96f")])
    st.configure("Horizontal.TScale", background=GOLD, troughcolor=FIELD, bordercolor=LINE,
                 lightcolor=GOLD, darkcolor=GOLD)


class SetupWindow:
    """City / method / iqamah / lock settings. Shown on first run and from the tray."""

    def __init__(self, app, first_run=False, on_saved=None):
        self.app, self.on_saved, self.first_run = app, on_saved, first_run
        c = load_cfg() or dict(DEFAULT_CONFIG)
        self.cfg, self.results, self.picked = c, [], None
        style_dark(app.root)
        UI = ui_font()
        w = self.win = tk.Toplevel(app.root, bg=PANEL)
        w.title("Prayer Lock — Settings")
        w.resizable(False, False)
        w.attributes("-topmost", True)
        f = ttk.Frame(w, padding=(26, 18, 26, 18))
        f.pack(fill="both", expand=True)
        f.columnconfigure(0, weight=1)

        head = ttk.Frame(f)
        head.grid(row=0, column=0, columnspan=4, sticky="we")
        self._logo = ImageTk.PhotoImage(make_icon_image(40))
        ttk.Label(head, image=self._logo).pack(side="left")
        tt = ttk.Frame(head)
        tt.pack(side="left", padx=12)
        ttk.Label(tt, text="Prayer Lock", style="Title.TLabel").pack(anchor="w")
        ttk.Label(tt, text=f"Settings  ·  version {core.VERSION}", style="Muted.TLabel").pack(anchor="w")

        def section(row, text):
            ttk.Label(f, text=text, style="Head.TLabel").grid(row=row, column=0, columnspan=4, sticky="w",
                                                              pady=(14, 5))

        section(1, "📍  Your city")
        self.q = ttk.Entry(f, width=38, font=(UI, 10))
        self.q.grid(row=2, column=0, columnspan=3, sticky="we")
        self.q.insert(0, c.get("city", "").split(",")[0])
        self.q.bind("<Return>", lambda e: self.search())
        ttk.Button(f, text="Search", command=self.search).grid(row=2, column=3, sticky="e", padx=(8, 0))
        self.lb = tk.Listbox(f, height=4, width=56, exportselection=False, bg=FIELD, fg=FG, relief="flat",
                             highlightthickness=1, highlightbackground=LINE, highlightcolor=GOLD,
                             selectbackground=GREEN, selectforeground=FG, font=(UI, 10), activestyle="none")
        self.lb.grid(row=3, column=0, columnspan=4, sticky="we", pady=(8, 4))
        self.lb.bind("<<ListboxSelect>>", self.pick)
        self.place_lbl = ttk.Label(f, text=f"Current: {c['city']}" if c.get("city") else
                                   "Type your city and press Search.", style="Muted.TLabel")
        self.place_lbl.grid(row=4, column=0, columnspan=4, sticky="w")

        section(5, "🧭  Calculation method")
        self.method = ttk.Combobox(f, values=list(core.METHODS), state="readonly", width=34, font=(UI, 10))
        self.method.set(c.get("method", "Muslim World League"))
        self.method.grid(row=6, column=0, columnspan=4, sticky="w")
        self.asr = tk.StringVar(value=c.get("asr_method", "Standard"))
        r = ttk.Frame(f)
        r.grid(row=7, column=0, columnspan=4, sticky="w", pady=(8, 0))
        ttk.Label(r, text="Asr:", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        ttk.Radiobutton(r, text="Standard (Shafi'i, Maliki, Hanbali)", variable=self.asr, value="Standard"
                        ).pack(side="left")
        ttk.Radiobutton(r, text="Hanafi", variable=self.asr, value="Hanafi").pack(side="left", padx=(12, 0))

        section(8, "🕌  Minutes from adhan to iqamah")
        grid = ttk.Frame(f)
        grid.grid(row=9, column=0, columnspan=4, sticky="w")
        self.iq = {}
        for i, p in enumerate(core.PRAYERS):
            ttk.Label(grid, text=p, style="Muted.TLabel").grid(row=0, column=i, padx=(0, 14), sticky="w")
            sb = ttk.Spinbox(grid, from_=0, to=90, width=4, font=(UI, 10))
            sb.set(c["iqamah_minutes"].get(p, 20))
            sb.grid(row=1, column=i, padx=(0, 14), pady=(2, 0), sticky="w")
            self.iq[p] = sb

        section(10, "🔒  Lock screen")
        tr = ttk.Frame(f)
        tr.grid(row=11, column=0, columnspan=4, sticky="we")
        ttk.Label(tr, text="See-through:", style="Muted.TLabel").pack(side="left")
        self.trans = tk.IntVar(value=int(c.get("lock_transparency", 0) or 0))
        ttk.Scale(tr, from_=0, to=80, variable=self.trans, length=200,
                  command=lambda v: self._trans_text()).pack(side="left", padx=10)
        self.trans_lbl = ttk.Label(tr, width=18)
        self.trans_lbl.pack(side="left")
        self._trans_text()

        self.adhan = tk.BooleanVar(value=c.get("play_adhan", True) is not False)
        self.auto = tk.BooleanVar(value=get_autostart() or first_run)
        self.upd = tk.BooleanVar(value=c.get("check_updates", True) is not False)
        ttk.Checkbutton(f, text="Play the adhan out loud at each prayer time", variable=self.adhan
                        ).grid(row=13, column=0, columnspan=4, sticky="w", pady=(14, 0))
        ttk.Checkbutton(f, text="Start Prayer Lock when Windows starts", variable=self.auto
                        ).grid(row=14, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Checkbutton(f, text="Tell me when there's a new version", variable=self.upd
                        ).grid(row=15, column=0, columnspan=4, sticky="w", pady=(4, 0))
        ttk.Button(f, text="Save", style="Accent.TButton", command=self.save
                   ).grid(row=16, column=3, sticky="e", pady=(12, 0))
        w.protocol("WM_DELETE_WINDOW", self.cancel_first_run if first_run else w.destroy)
        w.update_idletasks()
        dark_title_bar(w)
        mx, my, mw, mh = monitors()[0]
        w.geometry(f"+{mx + (mw - w.winfo_width()) // 2}+{my + max(0, (mh - w.winfo_height()) // 2 - 20)}")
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
            self.lb.insert("end", "  " + r["name"])
        if not self.results:
            self.lb.insert("end", "  No matches — try another spelling")
        else:
            self.lb.selection_set(0)
            self.pick()

    def pick(self, *_):
        sel = self.lb.curselection()
        if not sel or sel[0] >= len(self.results):
            return
        self.picked = self.results[sel[0]]
        self.place_lbl.config(text=f"Selected: {self.picked['name']}")
        self.method.set(COUNTRY_METHOD.get(self.picked["cc"].upper(), "Muslim World League"))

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
        c["check_updates"] = bool(self.upd.get())
        c["play_adhan"] = bool(self.adhan.get())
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
            M("Adhan at prayer times", lambda: send(("toggle_adhan",)),
              checked=lambda i: (self.app.cfg or {}).get("play_adhan", True) is not False),
            pystray.Menu.SEPARATOR, *times,
            pystray.Menu.SEPARATOR, *stats,
            pystray.Menu.SEPARATOR,
            M("Settings…", lambda: send(("settings",))),
            M("Reopen last prayer screen", lambda: send(("redo",))),
            M("Test the lock screen", lambda: send(("test",))),
            M("Prayer history", lambda: send(("history",))),
            M("Check for updates", lambda: send(("update",))),
            M(f"Version {core.VERSION}", None, enabled=False),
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
        show_taskbar(True)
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
        show_taskbar(True)
        threading.Thread(target=download_audio, daemon=True).start()
        self.state = core.load_state()
        if not os.path.exists(core.STATE_FILE):
            self.seed_first_run()
        self.tray = Tray(self)
        self.tray.start()
        self.check()
        self.pump()
        self.root.after(90_000, self.daily_update_check)

    # --- updates (always asks first, never while locked)
    UPDATE_EVERY = dt.timedelta(hours=24)

    def daily_update_check(self):
        self.root.after(3_600_000, self.daily_update_check)
        if self.cfg.get("check_updates", True) is False:
            return
        last = self.state.get("last_update_check")
        if last and dt.datetime.now() - dt.datetime.fromisoformat(last) < self.UPDATE_EVERY:
            return
        self.state["last_update_check"] = dt.datetime.now().isoformat(timespec="seconds")
        core.save_state(self.state)
        self.check_update()

    def check_update(self, manual=False):
        def work():
            rel = core.latest_release(15)
            if rel and core.version_tuple(rel["version"]) > core.version_tuple(core.VERSION):
                self.events.put(("offer_update", rel))
            elif manual:
                self.notify("Prayer Lock", "Couldn't check for updates — are you online?" if rel is None
                            else f"You're up to date (version {core.VERSION}).")
        threading.Thread(target=work, daemon=True).start()

    def offer_update(self, rel):
        if self.lock is not None:  # ask after the prayer screen is answered
            self.root.after(60_000, lambda: self.offer_update(rel))
            return
        if getattr(self, "update_card", None):
            self.update_card.close()
        self.update_card = UpdatePopup(self, rel)

    def install_update(self, rel):
        if not getattr(sys, "frozen", False):
            self.notify("Prayer Lock", "You're running from source — update with: git pull")
            return
        self.notify("Updating Prayer Lock…", f"Downloading version {rel['version']}. It restarts by itself.")

        def work():
            try:
                new = download_update(rel)
            except Exception as e:
                self.events.put(("update_failed", str(e)))
                return
            swap_and_restart(new)
            self.events.put(("quit",))
        threading.Thread(target=work, daemon=True).start()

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
                elif ev[0] == "toggle_adhan":
                    self.set_adhan(not self.cfg.get("play_adhan", True))
                elif ev[0] == "settings":
                    SetupWindow(self, on_saved=self.reload)
                elif ev[0] == "redo" and self.lock is None:
                    self.redo_last()
                elif ev[0] == "test" and self.lock is None:
                    self.show_lock("Test", 10, "test", test=True)
                elif ev[0] == "update":
                    self.check_update(manual=True)
                elif ev[0] == "offer_update":
                    self.offer_update(ev[1])
                elif ev[0] == "quit":
                    return self.quit()
                elif ev[0] == "update_failed":
                    self.notify("Prayer Lock update failed", ev[1])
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

    def set_adhan(self, on):
        c = load_cfg() or self.cfg
        c["play_adhan"] = bool(on)
        save_cfg(c)
        self.cfg = c
        if self.tray:
            self.tray.update(self.tray.icon.title)
        self.notify("Prayer Lock", "Adhan turned on." if on else
                    "Adhan turned off — you still get a notification, and the lock still works.")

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
        if getattr(self, "update_card", None):
            self.update_card.close()
        self.vol = getattr(self, "vol", None) or Volume()
        quiet_for_lock(self.vol)

        def on_done(result, text):
            self.blocker.stop()
            show_taskbar(True)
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
        show_taskbar(False)


# ---------------------------------------------------------------- self-test (used by the GitHub build)
def selftest(out):
    """Exercise the real UI on a Windows machine and save screenshots."""
    from PIL import ImageGrab
    os.makedirs(out, exist_ok=True)
    use_data_dir(os.path.join(out, "data"))
    res = {"ok": False, "steps": {}}

    def save_res():
        with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2, ensure_ascii=False, default=repr)

    def step(name, value=True):
        res["steps"][name] = value
        save_res()  # written after every step, so a crash still shows how far it got

    import faulthandler
    import traceback
    crash_log = open(os.path.join(out, "crash.txt"), "w")
    faulthandler.enable(crash_log)
    sys.stderr = crash_log  # windowed exe has no console; Tk errors go here

    try:
        cfg = dict(DEFAULT_CONFIG, city="Makkah", latitude=21.4225, longitude=39.8262, method="Umm al-Qura")
        save_cfg(cfg)
        times = core.prayer_times(dt.date(2026, 12, 7), load_cfg())
        step("times", {k: v.strftime("%H:%M") for k, v in times.items()})
        step("monitors", monitors())
        app = App()
        app.root.report_callback_exception = lambda *e: step("tk_error", "".join(traceback.format_exception(*e)))
        app.cfg = load_cfg()
        app.state = core.load_state()
        step("keyboard_hook", app.blocker.start())
        app.blocker.stop()
        step("volume_api", Volume().get() is not None)
        step("volume_peak_meter", Volume().meter is not None)
        step("mci_ok", mci("open new type waveaudio alias t")[0] == 0 and mci("close t")[0] == 0)
        download_audio()
        step("audio_downloaded", {n: os.path.getsize(os.path.join(DATA, "audio", f"adhan_{n}.mp3"))
                                  for n in ADHAN if os.path.exists(os.path.join(DATA, "audio", f"adhan_{n}.mp3"))})
        step("mp3_opens", app.player.play("Dhuhr", dict(cfg, force_system_volume=False)))
        app.root.update()
        import gc
        gc.collect()  # used to crash here (double-released COM object)
        step("gc_safe")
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
        app.set_adhan(False)
        step("adhan_off_saved", load_cfg()["play_adhan"] is False)
        app.set_adhan(True)
        step("adhan_on_saved", load_cfg()["play_adhan"] is True)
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
        seq.append(lambda: step("taskbar_hidden", not any(user32.IsWindowVisible(h) for h in taskbars())))
        seq.append(lambda: grab("lock.png"))
        seq.append(lambda: app.lock.show_emergency())
        seq.append(lambda: grab("emergency.png"))
        seq.append(lambda: app.lock.finish("prayed"))
        seq.append(lambda: step("taskbar_back", all(user32.IsWindowVisible(h) for h in taskbars())))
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
        seq.append(lambda: app.offer_update({"version": "9.9.9", "assets": {}}))
        seq.append(lambda: grab("update_popup.png"))
        seq.append(lambda: app.update_card.close())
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
