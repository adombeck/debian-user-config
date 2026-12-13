// Adapt the desktop when the Dell U2722DE shows two laptops side by side
// ("PIP mode"), which halves the width available to each of them:
//
// - keep the laptop screen off, if it was off before
// - maximize windows which were tiled to the left or right half, and put them
//   back afterwards
// - make Guake use the full width
//
// This reacts to the display changes, so it doesn't matter whether the mode was
// switched by this laptop, the other one or the monitor's menu.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const MONITOR = 'DELL U2722DE';
const PIP_WIDTH = 1280;
// The monitor and GNOME report several changes while switching modes
const SETTLE_MS = 2000;
const SNAPSHOT_MS = 2000;
// Time for windows to adapt to a new display configuration
const WINDOWS_MS = 1500;
const UNMAXIMIZE_MS = 500;
const GUAKE_PIP_WIDTH = 100;
// ApplyMonitorsConfig method which doesn't save the configuration, so that the
// saved ones are kept
const TEMPORARY = 1;

function displayConfig(method, parameters) {
    return new Promise((resolve, reject) => {
        Gio.DBus.session.call(
            'org.gnome.Mutter.DisplayConfig',
            '/org/gnome/Mutter/DisplayConfig',
            'org.gnome.Mutter.DisplayConfig',
            method, parameters, null, Gio.DBusCallFlags.NONE, -1, null,
            (connection, result) => {
                try {
                    resolve(connection.call_finish(result));
                } catch (error) {
                    reject(error);
                }
            });
    });
}

export default class PipLayoutExtension extends Extension {
    #stateFile;
    #state;
    #timeouts = new Set();
    #settleId = 0;
    #monitorsChangedId = 0;
    #snapshotId = 0;
    // The Dell monitor while it's connected and not in PIP mode
    #fullMonitor = null;
    // Whether the displays still have to be checked for the first time
    #startup = true;

