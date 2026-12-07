# 🕌 Prayer Lock

**Adhan, iqamah, and a lock screen that won't let you skip salah — for Linux and Windows.**

At every prayer your PC plays the adhan. A few minutes before iqamah the screen locks with a full-screen reminder, and it only unlocks once you click **"I prayed"** (or **"I have an emergency / excuse"**). The next prayer and its countdown sit in your top bar, along with your prayer streak.

<p align="center">
  <img src="screenshots/lock-screen.png" width="49%" alt="Lock screen at Asr: Iqamah at 3:15 PM, the I prayed button unlocks in 9:29">
  <img src="screenshots/missed-prayer.png" width="49%" alt="After waking the PC: Did you pray Dhuhr?">
</p>

---

## ✨ Features

- 🔊 **Adhan at every prayer** — Masjid al-Haram recordings, made loud, with a separate Fajr adhan (*as-salatu khayrun min an-nawm*). The system volume is raised and unmuted while it plays, then put back.
- 🔕 **Don't want the adhan?** Turn it off with one click — the *Adhan at prayer times* switch in the top bar (Linux) or tray menu / Settings (Windows). You still get a notification and the lock.
- ⏹️ **Stop the adhan** anytime: from the notification, the top bar, or the *Stop Adhan* app.
- 🔒 **Lock screen before iqamah** — locks 5 min before iqamah; the **I prayed** button unlocks 5 min after iqamah. Covers every monitor. Super key, Alt+Tab, Alt+F4 and hot corners are blocked while it's up.
- 🔇 **Stops your media** — when the lock appears, YouTube, Spotify & co. are paused and the speakers are muted until you unlock. A **Close all apps** button on the lock screen closes your open windows (like clicking each X).
- 🆘 **Emergency / excuse button** — always available. Type a reason (optional) and you get a reminder 30 min later to pray when you can.
- 😴 **"Did you pray?" after sleep** — suspended your PC and woke up after a prayer? It asks about every prayer you missed in the last 18 hours.
- 🕐 **Top bar** (Linux) / **system tray** (Windows) — next prayer + countdown, e.g. `Asr 3:18 PM · 1h 12m` (turns yellow 15 min before, green between adhan and iqamah). Click it for all of today's times, *Play Adhan*, *Stop Adhan*, and your stats.
- 🔥 **Streaks & stats** — days in a row with all 5 prayers, on-time %, and which prayer needs the most work.
- ⬆️ **Updates itself — but asks first.** Once a day it checks for a new version and asks *Update / Later*. Never while the lock screen is up. Turn it off with `"check_updates": false`.
- 🌍 **Works anywhere** — Umm al-Qura, Muslim World League, ISNA, Egypt, Karachi, Dubai, Kuwait, Qatar, Singapore, Turkey, France, Russia; Standard or Hanafi Asr.

---

## 🪟 Install on Windows

**Requirements:** Windows 10 or 11.

