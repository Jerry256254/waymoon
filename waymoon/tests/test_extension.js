import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const extensionUrl = new URL(
    '../gnome-shell/waymoon@jerry256254.github.io/extension.js',
    import.meta.url,
);
let source = readFileSync(extensionUrl, 'utf8');
source = source
    .replace("import GLib from 'gi://GLib';", 'const GLib = globalThis.GLib;')
    .replace("import Meta from 'gi://Meta';", 'const Meta = globalThis.Meta;')
    .replace(
        "import * as Main from 'resource:///org/gnome/shell/ui/main.js';",
        'const Main = globalThis.Main;',
    )
    .replace(
        "import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';",
        'const Extension = globalThis.Extension;',
    )
    .replace('export default class WaymoonExtension', 'class WaymoonExtension');
source += '\nglobalThis.WaymoonExtension = WaymoonExtension;\n';
assert(!source.includes('\nimport '), 'test could not replace every Shell import');

class SignalEmitter {
    constructor() {
        this.nextId = 1;
        this.handlers = new Map();
    }

    connect(signal, callback) {
        const id = this.nextId++;
        this.handlers.set(id, {signal, callback});
        return id;
    }

    disconnect(id) {
        this.handlers.delete(id);
    }

    emit(signal, ...args) {
        for (const {signal: current, callback} of [...this.handlers.values()]) {
            if (current === signal)
                callback(this, ...args);
        }
    }
}

class FakeWindow extends SignalEmitter {
    constructor(title = 'Waymoon') {
        super();
        this.title = title;
        this.rect = {x: 100, y: 100, width: 980, height: 76};
        this.moves = [];
        this.above = 0;
        this.unabove = 0;
    }

    get_title() {
        return this.title;
    }

    get_monitor() {
        return 0;
    }

    get_frame_rect() {
        return {...this.rect};
    }

    move_resize_frame(_userOp, x, y, width, height) {
        this.moves.push({x, y, width, height});
        this.rect = {x, y, width, height};
    }

    make_above() {
        this.above++;
    }

    unmake_above() {
        this.unabove++;
    }
}

const display = new SignalEmitter();
const window = new FakeWindow();
const other = new FakeWindow('Other');
const actors = [{meta_window: window}];
const sandbox = {
    console,
    Main: {layoutManager: {monitors: [{x: 0, y: 0, width: 1920, height: 1080}]}},
    Extension: class {},
    GLib: {
        PRIORITY_DEFAULT_IDLE: 0,
        SOURCE_REMOVE: false,
        idle_add: (_priority, callback) => {
            callback();
            return 1;
        },
    },
    Meta: {GrabOp: {MOVING: 1}},
    global: {
        display,
        get_window_actors: () => actors,
    },
};
vm.createContext(sandbox);
vm.runInContext(source, sandbox, {filename: 'extension.js'});

const extension = new sandbox.WaymoonExtension();
extension.enable();
assert.deepEqual(window.rect, {x: 470, y: 986, width: 980, height: 76});
assert.equal(window.above, 1, 'dock must be always above');

window.rect = {...window.rect, height: 100};
window.emit('size-changed');
assert.deepEqual(window.rect, {x: 470, y: 962, width: 980, height: 100});

display.emit('grab-op-begin', window, 1);
const movesBeforeDrag = window.moves.length;
const aboveBeforeDrag = window.above;
window.rect = {x: 120, y: 240, width: 980, height: 120};
window.emit('size-changed');
assert.equal(window.moves.length, movesBeforeDrag, 'extension fought a manual drag');
assert.deepEqual(window.rect, {x: 120, y: 240, width: 980, height: 120});
assert(window.above > aboveBeforeDrag, 'manual window lost always-above');

display.emit('grab-op-end', window, 1);
window.emit('map');
assert.deepEqual(window.rect, {x: 470, y: 942, width: 980, height: 120});

display.emit('grab-op-begin', window, 1);
window.rect = {...window.rect, x: 50, y: 50};
const movesBeforeMonitorDrag = window.moves.length;
const rectBeforeMonitorDrag = {...window.rect};
display.emit('window-entered-monitor', window);
assert.equal(window.moves.length, movesBeforeMonitorDrag, 'monitor crossing yanked an active drag');
assert.deepEqual(window.rect, rectBeforeMonitorDrag);
display.emit('grab-op-end', window, 1);
assert.deepEqual(window.rect, {x: 470, y: 942, width: 980, height: 120});

sandbox.Main.layoutManager.monitors[0].width = 1024;
window.emit('map');
assert.deepEqual(window.rect, {x: 24, y: 942, width: 976, height: 120});
sandbox.Main.layoutManager.monitors[0].width = 1920;
window.emit('map');
assert.deepEqual(window.rect, {x: 470, y: 942, width: 980, height: 120});

const lateWindow = new FakeWindow();
lateWindow.rect = {x: 200, y: 200, width: 980, height: 76};
display.emit('grab-op-begin', lateWindow, 1);
display.emit('window-created', lateWindow);
assert.equal(lateWindow.moves.length, 0, 'first sight during a drag moved the window');
assert.equal(extension._original.has(lateWindow), false, 'mid-drag rect became restore geometry');
assert.equal(extension._docked.has(lateWindow), false, 'first sight re-docked an active drag');
assert.equal(lateWindow.above, 1, 'first-sight drag window was not kept above');
display.emit('grab-op-end', lateWindow, 1);
lateWindow.emit('size-changed');
assert.deepEqual(lateWindow.rect, {x: 470, y: 986, width: 980, height: 76});

display.emit('window-created', other);
assert.equal(other.moves.length, 0, 'extension moved a non-Waymoon window');

extension.disable();
assert.deepEqual(window.rect, {x: 100, y: 100, width: 980, height: 76});
assert.equal(window.unabove, 1);
assert.deepEqual(lateWindow.rect, {x: 200, y: 200, width: 980, height: 76});
assert.equal(lateWindow.unabove, 1);
assert.equal(display.handlers.size, 0, 'global signals leaked after disable');
assert.equal(window.handlers.size, 0, 'window signals leaked after disable');
assert.equal(lateWindow.handlers.size, 0, 'late window signals leaked after disable');
assert.equal(other.handlers.size, 0, 'other window signals leaked after disable');

console.log('Waymoon extension dock logic: OK');