    enable() {
        this.#startup = true;
        this.#stateFile = GLib.build_filenamev(
            [GLib.get_user_state_dir(), 'pip-layout.json']);
        this.#state = this.#loadState();
        this.#monitorsChangedId = global.backend.get_monitor_manager().connect(
            'monitors-changed', () => this.#scheduleUpdate());
        this.#snapshotId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, SNAPSHOT_MS, () => {
            this.#snapshot();
            return GLib.SOURCE_CONTINUE;
        });
        this.#scheduleUpdate();
    }

    disable() {
        global.backend.get_monitor_manager().disconnect(this.#monitorsChangedId);
        GLib.source_remove(this.#snapshotId);
        for (const id of this.#timeouts)
            GLib.source_remove(id);
        this.#timeouts.clear();
        this.#settleId = 0;
        this.#fullMonitor = null;
    }

    #later(ms, callback) {
        const id = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
            this.#timeouts.delete(id);
            callback();
            return GLib.SOURCE_REMOVE;
        });
        this.#timeouts.add(id);
        return id;
    }

    #loadState() {
        const defaults = {pip: false, laptopOff: true, guakeWidth: null, windows: []};
        try {
            const [, contents] = GLib.file_get_contents(this.#stateFile);
            return {...defaults, ...JSON.parse(new TextDecoder().decode(contents))};
        } catch {
            return defaults;
        }
    }

    #saveState() {
        GLib.mkdir_with_parents(GLib.path_get_dirname(this.#stateFile), 0o700);
        GLib.file_set_contents(this.#stateFile, JSON.stringify(this.#state));
    }

    #scheduleUpdate() {
        // Don't take snapshots of windows while the displays are changing
        this.#fullMonitor = null;
        if (this.#settleId && this.#timeouts.delete(this.#settleId))
            GLib.source_remove(this.#settleId);
        this.#settleId = this.#later(SETTLE_MS, () => {
            this.#settleId = 0;
            this.#update().catch(error => console.error(`pip-layout: ${error.message}`));
        });
    }

    async #getDisplays() {
        const reply = await displayConfig('GetCurrentState', null);
        const [serial, monitors, logicalMonitors] = reply.recursiveUnpack();
        let dell = null;
        let laptop = null;
        for (const [[connector, , product], modes, properties] of monitors) {
            const logical = logicalMonitors.find(
                l => l[5].some(([c]) => c === connector));
            const mode = modes.find(m => m[6]['is-current']);
            const monitor = {connector, logical, mode};
            if (product === MONITOR)
                dell = monitor;
            else if (properties['is-builtin'])
                laptop = monitor;
        }
        return {serial, dell, laptop};
    }

    async #update() {
        const {serial, dell, laptop} = await this.#getDisplays();
        // Unplugged while in PIP mode: the windows are still maximized
        if (!dell && this.#state.pip) {
            this.#startup = false;
            this.#leavePip();
            return;
        }
        // The monitor disappears for a moment while it switches modes
        if (!dell?.mode || !dell.logical)
            return;

        const [, width] = dell.mode;
        const pip = width === PIP_WIDTH;
        const laptopOn = Boolean(laptop?.logical);

        if (!pip) {
            const [x, y] = dell.logical;
            this.#fullMonitor = {x, y};
            this.#state.laptopOff = !laptopOn;
        }

        const startup = this.#startup;
        this.#startup = false;

        if (pip === this.#state.pip) {
            this.#saveState();
            // After a reboot in PIP mode, GNOME turns on the laptop screen
            // although the mode didn't change
            if (startup && pip && this.#state.laptopOff && laptopOn)
                await this.#useOnly(serial, dell);
            return;
        }
        this.#state.pip = pip;
        this.#saveState();

        if (pip) {
            if (this.#state.laptopOff && laptopOn)
                await this.#useOnly(serial, dell);
            this.#later(WINDOWS_MS, () => this.#maximizeTiled());
            this.#widenGuake();
        } else {
            this.#leavePip();
        }
    }

    #leavePip() {
        this.#state.pip = false;
        this.#saveState();
        // The next snapshot replaces the list, so keep it
        const {windows} = this.#state;
        this.#later(WINDOWS_MS, () => this.#restoreTiled(windows));
        this.#restoreGuake();
    }

    // Disable all other displays
    async #useOnly(serial, {connector, mode}) {
        const [modeId, , , , preferredScale] = mode;
        await displayConfig('ApplyMonitorsConfig', new GLib.Variant(
            '(uua(iiduba(ssa{sv}))a{sv})',
            [serial, TEMPORARY,
                [[0, 0, preferredScale, 0, true, [[connector, modeId, {}]]]],
                {}]));
    }

    #windows() {
        return global.display.list_all_windows()
            .filter(w => w.get_window_type() === Meta.WindowType.NORMAL);
    }

    // Remember which windows are tiled, because they are already resized when
    // we learn that the monitor switched to PIP mode
    #snapshot() {
        if (!this.#fullMonitor || this.#state.pip)
            return;

        const tiled = [];
        for (const window of this.#windows()) {
            // Tiled windows are maximized vertically only
            if (window.get_maximize_flags() !== Meta.MaximizeFlags.VERTICAL)
                continue;
            const monitor = global.display.get_monitor_geometry(window.get_monitor());
            if (monitor.x !== this.#fullMonitor.x || monitor.y !== this.#fullMonitor.y)
                continue;

            const area = window.get_work_area_current_monitor();
            const {x, width} = window.get_frame_rect();
            const left = x === area.x;
            if (!left && x + width !== area.x + area.width)
                continue;
            tiled.push({id: window.get_id(), left, fraction: width / area.width});
        }

        if (JSON.stringify(tiled) !== JSON.stringify(this.#state.windows)) {
            this.#state.windows = tiled;
            this.#saveState();
        }
    }

    #maximizeTiled() {
        const ids = new Set(this.#state.windows.map(w => w.id));
        for (const window of this.#windows()) {
            if (ids.has(window.get_id()) && window.can_maximize())
                window.maximize();
        }
    }

    #restoreTiled(windows) {
        const saved = new Map(windows.map(w => [w.id, w]));
        for (const window of this.#windows()) {
            const tile = saved.get(window.get_id());
            // Leave windows alone which were unmaximized in the meantime
            if (!tile || !window.is_maximized())
                continue;

            window.unmaximize();
            this.#later(UNMAXIMIZE_MS, () => {
                const area = window.get_work_area_current_monitor();
                const width = Math.round(area.width * tile.fraction);
                const x = tile.left ? area.x : area.x + area.width - width;
                window.move_resize_frame(true, x, area.y, width, area.height);
                window.set_maximize_flags(Meta.MaximizeFlags.VERTICAL);
            });
        }
    }

    #guakeSettings() {
        const schema = Gio.SettingsSchemaSource.get_default().lookup('guake.general', true);
        return schema ? new Gio.Settings({settings_schema: schema}) : null;
    }

    #widenGuake() {
        const settings = this.#guakeSettings();
        if (!settings)
            return;
        const width = settings.get_int('window-width');
        if (width === GUAKE_PIP_WIDTH)
            return;
        this.#state.guakeWidth = width;
        this.#saveState();
        settings.set_int('window-width', GUAKE_PIP_WIDTH);
    }

    #restoreGuake() {
        const settings = this.#guakeSettings();
        // Keep a width which was changed in the meantime
        if (settings && this.#state.guakeWidth &&
            settings.get_int('window-width') === GUAKE_PIP_WIDTH)
            settings.set_int('window-width', this.#state.guakeWidth);
        this.#state.guakeWidth = null;
        this.#saveState();
    }
}