1. Go to the [**latest release**](https://github.com/yomaaz/prayer-lock/releases/latest) and download **`PrayerLock.exe`**.
2. Double-click it.
   - Windows may show **"Windows protected your PC"** because the app isn't signed. Click **More info → Run anyway**.
3. The **Settings** window opens:
   - Type your **city** → **Search** → click your city in the list.
   - The **calculation method** for your country is picked for you — change it if your masjid uses another.
   - Choose **Standard or Hanafi** Asr and the **minutes between adhan and iqamah**.
   - Optional: drag **Lock screen see-through** to the right to see what you left open behind the lock.
   - Keep **"Start Prayer Lock when Windows starts"** ticked → **Save**.
4. A green 🌙 icon appears next to the clock (if you don't see it, click the **^** arrow and drag it onto the taskbar). **Hover** it for the next prayer, **click** it for today's times, Play/Stop Adhan, your stats, Settings, and **Test the lock screen**.

That's it — the adhan downloads in the background on first start.

<p align="center">
  <img src="screenshots/windows-lock.png" width="58%" alt="Prayer Lock lock screen on Windows">
  <img src="screenshots/windows-settings.png" width="30%" alt="Prayer Lock settings window on Windows">
</p>

**On Windows:**
- The lock covers every monitor and hides the taskbar until you unlock. It blocks the Windows key, Alt+Tab, Alt+F4 and Ctrl+Shift+Esc. **Ctrl+Alt+Del can't be blocked** — Windows doesn't allow it.
- Your settings and history are in `%APPDATA%\PrayerLock` (paste that into File Explorer's address bar). Advanced settings from the table below can be edited in `config.json` there.
- Some antivirus programs are suspicious of new unsigned apps that watch the keyboard (that's how the lock blocks Alt+Tab). If yours complains, you can allow `PrayerLock.exe` — the full source is in [`windows/`](windows/).
- **Updating:** when a new version is out, a card pops up in the corner — click **Update** and it downloads, checks and restarts by itself. You can also click **Check for updates** in the tray menu. Your settings and history are kept.
- **Uninstall:** open Settings from the tray icon, untick *Start Prayer Lock when Windows starts*, Save, end *PrayerLock* in Task Manager, then delete `PrayerLock.exe` and the `%APPDATA%\PrayerLock` folder.

---

## 🐧 Install on Linux

### Requirements

| | Adhan + lock screen | Top-bar times |
|---|---|---|
| **Ubuntu 24.04 or newer** (GNOME 46+) | ✅ | ✅ |
| **Ubuntu 22.04** (GNOME 42) | ✅ | ❌ GNOME too old |
| **Other GNOME 45+ distros** (Fedora 39+, Arch, Debian 13…) | ✅ | ✅ |
| **KDE, XFCE, Cinnamon…** | ✅ (shortcut blocking is GNOME-only) | ❌ |

Tested on Ubuntu 26.04 (GNOME 50, Wayland). Fedora and Arch support in the installer is **untested** — if something fails there, please [open an issue](https://github.com/yomaaz/prayer-lock/issues). On Fedora you may need [RPM Fusion](https://rpmfusion.org/Configuration) for `ffmpeg`.

### Steps

Open a terminal and run:

```bash
git clone https://github.com/yomaaz/prayer-lock.git
cd prayer-lock
./install.sh
```

The installer will:

1. Install the few packages it needs (`ffmpeg`, `python3-gi`, GTK 4, `libnotify-bin`, `wireplumber`) — it asks for your password for this step only.
2. Ask for your **city** → pick it from the list.
3. Suggest a **calculation method** for your country → press Enter to accept, or pick another.
4. Ask **Standard or Hanafi** Asr.
5. Ask the **minutes between adhan and iqamah** for each prayer → press Enter for the defaults (Fajr 25, Dhuhr 20, Asr 20, Maghrib 10, Isha 20).
6. Download the adhan, start the background service, and install the top-bar extension.

Then **log out and log back in once** so the prayer times appear in the top bar.

> ⚠️ Don't run it with `sudo` — run it as yourself.

### Updating

Prayer Lock checks once a day and shows a notification with **Update / Later** — click Update and it does the rest. You can also click **Check for updates** in the top-bar menu, or run `python3 ~/.local/share/prayer-lock/prayer_lock.py check-update`. To update by hand:

```bash
cd prayer-lock
git pull
./install.sh
```

Your settings and prayer history are kept. Log out and back in afterwards if the top bar changed.

---

## 🧪 Try it out (Linux)

On Windows, use **Test the lock screen** and **Play Adhan** in the tray menu.

```bash
prayer-lock times        # today's adhan / lock / iqamah / unlock times
prayer-lock test-adhan   # play the adhan now
prayer-lock stop-adhan   # stop it
prayer-lock test-lock    # show the lock screen (button unlocks after 10 seconds)
prayer-lock test-missed  # show the "Did you pray?" screen
prayer-lock stats        # your streak and stats
prayer-lock redo         # re-open the last prayer's screen (pressed emergency by mistake?)
```

> If `prayer-lock` isn't found, open a new terminal (or use `~/.local/bin/prayer-lock`).

Tests don't count toward your stats.

---

## 🕰️ What happens at each prayer

| When | What happens |
|---|---|
| **Adhan time** | Adhan plays + notification with a *Stop Adhan* button |
| **2 min before the lock** | "Save your work — the PC is about to lock" |
| **5 min before iqamah** | 🔒 Screen locks |
| **5 min after iqamah** | **I prayed** button becomes clickable |
| **You click I prayed** | Unlocks, logs it, shows your streak |

Example (`prayer-lock times` in Makkah, Umm al-Qura, December):

```
Prayer   Adhan      PC locks   Iqamah     Unlock from
Fajr     05:25 AM   05:45 AM   05:50 AM   05:55 AM
Dhuhr    12:12 PM   12:27 PM   12:32 PM   12:37 PM
Asr      03:18 PM   03:33 PM   03:38 PM   03:43 PM
Maghrib  05:39 PM   05:44 PM   05:49 PM   05:54 PM
Isha     07:09 PM   07:24 PM   07:29 PM   07:34 PM
```

If your PC was asleep or off at a prayer's lock time, you'll see **"Did you pray …?"** when you come back, with the *I prayed* button available straight away. Prayers from before you installed are never asked about.

---

## ⚙️ Settings

On **Windows**, city, method, Asr and iqamah times are in **Settings** (tray icon); everything else is in `%APPDATA%\PrayerLock\config.json`.

On **Linux**, everything is in **`~/.local/share/prayer-lock/config.json`**. Edit it with any text editor — changes apply within a few seconds, no restart needed. (From the top bar: click the times → **Edit settings**.)

| Setting | What it does |
|---|---|
| `method` | Calculation method (see list above) |
| `asr_method` | `"Standard"` or `"Hanafi"` |
| `minute_adjust` | Nudge a prayer to match your masjid, e.g. `"Fajr": 2` = 2 min later |
| `iqamah_minutes` | Minutes from adhan to iqamah, per prayer |
| `lock_minutes_before_iqamah` | How early the screen locks (default 5) |
| `prayed_button_minutes_after_iqamah` | When *I prayed* becomes clickable (default 5) |
| `warn_minutes_before_iqamah` | Warning notification this many minutes before the lock |
| `emergency_reminder_minutes` | Reminder delay after using the emergency button |
| `play_adhan` | `false` to turn the adhan sound off (you still get a notification and the lock). Easier: the **Adhan at prayer times** switch in the top-bar / tray menu, or the checkbox in Windows Settings |
| `force_system_volume` / `adhan_system_volume` | Raise system volume during the adhan (1.0 = 100%) |
| `lock_enabled` | `false` to keep the adhan but disable the lock |
| `check_updates` | `false` to stop the daily "new version available" check |
| `lock_transparency` | `0` = solid lock screen; up to `80` = see-through, so you can see what you left open (Windows: slider in Settings) |

**Use your own adhan:** put an mp3 at `~/.local/share/prayer-lock/audio/` and change `adhan_file` / `adhan_fajr_file`.

**Moved to a new city?** Run `./install.sh --reconfigure` from the repo folder.

---

## 🔥 Streaks & stats

- A day counts toward your **streak** when all 5 prayers are marked *prayed* (praying late after the "Did you pray?" screen still counts).
- Using the emergency button, or leaving a prayer unanswered, ends the streak.
- Today never breaks your streak while it's still in progress.
- See them in the top-bar menu or with `prayer-lock stats`. Full history: `~/.local/state/prayer-lock/history.csv`.

---

## 🛠️ Troubleshooting

**Top bar doesn't show the times** → Log out and back in. Still nothing? Run `gnome-extensions enable prayer-times@prayerlock.local` and log out/in again.

**Times are a bit off from my masjid** → Use `minute_adjust` in the settings. If they're way off, check `method` and the coordinates in `config.json`.

**No sound** → Run `prayer-lock test-adhan`. Make sure the files exist in `~/.local/share/prayer-lock/audio/`; re-run `./install.sh` to download them again.

**Pressed the emergency button by mistake?** → Top bar / tray menu → **Reopen last prayer screen** (or `prayer-lock redo` on Linux). Your new answer replaces the old one in your stats.

**"Close all apps" says it needs the extension** (Linux) → Log out and back in once after installing or updating.

**My shortcuts stopped working** (e.g. after a crash) → `prayer-lock restore`

**Windows: nothing happens at prayer time** → Make sure the green icon is in the tray (start `PrayerLock.exe` again if not), and check your city in Settings.

**Is the service running?** (Linux) → `systemctl --user status prayer-lock`  ·  logs: `journalctl --user -u prayer-lock -f`

**Turn it off temporarily** → `systemctl --user stop prayer-lock` (starts again on next login).

> Prayer Lock is a **commitment tool, not a security lock** — someone determined can get around it (e.g. switching to a text console). It's there to help you, not to fight you.

---

## 🗑️ Uninstall (Linux)

(Windows: see [Install on Windows](#-install-on-windows).)

```bash
./uninstall.sh            # keeps your prayer history
./uninstall.sh --purge    # deletes everything, including history
```

---

## 📝 Notes

- Prayer times are calculated locally (PrayTimes.org algorithm) — no internet needed after setup. The app only goes online to look up your city (open-meteo.com) and download the adhan (archive.org).
- The Windows `.exe` is built automatically from this repo's source by [GitHub Actions](.github/workflows/windows.yml), which also runs a self-test on a real Windows machine (lock screen, keyboard blocking, audio, tray) before every release.
- Times follow your PC's **timezone** — make sure it's set correctly (Settings → System → Date & Time).
- In Ramadan, Umm al-Qura and Qatar automatically use 120 min for Isha.
- Very high latitudes (above ~55°) can give unusual Fajr/Isha times in summer — use `minute_adjust` or your masjid's timetable.

May Allah accept from us and from you. 🤲
