import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import St from 'gi://St';
import Clutter from 'gi://Clutter';
import Meta from 'gi://Meta';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const HOME = GLib.get_home_dir();
const DATA_FILE = `${HOME}/.local/state/prayer-lock/today.json`;
const APP = `${HOME}/.local/share/prayer-lock/prayer_lock.py`;
const CONFIG = `${HOME}/.local/share/prayer-lock/config.json`;
const HISTORY = `${HOME}/.local/state/prayer-lock/history.csv`;

// D-Bus API the Prayer Lock service calls from the lock screen
const DBUS_IFACE = `
<node>
  <interface name="local.prayerlock.Shell">
    <method name="CloseAllWindows">
      <arg type="s" direction="in" name="exclude"/>
      <arg type="i" direction="out" name="closed"/>
    </method>
  </interface>
</node>`;

class ShellApi {
    // Politely close every normal app window (like clicking its X), except ours.
    CloseAllWindows(exclude) {
        let closed = 0;
        const now = global.get_current_time();
        for (const actor of global.get_window_actors()) {
            const w = actor.meta_window;
            if (!w || w.is_skip_taskbar())
                continue;
            const type = w.get_window_type();
            if (type !== Meta.WindowType.NORMAL && type !== Meta.WindowType.DIALOG)
                continue;
            const id = `${w.get_gtk_application_id() ?? ''} ${w.get_wm_class() ?? ''} ${w.get_title() ?? ''}`;
            if (exclude && id.includes(exclude))
                continue;
            w.delete(now);
            closed++;
        }
        return closed;
    }
}

function fmtTime(ts) {
    return GLib.DateTime.new_from_unix_local(ts).format('%l:%M %p').trim();
}

function fmtLeft(sec) {
    const h = Math.floor(sec / 3600), m = Math.ceil((sec % 3600) / 60);
    if (h > 0) return m === 60 ? `${h + 1}h` : `${h}h ${m}m`;
    return `${Math.max(1, m)}m`;
}

function readData() {
    try {
        const [ok, bytes] = GLib.file_get_contents(DATA_FILE);
        if (!ok) return null;
        return JSON.parse(new TextDecoder().decode(bytes));
    } catch (e) {
        return null;
    }
}

function readConfig() {
    try {
        const [ok, bytes] = GLib.file_get_contents(CONFIG);
        return ok ? JSON.parse(new TextDecoder().decode(bytes)) : {};
    } catch (e) {
        return {};
    }
}

function run(args) {
    try {
        Gio.Subprocess.new(args, Gio.SubprocessFlags.NONE);
    } catch (e) {
        logError(e, 'prayer-times');
    }
}

