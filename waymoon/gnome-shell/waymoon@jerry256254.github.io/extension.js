import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const TITLE = 'Waymoon';
const WIDTH = 980;
const OUTSIDE_MARGIN = 24;
const BOTTOM_MARGIN = 18;

export default class WaymoonExtension extends Extension {
    enable() {
        this._disabling = false;
        this._windows = new Map();
        this._original = new Map();
        this._docked = new Set();
        this._moving = new Set();
        this._pendingDock = new Set();
        this._createdId = global.display.connect('window-created', (_display, window) => {
            this._add(window);
        });
        this._monitorId = global.display.connect('window-entered-monitor', (_display, window) => {
            if (!this._matches(window))
                return;
            if (this._moving.has(window)) {
                this._pendingDock.add(window);
                return;
            }
            this._docked.add(window);
            this._schedule(window);
        });
        this._grabBeginId = global.display.connect('grab-op-begin', (_display, window, op) => {
            if (op === Meta.GrabOp.MOVING && this._matches(window)) {
                this._docked.delete(window);
                this._moving.add(window);
            }
        });
        this._grabEndId = global.display.connect('grab-op-end', (_display, window, op) => {
            if (op !== Meta.GrabOp.MOVING)
                return;
            this._moving.delete(window);
            if (this._pendingDock.delete(window)) {
                this._docked.add(window);
                this._schedule(window);
            }
        });
        for (const actor of global.get_window_actors())
            this._add(actor.meta_window);
    }

    disable() {
        this._disabling = true;
        global.display.disconnect(this._createdId);
        global.display.disconnect(this._monitorId);
        global.display.disconnect(this._grabBeginId);
        global.display.disconnect(this._grabEndId);
        for (const window of [...this._windows.keys()]) {
            this._restore(window);
            this._remove(window);
        }
        this._windows.clear();
        this._original.clear();
        this._docked.clear();
        this._moving.clear();
        this._pendingDock.clear();
        this._disabling = false;
    }

    _add(window) {
        if (!window || this._windows.has(window))
            return;
        const ids = [
            window.connect('notify::title', () => this._update(window)),
            window.connect('map', () => {
                if (!this._matches(window))
                    return;
                if (this._moving.has(window)) {
                    this._pendingDock.add(window);
                    return;
                }
                this._docked.add(window);
                this._schedule(window);
            }),
            window.connect('size-changed', () => this._schedule(window)),
            window.connect('unmanaging', () => this._remove(window)),
        ];
        this._windows.set(window, ids);
        this._update(window);
    }

    _remove(window) {
        const ids = this._windows.get(window);
        if (!ids)
            return;
        for (const id of ids)
            window.disconnect(id);
        this._windows.delete(window);
        this._original.delete(window);
        this._docked.delete(window);
        this._moving.delete(window);
        this._pendingDock.delete(window);
    }

    _matches(window) {
        return window && window.get_title() === TITLE;
    }

    _schedule(window) {
        GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._update(window);
            return GLib.SOURCE_REMOVE;
        });
    }

    _update(window) {
        if (this._disabling || !this._windows.has(window))
            return;
        if (!this._matches(window)) {
            this._docked.delete(window);
            this._restore(window);
            return;
        }
        const rect = window.get_frame_rect();
        if (rect.width <= 0 || rect.height <= 0)
            return;
        window.make_above();
        if (this._moving.has(window))
            return;
        if (!this._original.has(window)) {
            this._original.set(window, {...rect});
            this._docked.add(window);
        }
        if (!this._docked.has(window))
            return;
        const monitor = Main.layoutManager.monitors[window.get_monitor()];
        if (!monitor)
            return;
        const width = Math.max(320, Math.min(WIDTH, monitor.width - 2 * OUTSIDE_MARGIN));
        const x = monitor.x + Math.round((monitor.width - width) / 2);
        const y = monitor.y + monitor.height - rect.height - BOTTOM_MARGIN;
        if (rect.x !== x || rect.y !== y || rect.width !== width)
            window.move_resize_frame(true, x, y, width, rect.height);
    }

    _restore(window) {
        const rect = this._original.get(window);
        if (!rect)
            return;
        this._original.delete(window);
        window.move_resize_frame(true, rect.x, rect.y, rect.width, rect.height);
        if (window.unmake_above)
            window.unmake_above();
    }
}
