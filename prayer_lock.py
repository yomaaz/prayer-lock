#!/usr/bin/env python3
"""Prayer Lock - plays the adhan, then locks the screen at iqamah until you
confirm "I prayed" (or declare an emergency/excuse).

Usage:
  prayer_lock.py               run the background daemon
  prayer_lock.py times         print today's prayer + iqamah times
  prayer_lock.py stats         show streaks and prayer stats
  prayer_lock.py update        check for a newer version and install it
  prayer_lock.py version       show the installed version
  prayer_lock.py redo [PRAYER] re-open a prayer's screen (e.g. pressed emergency by mistake)
  prayer_lock.py test-lock     show the lock screen now (prayed button after 10s)
  prayer_lock.py test-missed   show the "Did you pray?" screen for a missed prayer
  prayer_lock.py test-adhan    play the adhan now
  prayer_lock.py stop-adhan    stop the adhan that is playing
  prayer_lock.py adhan on|off  turn the adhan sound at prayer times on or off
  prayer_lock.py restore       restore GNOME shortcuts if something went wrong
"""
import datetime as dt
import json
import math
import os
import subprocess
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.expanduser("~/.local/state/prayer-lock")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
LOG_FILE = os.path.join(STATE_DIR, "history.csv")
SAVED_KEYS_FILE = os.path.join(STATE_DIR, "saved_shortcuts.json")
VERSION = "1.2.0"
REPO = "yomaaz/prayer-lock"
PRAYERS = ["Fajr", "Dhuhr", "Asr", "Maghrib", "Isha"]
ARABIC = {"Fajr": "الفجر", "Dhuhr": "الظهر", "Asr": "العصر", "Maghrib": "المغرب", "Isha": "العشاء"}


def load_config():
    with open(os.path.join(APP_DIR, "config.json")) as f:
        return json.load(f)


def set_config(**values):
    """Change settings in config.json (the service picks them up within 10 s)."""
    path = os.path.join(APP_DIR, "config.json")
    c = load_config()
    c.update(values)
    with open(path + ".tmp", "w") as f:
        json.dump(c, f, indent=2, ensure_ascii=False)
    os.replace(path + ".tmp", path)


# --------------------------------------------------------------------------
# Prayer time calculation (PrayTimes.org algorithm, Umm al-Qura parameters)
# --------------------------------------------------------------------------
def _dsin(d): return math.sin(math.radians(d))
def _dcos(d): return math.cos(math.radians(d))
def _dtan(d): return math.tan(math.radians(d))
def _darcsin(x): return math.degrees(math.asin(x))
def _darccos(x): return math.degrees(math.acos(max(-1.0, min(1.0, x))))
def _darctan2(y, x): return math.degrees(math.atan2(y, x))
def _darccot(x): return math.degrees(math.atan(1.0 / x))
def _fix(a, b): a = a - b * math.floor(a / b); return a + b if a < 0 else a


def _julian(y, m, d):
    if m <= 2:
        y -= 1
        m += 12
    a = math.floor(y / 100)
    b = 2 - a + math.floor(a / 4)
    return math.floor(365.25 * (y + 4716)) + math.floor(30.6001 * (m + 1)) + d + b - 1524.5


def _sun(jd):
    D = jd - 2451545.0
    g = _fix(357.529 + 0.98560028 * D, 360)
    q = _fix(280.459 + 0.98564736 * D, 360)
    L = _fix(q + 1.915 * _dsin(g) + 0.020 * _dsin(2 * g), 360)
    e = 23.439 - 0.00000036 * D
    ra = _darctan2(_dcos(e) * _dsin(L), _dcos(L)) / 15.0
    eqt = q / 15.0 - _fix(ra, 24)
    decl = _darcsin(_dsin(e) * _dsin(L))
    return decl, eqt