export default class PrayerTimesExtension extends Extension {
    enable() {
        this._api = Gio.DBusExportedObject.wrapJSObject(DBUS_IFACE, new ShellApi());
        this._api.export(Gio.DBus.session, '/local/prayerlock/Shell');
        this._button = new PanelMenu.Button(0.0, 'Prayer Times', false);
        const box = new St.BoxLayout({style_class: 'panel-status-menu-box'});
        this._label = new St.Label({text: '…', y_align: Clutter.ActorAlign.CENTER,
            style_class: 'prayer-times-label'});
        box.add_child(this._label);
        this._button.add_child(box);

        this._button.menu.addAction('Play Adhan', () => {
            run(['python3', APP, 'test-adhan', this._currentPrayer ?? 'Dhuhr']);
        });
        this._adhanSwitch = new PopupMenu.PopupSwitchMenuItem('Adhan at prayer times', true);
        this._adhanSwitch.connect('toggled', (_item, on) => run(['python3', APP, 'adhan', on ? 'on' : 'off']));
        this._button.menu.addMenuItem(this._adhanSwitch);
        this._button.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._rows = new PopupMenu.PopupMenuSection();
        this._button.menu.addMenuItem(this._rows);
        this._button.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._stats = new PopupMenu.PopupMenuSection();
        this._button.menu.addMenuItem(this._stats);
        this._button.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._button.menu.addAction('Stop Adhan', () => run(['python3', APP, 'stop-adhan']));
        this._button.menu.addAction('Reopen last prayer screen', () => run(['python3', APP, 'redo']));
        this._button.menu.addAction('Edit settings', () => run(['xdg-open', CONFIG]));
        this._button.menu.addAction('Check for updates', () => run(['python3', APP, 'check-update']));
        this._button.menu.addAction('Prayer history', () => run(['xdg-open', HISTORY]));
        this._button.menu.connect('open-state-changed', (_m, open) => {
            if (!open) return;
            this._update();
            this._adhanSwitch.setToggleState(readConfig().play_adhan !== false);
        });

        Main.panel.addToStatusArea(this.uuid, this._button, 1, 'center');
        this._update();
        this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 20, () => {
            this._update();
            return GLib.SOURCE_CONTINUE;
        });
    }

    disable() {
        this._api?.unexport();
        this._api = null;
        if (this._timer) GLib.source_remove(this._timer);
        this._timer = null;
        this._button?.destroy();
        this._button = null;
        this._label = null;
        this._rows = null;
        this._stats = null;
    }

    _updateStats(st) {
        this._stats.removeAll();
        if (!st) return;
        const pct = (a, b) => b ? `${Math.floor(100 * a / b)}%` : '—';
        const days = n => `${n} day${n === 1 ? '' : 's'}`;
        const lines = [
            `🔥 Streak: ${days(st.streak)}   ·   Best: ${days(st.best_streak)}`,
            `Today: ${st.today.prayed}/5 prayed`,
            `Last 7 days: ${st.week.prayed} prayed · ${pct(st.week.on_time, st.week.answered)} on time` +
                (st.week.excused ? ` · ${st.week.excused} excused` : ''),
            `Last 30 days: ${st.month.prayed} prayed · ${pct(st.month.on_time, st.month.answered)} on time`,
        ];
        const pp = Object.entries(st.per_prayer_30).filter(([, v]) => v.answered >= 3);
        if (pp.length) {
            pp.sort((a, b) => a[1].on_time / a[1].answered - b[1].on_time / b[1].answered);
            const [name, v] = pp[0];
            if (v.on_time < v.answered)
                lines.push(`Needs work: ${name} (${pct(v.on_time, v.answered)} on time)`);
        }
        lines.push(`Total prayed: ${st.all_time_prayed}`);
        for (const l of lines)
            this._stats.addMenuItem(new PopupMenu.PopupMenuItem(l, {reactive: false}));
    }

    _update() {
        const data = readData();
        const now = Math.floor(Date.now() / 1000);
        this._label.remove_style_class_name('prayer-times-soon');
        this._label.remove_style_class_name('prayer-times-now');
        if (!data) {
            this._label.text = 'Prayer Lock not running';
            return;
        }
        const ps = data.prayers;
        // Between adhan and iqamah: show iqamah countdown. Otherwise: next adhan.
        const active = ps.find(p => p.adhan <= now && now < p.iqamah);
        const passed = ps.filter(p => p.adhan <= now);
        this._currentPrayer = passed.length ? passed[passed.length - 1].prayer : 'Isha';
        const next = ps.find(p => p.adhan > now);
        if (active) {
            this._label.text = `${active.prayer} iqamah ${fmtTime(active.iqamah)} · ${fmtLeft(active.iqamah - now)}`;
            this._label.add_style_class_name('prayer-times-now');
        } else if (next) {
            this._label.text = `${next.prayer} ${fmtTime(next.adhan)} · ${fmtLeft(next.adhan - now)}`;
            if (next.adhan - now <= 15 * 60) this._label.add_style_class_name('prayer-times-soon');
        } else {
            this._label.text = 'Prayer times';
        }

        this._updateStats(data.stats);
        this._rows.removeAll();
        const today = GLib.DateTime.new_now_local().format('%Y-%m-%d');
        const head = new PopupMenu.PopupMenuItem(`${data.city}`, {reactive: false});
        this._rows.addMenuItem(head);
        const highlight = active ?? next;
        for (const p of ps.filter(p => p.day === today)) {
            const item = new PopupMenu.PopupMenuItem(
                `${p.prayer.padEnd(8)}  ${p.arabic}    Adhan ${fmtTime(p.adhan)}    Iqamah ${fmtTime(p.iqamah)}`,
                {reactive: false});
            if (highlight && p.day === highlight.day && p.prayer === highlight.prayer) {
                item.label.add_style_class_name('prayer-times-row-next');
                item.setOrnament(PopupMenu.Ornament.DOT);
            } else {
                item.setOrnament(PopupMenu.Ornament.NONE);
            }
            if (p.iqamah < now) item.label.opacity = 140;
            this._rows.addMenuItem(item);
        }
    }
}
