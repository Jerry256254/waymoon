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
        this._createdId = global.display.connect('window-created', (_display, window) => {
            this._add(window);
        });
        this._monitorId = global.display.connect('window-entered-monitor', (_display, window) => {
            this._update(window);
        });
        for (const actor of global.get_window_actors())
            this._add(actor.meta_window);
    }

    disable() {
        this._disabling = true;
        global.display.disconnect(this._createdId);
        global.display.disconnect(this._monitorId);
        for (const window of [...this._windows.keys()]) {
            this._restore(window);
            this._remove(window);
        }
        this._windows.clear();
        this._original.clear();
        this._disabling = false;
    }

    _add(window) {
        if (!window || this._windows.has(window))
            return;
        const ids = [
            window.connect('notify::title', () => this._update(window)),
            window.connect('size-changed', () => this._update(window)),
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
    }

    _matches(window) {
        return window && window.get_title() === TITLE;
    }

    _update(window) {
        if (this._disabling)
            return;
        if (!this._windows.has(window))
            return;
        if (!this._matches(window)) {
            this._restore(window);
            return;
        }
        const monitor = Main.layoutManager.monitors[window.get_monitor()];
        if (!monitor)
            return;
        const rect = window.get_frame_rect();
        if (rect.width <= 0 || rect.height <= 0)
            return;
        if (!this._original.has(window))
            this._original.set(window, {...rect});
        const width = Math.min(WIDTH, monitor.width - 2 * OUTSIDE_MARGIN);
        const x = monitor.x + Math.round((monitor.width - width) / 2);
        const y = monitor.y + monitor.height - rect.height - BOTTOM_MARGIN;
        if (rect.x !== x || rect.y !== y || rect.width !== width)
            window.move_resize_frame(true, x, y, width, rect.height);
        window.make_above();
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