def hijri_month(date):
    """Tabular (Kuwaiti) Hijri month - used only to detect Ramadan."""
    jd = int(_julian(date.year, date.month, date.day) + 0.5)
    l = jd - 1948440 + 10632
    n = (l - 1) // 10631
    l = l - 10631 * n + 354
    j = ((10985 - l) // 5316) * ((50 * l) // 17719) + (l // 5670) * ((43 * l) // 15238)
    l = l - ((30 - j) // 15) * ((17719 * j) // 50) - (j // 16) * ((15238 * j) // 43) + 29
    return (24 * l) // 709


# fajr = sun angle below horizon; isha = angle, or minutes after maghrib (Ramadan value in brackets)
METHODS = {
    "Umm al-Qura":          {"fajr_angle": 18.5, "isha_minutes": 90, "isha_minutes_ramadan": 120},
    "Muslim World League":  {"fajr_angle": 18,   "isha_angle": 17},
    "ISNA":                 {"fajr_angle": 15,   "isha_angle": 15},
    "Egypt":                {"fajr_angle": 19.5, "isha_angle": 17.5},
    "Karachi":              {"fajr_angle": 18,   "isha_angle": 18},
    "Dubai":                {"fajr_angle": 18.2, "isha_angle": 18.2},
    "Kuwait":               {"fajr_angle": 18,   "isha_angle": 17.5},
    "Qatar":                {"fajr_angle": 18,   "isha_minutes": 90},
    "Singapore":            {"fajr_angle": 20,   "isha_angle": 18},
    "Turkey":               {"fajr_angle": 18,   "isha_angle": 17},
    "France (UOIF)":        {"fajr_angle": 12,   "isha_angle": 12},
    "Russia":               {"fajr_angle": 16,   "isha_angle": 15},
}


def method_params(cfg):
    """Method defaults, overridden by any explicit values in config.json."""
    m = dict(METHODS.get(cfg.get("method", "Muslim World League"), METHODS["Muslim World League"]))
    legacy = {"isha_minutes_after_maghrib": "isha_minutes",
              "isha_minutes_after_maghrib_ramadan": "isha_minutes_ramadan"}
    for k in ("fajr_angle", "isha_angle", "isha_minutes", "isha_minutes_ramadan", *legacy):
        if cfg.get(k) is not None:
            m[legacy.get(k, k)] = cfg[k]
    if "isha_minutes" in m:
        m.pop("isha_angle", None)
    asr = cfg.get("asr_method", "Standard")
    m["asr_factor"] = cfg.get("asr_shadow_factor") or (2 if str(asr).lower() == "hanafi" else 1)
    return m


def prayer_times(date, cfg):
    """Return {prayer: datetime} (local time) for the given date."""
    m = method_params(cfg)
    lat, lng = cfg["latitude"], cfg["longitude"]
    offset = dt.datetime.combine(date, dt.time(12)).astimezone().utcoffset()
    tz = offset.total_seconds() / 3600.0
    jdate = _julian(date.year, date.month, date.day) - lng / (15 * 24.0)

    def mid_day(t):
        return _fix(12 - _sun(jdate + t)[1], 24)

    def angle_time(angle, t, ccw=False):
        decl = _sun(jdate + t)[0]
        T = _darccos((-_dsin(angle) - _dsin(decl) * _dsin(lat)) / (_dcos(decl) * _dcos(lat))) / 15.0
        return mid_day(t) + (-T if ccw else T)

    def asr(factor, t):
        decl = _sun(jdate + t)[0]
        return angle_time(-_darccot(factor + _dtan(abs(lat - decl))), t)

    # first approximation, then one refinement pass
    est = {"fajr": 5, "sunrise": 6, "dhuhr": 12, "asr": 13, "maghrib": 18, "isha": 18}
    for _ in range(2):
        p = {k: v / 24.0 for k, v in est.items()}
        est = {
            "fajr": angle_time(m["fajr_angle"], p["fajr"], ccw=True),
            "sunrise": angle_time(0.833, p["sunrise"], ccw=True),
            "dhuhr": mid_day(p["dhuhr"]),
            "asr": asr(m["asr_factor"], p["asr"]),
            "maghrib": angle_time(0.833, p["maghrib"]),
            "isha": angle_time(m.get("isha_angle", 18), p["isha"]),
        }
    if "isha_minutes" in m:
        mins = m.get("isha_minutes_ramadan", m["isha_minutes"]) if hijri_month(date) == 9 else m["isha_minutes"]
        isha = est["maghrib"] + mins / 60.0
    else:
        isha = est["isha"]
    hours = {
        "Fajr": est["fajr"], "Dhuhr": est["dhuhr"], "Asr": est["asr"],
        "Maghrib": est["maghrib"], "Isha": isha,
    }
    out = {}
    midnight = dt.datetime.combine(date, dt.time(0))
    for name, h in hours.items():
        local = h + tz - lng / 15.0
        minutes = math.ceil(local * 60 - 1e-9) if name != "Dhuhr" else round(local * 60)
        minutes += cfg.get("minute_adjust", {}).get(name, 0)
        out[name] = midnight + dt.timedelta(minutes=minutes)
    return out


def schedule(date, cfg):
    """List of (prayer, adhan_dt, iqamah_dt) for a date."""
    times = prayer_times(date, cfg)
    return [(p, times[p], times[p] + dt.timedelta(minutes=cfg["iqamah_minutes"][p])) for p in PRAYERS]


# --------------------------------------------------------------------------
# State / logging
# --------------------------------------------------------------------------
def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {"done": []}


def save_state(state):
    os.makedirs(STATE_DIR, exist_ok=True)
    cutoff = (dt.date.today() - dt.timedelta(days=2)).isoformat()
    state["done"] = [k for k in state["done"] if k[:10] >= cutoff]
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def log_event(prayer, result, note="", day=None):
    """result: prayed | prayed-late | emergency | emergency-late. day = date the prayer belongs to."""
    import csv
    os.makedirs(STATE_DIR, exist_ok=True)
    new = not os.path.exists(LOG_FILE)
    with open(LOG_FILE, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["timestamp", "day", "prayer", "result", "note"])
        w.writerow([dt.datetime.now().isoformat(timespec="seconds"),
                    day or dt.date.today().isoformat(), prayer, result, note.replace("\n", " ")])


def read_history():
    """{(day, prayer): result} - the last answer wins."""
    import csv
    out = {}
    try:
        with open(LOG_FILE, newline="") as f:
            for row in csv.DictReader(f):
                if row.get("prayer") in PRAYERS:
                    out[(row.get("day") or row["timestamp"][:10], row["prayer"])] = row["result"]
    except FileNotFoundError:
        pass
    return out


def compute_stats(today=None):
    """Streaks: consecutive days with all 5 prayers prayed (late counts; an
    emergency/excuse or an unanswered prayer breaks it). Today never breaks
    the streak while it is still in progress."""
    today = today or dt.date.today()
    hist = read_history()
    prayed = lambda r: r is not None and r.startswith("prayed")

    def day_status(d):
        rs = [hist.get((d.isoformat(), p)) for p in PRAYERS]
        if all(prayed(r) for r in rs):
            return "full"
        if any(r is not None and not prayed(r) for r in rs):
            return "broken"
        return "partial"  # some prayers not answered (yet)

    # current streak
    streak = 1 if day_status(today) == "full" else 0
    if day_status(today) == "broken":
        streak = 0
    else:
        d = today - dt.timedelta(days=1)
        while day_status(d) == "full":
            streak += 1
            d -= dt.timedelta(days=1)

    # best streak over all history
    days = sorted({dt.date.fromisoformat(k[0]) for k in hist})
    best = run = 0
    prev = None
    for d in days:
        if day_status(d) == "full":
            run = run + 1 if prev and (d - prev).days == 1 and day_status(prev) == "full" else 1
            best = max(best, run)
        prev = d
    best = max(best, streak)

    def window(n):
        start = today - dt.timedelta(days=n - 1)
        rows = [(k, r) for k, r in hist.items() if start.isoformat() <= k[0] <= today.isoformat()]
        return {
            "prayed": sum(prayed(r) for _, r in rows),
            "on_time": sum(r == "prayed" for _, r in rows),
            "late": sum(r == "prayed-late" for _, r in rows),
            "excused": sum(not prayed(r) for _, r in rows),
            "answered": len(rows),
        }

    per_prayer = {}
    start30 = (today - dt.timedelta(days=29)).isoformat()
    for p in PRAYERS:
        rs = [r for (d, pr), r in hist.items() if pr == p and d >= start30]
        per_prayer[p] = {"on_time": sum(r == "prayed" for r in rs), "answered": len(rs)}

    today_rs = {p: hist.get((today.isoformat(), p)) for p in PRAYERS}
    return {
        "streak": streak, "best_streak": best,
        "today": {"prayed": sum(prayed(r) for r in today_rs.values()), "results": today_rs},
        "week": window(7), "month": window(30), "per_prayer_30": per_prayer,
        "all_time_prayed": sum(prayed(r) for r in hist.values()),
    }


def print_stats():
    s = compute_stats()
    pct = lambda a, b: f"{100 * a // b}%" if b else "—"
    print(f"Current streak: {s['streak']} day(s)   ·   Best: {s['best_streak']}")
    marks = {"prayed": "✔ on time", "prayed-late": "✔ late", "emergency": "✖ excuse",
             "emergency-late": "✖ excuse", None: "·"}
    print("Today:   " + "  ".join(f"{p} {marks.get(r, r)}" for p, r in s["today"]["results"].items()))
    for label, w in (("Last 7 days", s["week"]), ("Last 30 days", s["month"])):
        print(f"{label}: {w['prayed']} prayed ({w['on_time']} on time, {w['late']} late), "
              f"{w['excused']} excused  ·  on time {pct(w['on_time'], w['answered'])}")
    print("On time per prayer (30 days): " + "  ".join(
        f"{p} {pct(v['on_time'], v['answered'])}" for p, v in s["per_prayer_30"].items()))
    print(f"Total prayers prayed: {s['all_time_prayed']}")


# --------------------------------------------------------------------------
# Updates (shared with the Windows app). Only asks GitHub "what's the latest
# release?" - nothing about you is sent.
# --------------------------------------------------------------------------
def version_tuple(v):
    try:
        return tuple(int(x) for x in str(v).lstrip("vV").split(".")[:3])
    except ValueError:
        return (0,)


def latest_release(timeout=15):
    """{'version', 'notes', 'url', 'tarball', 'assets': {name: {'url', 'sha256', 'size'}}} or None."""
    import urllib.request
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                 headers={"User-Agent": "PrayerLock", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.load(r)
    except Exception:
        return None
    assets = {a["name"]: {"url": a["browser_download_url"], "size": a.get("size"),
                          "sha256": (a.get("digest") or "").removeprefix("sha256:") or None}
              for a in d.get("assets", [])}
    return {"version": d.get("tag_name", "").lstrip("vV"), "notes": d.get("body") or "",
            "url": d.get("html_url"), "tarball": d.get("tarball_url"), "assets": assets}


def update_available(timeout=15):
    """The latest release if it's newer than this version, else None."""
    rel = latest_release(timeout)
    if rel and version_tuple(rel["version"]) > version_tuple(VERSION):
        return rel
    return None


def offer_update(rel, on_accept):
    """Notification with Update / Later buttons (blocks until answered - call from a thread)."""
    r = subprocess.run(
        ["notify-send", "-a", "Prayer Lock", "-i", "software-update-available", "-u", "critical",
         "-A", "update=Update", "-A", "later=Later",
         f"Prayer Lock {rel['version']} is available",
         f"You have {VERSION}. Update now? Your settings and prayer history are kept."],
        capture_output=True, text=True)
    if r.stdout.strip() == "update":
        on_accept(rel)


def start_linux_update(rel):
    """Run the update as a separate job, so restarting the service doesn't kill it."""
    cmd = ["python3", os.path.join(APP_DIR, "prayer_lock.py"), "update-now", rel["tarball"], rel["version"]]
    r = subprocess.run(["systemd-run", "--user", "--collect", "--quiet", "--unit",
                        f"prayer-lock-update-{os.getpid()}", *cmd], capture_output=True, text=True)
    if r.returncode != 0:
        subprocess.Popen(cmd, start_new_session=True)


def update_now(tarball_url, version):
    """Download a release's source and run its install.sh (settings/history are kept)."""
    import tarfile
    import tempfile
    import urllib.request
    notify("Updating Prayer Lock…", f"Downloading version {version}.")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            req = urllib.request.Request(tarball_url, headers={"User-Agent": "PrayerLock"})
            tgz = os.path.join(tmp, "src.tar.gz")
            with urllib.request.urlopen(req, timeout=120) as r, open(tgz, "wb") as f:
                f.write(r.read())
            with tarfile.open(tgz) as t:
                t.extractall(tmp, filter="data")
            src = next(os.path.join(tmp, d) for d in os.listdir(tmp)
                       if os.path.isfile(os.path.join(tmp, d, "install.sh")))
            r = subprocess.run(["bash", os.path.join(src, "install.sh")], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=600)
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1:] or ["install.sh failed"])
        notify(f"Prayer Lock updated to {version}",
               "If the top-bar times look old, log out and back in once.")
        return True
    except Exception as e:
        msg = e.args[0][0] if e.args and isinstance(e.args[0], list) and e.args[0] else str(e)
        notify("Prayer Lock update failed", f"{msg[:200]}\nYou can update by hand: git pull && ./install.sh",
               urgent=True)
        return False


def notify(title, body, urgent=False):
    args = ["notify-send", "-a", "Prayer Lock", "-i", "appointment-soon"]
    if urgent:
        args += ["-u", "critical"]
    subprocess.Popen(args + [title, body])


_adhan_proc = None
SINK = "@DEFAULT_AUDIO_SINK@"


def _get_sink_volume():
    """Return (volume_float, muted_bool) of the default speaker, or None."""
    r = subprocess.run(["wpctl", "get-volume", SINK], capture_output=True, text=True)
    if r.returncode != 0 or "Volume:" not in r.stdout:
        return None
    return float(r.stdout.split()[1]), "MUTED" in r.stdout


def _set_sink_volume(vol, muted):
    subprocess.run(["wpctl", "set-mute", SINK, "1" if muted else "0"])
    subprocess.run(["wpctl", "set-volume", SINK, f"{vol:.2f}"])


def play_adhan(cfg, prayer, title=None, body=None):
    """Play the adhan loudly (raises + unmutes system volume, restores it after)
    and show a notification with a "Stop Adhan" button."""
    import threading
    global _adhan_proc
    stop_adhan()
    name = cfg["adhan_fajr_file"] if prayer == "Fajr" else cfg["adhan_file"]
    path = os.path.join(APP_DIR, name)
    if not os.path.exists(path):
        return None

    saved = _get_sink_volume() if cfg.get("force_system_volume", True) else None
    if saved:
        _set_sink_volume(max(saved[0], cfg.get("adhan_system_volume", 1.0)), False)

    proc = subprocess.Popen(
        ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", "-volume", str(cfg["adhan_volume"]), path])
    restored = threading.Lock()
    proc.restore_volume = lambda: restored.acquire(blocking=False) and saved and _set_sink_volume(*saved)
    _adhan_proc = proc

    def restore_after():
        proc.wait()
        proc.restore_volume()

    def stop_button():
        r = subprocess.run(
            ["notify-send", "-a", "Prayer Lock", "-i", "audio-volume-high", "-u", "critical",
             "-A", "stop=Stop Adhan", title or f"Adhan — {prayer}", body or "Tap “Stop Adhan” to end it."],
            capture_output=True, text=True)
        if r.stdout.strip() == "stop" and proc.poll() is None:
            proc.terminate()

    threading.Thread(target=restore_after).start()
    threading.Thread(target=stop_button, daemon=True).start()
    return proc


def stop_adhan():
    """Stop our adhan and put the volume back right away (before anything else touches it)."""
    global _adhan_proc
    proc = _adhan_proc
    if proc:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill()
        proc.restore_volume()
    _adhan_proc = None


SAVED_AUDIO_FILE = os.path.join(STATE_DIR, "saved_audio.json")


def pause_media():
    """Pause every media player (YouTube in Chrome/Firefox, Spotify, VLC...) via MPRIS."""
    try:
        import gi
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        names = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                              "ListNames", None, GLib.VariantType("(as)"), 0, 2000, None).unpack()[0]
        for name in names:
            if name.startswith("org.mpris.MediaPlayer2."):
                try:
                    bus.call_sync(name, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player",
                                  "Pause", None, None, 0, 1000, None)
                except Exception:
                    pass
    except Exception:
        pass


def close_all_apps():
    """Ask GNOME (via our top-bar extension) to close every other app window.
    Returns how many windows were asked to close, or None if unavailable."""
    try:
        import gi
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        r = bus.call_sync("org.gnome.Shell", "/local/prayerlock/Shell", "local.prayerlock.Shell",
                          "CloseAllWindows", GLib.Variant("(s)", ("local.prayerlock",)),
                          GLib.VariantType("(i)"), 0, 3000, None)
        return r.unpack()[0]
    except Exception:
        return None


def mute_for_lock():
    """Mute the speakers while locked (catches anything that ignored Pause)."""
    if os.path.exists(SAVED_AUDIO_FILE):
        return
    saved = _get_sink_volume()
    if saved:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(SAVED_AUDIO_FILE, "w") as f:
            json.dump(saved, f)
        subprocess.run(["wpctl", "set-mute", SINK, "1"])


def restore_audio():
    if not os.path.exists(SAVED_AUDIO_FILE):
        return
    try:
        with open(SAVED_AUDIO_FILE) as f:
            vol, muted = json.load(f)
        _set_sink_volume(vol, muted)
    except Exception:
        pass
    os.remove(SAVED_AUDIO_FILE)


def stop_adhan_anywhere():
    """Stop an adhan played by the background service (used by `stop-adhan`)."""
    subprocess.run(["pkill", "-f", f"ffplay .*{APP_DIR}/audio/"])


# --------------------------------------------------------------------------
# GNOME shortcut blocking while locked (restored afterwards)
# --------------------------------------------------------------------------
BLOCK_KEYS = [
    ("org.gnome.mutter", "overlay-key", "''"),
    ("org.gnome.desktop.interface", "enable-hot-corners", "false"),
    ("org.gnome.shell.keybindings", "toggle-overview", "[]"),
    ("org.gnome.shell.keybindings", "toggle-application-view", "[]"),
    ("org.gnome.shell.keybindings", "toggle-message-tray", "[]"),
    ("org.gnome.shell.keybindings", "toggle-quick-settings", "[]"),
    ("org.gnome.shell.keybindings", "focus-active-notification", "[]"),
] + [("org.gnome.desktop.wm.keybindings", k, "[]") for k in [
    "switch-applications", "switch-applications-backward", "switch-windows", "switch-windows-backward",
    "switch-group", "switch-group-backward", "cycle-windows", "cycle-windows-backward", "cycle-group",
    "cycle-group-backward", "switch-panels", "cycle-panels", "minimize", "show-desktop", "close",
    "toggle-fullscreen", "unmaximize", "panel-run-dialog", "panel-main-menu", "activate-window-menu",
    "switch-to-workspace-left", "switch-to-workspace-right", "switch-to-workspace-up",
    "switch-to-workspace-down", "switch-to-workspace-last", "switch-to-workspace-1",
    "move-to-workspace-left", "move-to-workspace-right", "move-to-monitor-left", "move-to-monitor-right",
]] + [("org.gnome.shell.keybindings", f"switch-to-application-{i}", "[]") for i in range(1, 10)]


def _gs(*args):
    r = subprocess.run(["gsettings", *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def block_shortcuts():
    if os.path.exists(SAVED_KEYS_FILE):
        return  # already blocked (saved values are the originals)
    saved = []
    for schema, key, _ in BLOCK_KEYS:
        val = _gs("get", schema, key)
        if val is not None:
            saved.append([schema, key, val])
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(SAVED_KEYS_FILE, "w") as f:
        json.dump(saved, f)
    for schema, key, val in BLOCK_KEYS:
        _gs("set", schema, key, val)


def restore_shortcuts():
    restore_audio()
    if not os.path.exists(SAVED_KEYS_FILE):
        return
    with open(SAVED_KEYS_FILE) as f:
        saved = json.load(f)
    for schema, key, val in saved:
        _gs("set", schema, key, val)
    os.remove(SAVED_KEYS_FILE)


# --------------------------------------------------------------------------
# Lock screen (GTK4)
# --------------------------------------------------------------------------
CSS = b"""
window.prayerlock { background: radial-gradient(circle at 50% 30%, #12382f 0%, #061411 75%); }
.arabic   { font-size: 64px; color: #e8d9a8; font-weight: bold; }
.title    { font-size: 40px; color: #ffffff; font-weight: bold; }
.sub      { font-size: 20px; color: #b9c9c3; }
.clock    { font-size: 22px; color: #e8d9a8; }
.ayah     { font-size: 18px; color: #8fb3a7; font-style: italic; }
button.prayed { background: #1f8a5b; color: white; font-size: 22px; font-weight: bold;
                padding: 18px 40px; border-radius: 14px; border: none; }
button.prayed:disabled { background: #2b3d37; color: #7d8f89; }
button.emergency { background: transparent; color: #e7a6a0; font-size: 16px;
                   padding: 10px 26px; border-radius: 12px; border: 1px solid #7a3f3a; }
button.confirm { background: #a8473f; color: white; font-size: 18px; padding: 12px 30px; border-radius: 12px; border: none; }
button.back { background: transparent; color: #b9c9c3; font-size: 16px; padding: 12px 30px; border-radius: 12px; border: 1px solid #3e5a51; }
entry { font-size: 18px; min-width: 460px; padding: 8px; }
"""


def see_through_css(transparency):
    """Extra CSS for a see-through lock: 0 = solid, up to 80 = mostly see-through."""
    t = max(0, min(80, int(transparency or 0)))
    if not t:
        return b""
    a = 1 - t / 100
    return (f"window.prayerlock.see-through {{ background: radial-gradient(circle at 50% 30%, "
            f"rgba(18,56,47,{a:.2f}) 0%, rgba(6,20,17,{min(1, a + 0.1):.2f}) 75%); }}\n"
            "window.see-through label { text-shadow: 0 1px 3px rgba(0,0,0,0.95), 0 0 12px rgba(0,0,0,0.8); }\n"
            ).encode()


def make_lock_window(app, prayer, delay_seconds, on_done, iqamah=None, missed_adhan=None, transparency=0):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, Gdk, GLib

    provider = Gtk.CssProvider()
    provider.load_from_data(CSS + see_through_css(transparency))
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    win = Gtk.ApplicationWindow(application=app, title="Prayer Lock")
    win.add_css_class("prayerlock")
    if transparency:
        win.add_css_class("see-through")
    win.set_decorated(False)
    win.set_deletable(False)
    unlock_at = GLib.get_monotonic_time() + delay_seconds * 1_000_000
    state = {"finished": False}

    stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
    win.set_child(stack)

    # --- main page
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
    for text, cls in [(f"صلاة {ARABIC.get(prayer, '')}", "arabic"),
                      (f"Did you pray {prayer}?" if missed_adhan else
                       f"It's time for {prayer} — Iqamah at {iqamah:%I:%M %p}" if iqamah
                       else f"It's time for {prayer}", "title"),
                      (f"Your PC was asleep/off when {prayer} came in at {missed_adhan:%I:%M %p}. "
                       "If you haven't prayed yet, go pray now, then confirm." if missed_adhan else
                       "Get up, make wudu and pray. The PC will unlock after you confirm.", "sub")]:
        lbl = Gtk.Label(label=text)
        lbl.add_css_class(cls)
        box.append(lbl)
    clock = Gtk.Label()
    clock.add_css_class("clock")
    box.append(clock)
    ayah = Gtk.Label(label="“Indeed, prayer has been decreed upon the believers a decree of specified times.” — An-Nisa 4:103")
    ayah.add_css_class("ayah")
    ayah.set_margin_bottom(24)
    box.append(ayah)
    prayed = Gtk.Button(label="I prayed", halign=Gtk.Align.CENTER)
    prayed.add_css_class("prayed")
    prayed.set_sensitive(delay_seconds <= 0)
    box.append(prayed)
    emergency = Gtk.Button(label="I have an emergency / excuse", halign=Gtk.Align.CENTER)
    emergency.add_css_class("emergency")
    emergency.set_margin_top(10)
    box.append(emergency)
    close_apps = Gtk.Button(label="Close all apps", halign=Gtk.Align.CENTER)
    close_apps.add_css_class("back")
    close_apps.set_margin_top(4)
    box.append(close_apps)
    close_status = Gtk.Label()
    close_status.add_css_class("sub")
    box.append(close_status)

    def on_close_apps(*_):
        n = close_all_apps()
        if n is None:
            close_status.set_text("Closing apps needs the Prayer Times top-bar extension — log out and back in once.")
        else:
            close_status.set_text(f"Closed {n} window{'' if n == 1 else 's'}. Apps with unsaved work may ask you "
                                  "after you unlock." if n else "No open apps to close.")

    close_apps.connect("clicked", on_close_apps)
    stack.add_named(box, "main")

    # --- emergency confirmation page
    ebox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
    for text, cls in [("Emergency / Excuse", "title"),
                      ("Allah knows what is in your heart. What is the reason? (optional)", "sub")]:
        lbl = Gtk.Label(label=text)
        lbl.add_css_class(cls)
        ebox.append(lbl)
    reason = Gtk.Entry(placeholder_text="e.g. travelling, sick, menstruation, urgent call...", halign=Gtk.Align.CENTER)
    ebox.append(reason)
    note = Gtk.Label(label="Don't forget to pray as soon as you are able — you'll get a reminder.")
    note.add_css_class("sub")
    ebox.append(note)
    row = Gtk.Box(spacing=16, halign=Gtk.Align.CENTER)
    back = Gtk.Button(label="Back")
    back.add_css_class("back")
    confirm = Gtk.Button(label="Confirm emergency / excuse")
    confirm.add_css_class("confirm")
    row.append(back)
    row.append(confirm)
    ebox.append(row)
    stack.add_named(ebox, "emergency")

    covers = []  # plain fullscreen windows on every other monitor

    def add_covers():
        if state["finished"]:
            return False
        display = win.get_display()
        surface = win.get_surface()
        main_mon = display.get_monitor_at_surface(surface) if surface else None
        monitors = display.get_monitors()
        for i in range(monitors.get_n_items()):
            mon = monitors.get_item(i)
            if mon == main_mon:
                continue
            cover = Gtk.ApplicationWindow(application=app, title="Prayer Lock")
            cover.add_css_class("prayerlock")
            if transparency:
                cover.add_css_class("see-through")
            cover.set_decorated(False)
            cover.set_deletable(False)
            lbl = Gtk.Label(label=f"صلاة {ARABIC.get(prayer, '')}\n\nIt's time for {prayer}",
                            justify=Gtk.Justification.CENTER)
            lbl.add_css_class("title")
            cover.set_child(lbl)
            cover.connect("close-request", lambda *_: not state["finished"])
            cover.fullscreen_on_monitor(mon)
            cover.present()
            covers.append((cover, mon))
        win.present()  # keep the buttons focused
        return False

    def finish(result, text=""):
        state["finished"] = True
        for cover, _ in covers:
            cover.destroy()
        win.destroy()
        on_done(prayer, result, text)

    prayed.connect("clicked", lambda *_: finish("prayed"))
    emergency.connect("clicked", lambda *_: (stack.set_visible_child_name("emergency"), reason.grab_focus()))
    back.connect("clicked", lambda *_: stack.set_visible_child_name("main"))
    confirm.connect("clicked", lambda *_: finish("emergency", reason.get_text()))
    win.connect("close-request", lambda *_: not state["finished"])  # block Alt+F4

    def tick():
        if state["finished"]:
            return False
        remaining = max(0, int((unlock_at - GLib.get_monotonic_time()) / 1_000_000))
        now = dt.datetime.now().strftime("%I:%M %p")
        if remaining > 0:
            clock.set_text(f"{now}   ·   button unlocks in {remaining // 60}:{remaining % 60:02d}")
        else:
            clock.set_text(now)
            prayed.set_sensitive(True)
        if not win.is_fullscreen():
            win.fullscreen()
        for cover, mon in covers:
            if not cover.is_fullscreen():
                cover.fullscreen_on_monitor(mon)
        if not win.is_active():
            win.present()
        return True

    def on_map(*_):
        # Shortcuts are switched off via gsettings (block_shortcuts), so we don't ask GNOME to
        # inhibit them too - that made GNOME show an "allow shortcuts?" dialog on every lock.
        GLib.timeout_add(300, add_covers)  # once we know which monitor the main window is on

    win.connect("map", on_map)
    win.fullscreen()
    win.present()
    tick()
    GLib.timeout_add(1000, tick)
    return win


# --------------------------------------------------------------------------
# Daemon
# --------------------------------------------------------------------------
class Daemon:
    ADHAN_GRACE = dt.timedelta(minutes=3)    # play adhan only if we're this close to it
    MISSED_WINDOW = dt.timedelta(hours=18)   # after waking the PC, ask about unanswered prayers this recent
    MISSED_AFTER = dt.timedelta(minutes=2)   # lock that started this late = PC was asleep/off

    def __init__(self, test_lock=False):
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk, GLib
        self.Gtk, self.GLib = Gtk, GLib
        self.cfg = load_config()
        self.state = load_state()
        self.locked = None
        self.test_lock = test_lock
        self.app = Gtk.Application(application_id="local.prayerlock" + (".test" if test_lock else ""))
        self.app.connect("activate", self.on_activate)

    def run(self):
        return self.app.run([])

    def on_activate(self, app):
        if getattr(self, "_started", False):
            return
        self._started = True
        app.hold()
        restore_shortcuts()  # recover from a crash while locked
        if self.test_lock == "missed":
            self.show_lock("Dhuhr", 0, test=True,
                           missed_adhan=dt.datetime.now().replace(hour=11, minute=31))
            return
        if self.test_lock:
            self.show_lock("Test", 10, test=True)
            return
        if not os.path.exists(STATE_FILE):
            self.seed_first_run()
        self.check()
        self.GLib.timeout_add_seconds(10, self.check)
        self.GLib.timeout_add_seconds(90, self.maybe_check_update)
        self.GLib.timeout_add_seconds(3600, self.maybe_check_update)

    UPDATE_EVERY = 24 * 3600

    def maybe_check_update(self):
        """At most once a day: ask GitHub for a newer release, then ask the user."""
        import threading
        now = dt.datetime.now().timestamp()
        if now - self.state.get("last_update_check", 0) < self.UPDATE_EVERY or self.cfg.get("check_updates") is False:
            return True
        self.state["last_update_check"] = now
        save_state(self.state)

        def work():
            rel = update_available()
            if rel:
                self.GLib.idle_add(lambda: (self.ask_update(rel), False)[1])

        threading.Thread(target=work, daemon=True).start()
        return True

    def ask_update(self, rel):
        import threading
        if self.locked:  # never during the prayer screen
            self.GLib.timeout_add_seconds(300, lambda: (self.ask_update(rel), False)[1])
            return
        threading.Thread(target=offer_update, args=(rel, start_linux_update), daemon=True).start()

    def seed_first_run(self):
        """Fresh install: treat every prayer that already happened as handled, so
        new users aren't asked about prayers from before they installed."""
        now = dt.datetime.now()
        for day in (now.date() - dt.timedelta(days=1), now.date()):
            for prayer, adhan, iqamah in schedule(day, self.cfg):
                lock_at = iqamah - dt.timedelta(minutes=self.cfg["lock_minutes_before_iqamah"])
                key = f"{day.isoformat()}-{prayer}"
                for suffix, t in (("-adhan", adhan), ("-warn", lock_at), ("-lock", lock_at)):
                    if t <= now:
                        self.state["done"].append(key + suffix)
        save_state(self.state)

    def done(self, key):
        return key in self.state["done"]

    def mark(self, key):
        self.state["done"].append(key)
        save_state(self.state)

    def check(self):
        try:
            self.cfg = load_config()
        except Exception:
            pass
        now = dt.datetime.now()
        try:
            write_panel_file(self.cfg)
        except Exception as e:
            print("panel file:", e, file=sys.stderr)
        for day in (now.date() - dt.timedelta(days=1), now.date()):
            for prayer, adhan, iqamah in schedule(day, self.cfg):
                key = f"{day.isoformat()}-{prayer}"
                lock_at = iqamah - dt.timedelta(minutes=self.cfg["lock_minutes_before_iqamah"])
                warn = lock_at - dt.timedelta(minutes=self.cfg["warn_minutes_before_iqamah"])
                unlock_at = iqamah + dt.timedelta(minutes=self.cfg["prayed_button_minutes_after_iqamah"])
                if adhan <= now and not self.done(key + "-adhan"):
                    self.mark(key + "-adhan")
                    if now - adhan < self.ADHAN_GRACE:
                        title = f"Adhan — {prayer} ({ARABIC[prayer]})"
                        body = f"Iqamah at {iqamah:%I:%M %p}. The PC will lock at {lock_at:%I:%M %p}."
                        if self.cfg.get("play_adhan", True):
                            play_adhan(self.cfg, prayer, title, body)
                        else:
                            notify(title, body)
                if warn <= now < lock_at and not self.done(key + "-warn"):
                    self.mark(key + "-warn")
                    notify(f"PC locks for {prayer} in {self.cfg['warn_minutes_before_iqamah']} min",
                           "Save your work — the PC is about to lock.", urgent=True)
                if lock_at <= now and not self.done(key + "-lock") and self.locked is None:
                    if now - lock_at < self.MISSED_WINDOW and self.cfg.get("lock_enabled", True):
                        delay = max(0, int((unlock_at - now).total_seconds()))
                        reopened = key in self.state.get("reopen", [])
                        missed = adhan if now - lock_at > self.MISSED_AFTER and not reopened else None
                        self.show_lock(prayer, delay, key=key, iqamah=iqamah, missed_adhan=missed)
                    else:
                        self.mark(key + "-lock")
        return True

    def show_lock(self, prayer, delay, key=None, test=False, iqamah=None, missed_adhan=None):
        self.locked = prayer
        stop_adhan()
        pause_media()
        mute_for_lock()
        block_shortcuts()

        def on_done(p, result, text):
            restore_shortcuts()
            self.locked = None
            if test:
                print(f"test result: {result} {text}")
                self.app.quit()
                return
            if key in self.state.get("reopen", []):
                self.state["reopen"].remove(key)
            self.mark(key + "-lock")
            log_event(p, result + ("-late" if missed_adhan else ""), text, day=key[:10])
            # ask about the next missed prayer (if any) right away
            self.GLib.timeout_add_seconds(2, lambda: (self.check(), False)[1])
            if result == "emergency":
                mins = self.cfg["emergency_reminder_minutes"]
                self.GLib.timeout_add_seconds(mins * 60, lambda: (notify(
                    f"Reminder: have you prayed {p} yet?",
                    "Pray as soon as you are able, in sha Allah.", urgent=True), False)[1])
            else:
                st = compute_stats()
                extra = f" Streak: {st['streak']} day(s)." if st["streak"] else ""
                notify("JazakAllahu khayran",
                       f"May Allah accept your {p} prayer. Today: {st['today']['prayed']}/5.{extra}")

        make_lock_window(self.app, prayer, delay, on_done, iqamah, missed_adhan,
                         transparency=self.cfg.get("lock_transparency", 0))


PANEL_FILE = os.path.join(STATE_DIR, "today.json")


def write_panel_file(cfg):
    """Times for the GNOME top-bar extension (today + tomorrow)."""
    today = dt.date.today()
    rows = []
    for day in (today, today + dt.timedelta(days=1)):
        for prayer, adhan, iqamah in schedule(day, cfg):
            lock = iqamah - dt.timedelta(minutes=cfg["lock_minutes_before_iqamah"])
            rows.append({"day": day.isoformat(), "prayer": prayer, "arabic": ARABIC[prayer],
                         "adhan": int(adhan.timestamp()), "iqamah": int(iqamah.timestamp()),
                         "lock": int(lock.timestamp())})
    data = {"city": cfg["city"], "updated": int(dt.datetime.now().timestamp()), "prayers": rows,
            "stats": compute_stats()}
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = PANEL_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, PANEL_FILE)


def print_times():
    cfg = load_config()
    today = dt.date.today()
    print(f"{cfg['city']} — {cfg['method']} — {today:%A %d %B %Y}\n")
    print(f"{'Prayer':<9}{'Adhan':<11}{'PC locks':<11}{'Iqamah':<11}{'Unlock from':<11}")
    for prayer, adhan, iqamah in schedule(today, cfg):
        lock = iqamah - dt.timedelta(minutes=cfg["lock_minutes_before_iqamah"])
        unlock = iqamah + dt.timedelta(minutes=cfg["prayed_button_minutes_after_iqamah"])
        print(f"{prayer:<9}" + "".join(f"{t:%I:%M %p}".ljust(11) for t in (adhan, lock, iqamah, unlock)))


def redo(args):
    """Re-open a prayer's lock screen (e.g. you pressed emergency by mistake).
    The new answer replaces the old one in your stats."""
    state = load_state()
    if not args:  # most recently answered prayer
        today = dt.date.today()
        cands = [f"{d.isoformat()}-{p}" for d in (today, today - dt.timedelta(days=1)) for p in reversed(PRAYERS)]
        args = next(([k[11:], k[:10]] for k in cands if k + "-lock" in state["done"]), None)
        if not args:
            print("No answered prayer to reopen.")
            return
    if args[0].capitalize() not in PRAYERS:
        print("Usage: prayer-lock redo [Fajr|Dhuhr|Asr|Maghrib|Isha] [YYYY-MM-DD]")
        return
    prayer = args[0].capitalize()
    day = args[1] if len(args) > 1 else dt.date.today().isoformat()
    key = f"{day}-{prayer}"
    if key + "-lock" not in state["done"]:
        print(f"{prayer} on {day} hasn't been answered yet — nothing to redo.")
        return
    state["done"] = [k for k in state["done"] if k != key + "-lock"]
    state.setdefault("reopen", [])
    if key not in state["reopen"]:
        state["reopen"].append(key)
    save_state(state)
    r = subprocess.run(["systemctl", "--user", "restart", "prayer-lock.service"])
    print(f"Re-opening the {prayer} screen…" if r.returncode == 0 else
          "Saved — the screen will open when the Prayer Lock service next starts.")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd in ("version", "--version"):
        print(f"Prayer Lock {VERSION}")
    elif cmd == "adhan":
        arg = sys.argv[2].lower() if len(sys.argv) > 2 else "status"
        if arg in ("on", "off"):
            set_config(play_adhan=arg == "on")
        on = load_config().get("play_adhan", True)
        print(f"Adhan at prayer times: {'on' if on else 'off'}"
              + ("" if on else " (you still get a notification, and the lock still works)"))
    elif cmd == "check-update":  # from the top-bar menu
        rel = update_available()
        if rel:
            offer_update(rel, start_linux_update)
        else:
            notify("Prayer Lock is up to date", f"You have the latest version ({VERSION}).")
    elif cmd == "update":  # from a terminal
        rel = update_available()
        if not rel:
            print(f"You have the latest version ({VERSION}).")
        elif input(f"Update Prayer Lock {VERSION} → {rel['version']}? [y/N] ").strip().lower() == "y":
            update_now(rel["tarball"], rel["version"])
    elif cmd == "update-now" and len(sys.argv) > 3:
        update_now(sys.argv[2], sys.argv[3])
    elif cmd == "redo":
        redo(sys.argv[2:])
    elif cmd == "stats":
        print_stats()
    elif cmd == "times":
        print_times()
    elif cmd == "test-adhan":
        cfg = load_config()
        stop_adhan_anywhere()  # don't play two at once
        proc = play_adhan(cfg, sys.argv[2] if len(sys.argv) > 2 else "Dhuhr")
        if proc:
            proc.wait()
    elif cmd == "stop-adhan":
        stop_adhan_anywhere()
    elif cmd == "restore":
        restore_shortcuts()
        print("Shortcuts restored.")
    elif cmd == "test-lock":
        Daemon(test_lock=True).run()
    elif cmd == "test-missed":
        Daemon(test_lock="missed").run()
    elif cmd == "run":
        Daemon().run()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
