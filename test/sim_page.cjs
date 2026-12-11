// The page's Sim button: it tells the bridge before entering XR, and the
// bridge's XR_END_SESSION message ends the session.
// Usage: node sim_page.cjs tracking_status.js <hex of a packed XR_END_SESSION event>
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const endEvent = Buffer.from(process.argv[3], "hex");
const tick = () => new Promise(resolve => setImmediate(resolve));

function button(id) {
    return {
        id, disabled: true, hidden: false, listeners: {},
        addEventListener(type, handler) { this.listeners[type] = handler; },
        click() { this.listeners.click?.(); },
    };
}
const start = button("webxr-start");
const sim = button("webxr-sim");
const status = {textContent: "", hidden: true};
let ready;
let sessions = 0;
let ends = 0;

function newSession() {
    const listeners = {};
    sessions += 1;
    return {
        visibilityState: "visible",
        inputSources: [],
        addEventListener(type, handler) { (listeners[type] ??= []).push(handler); },
        requestAnimationFrame() {},
        requestReferenceSpace: () => Promise.resolve({addEventListener() {}}),
        end() {
            ends += 1;
            for (const handler of listeners.end ?? []) handler();
            return Promise.resolve();
        },
    };
}
const xr = {
    isSessionSupported: async mode => mode === "immersive-ar",
    requestSession: async () => newSession(),
};
// Vuer's own entry point: its click requests the session.
const native = {
    textContent: "Pass-through", isConnected: true,
    previousElementSibling: {textContent: "Virtual Reality"},
    parentElement: {dataset: {}},
    click() { xr.requestSession("immersive-ar"); },
};
class WebSocket {
    static OPEN = 1;
    readyState = 1;
    bufferedAmount = 0;
    url = "wss://xr.example:8012/?protocol=2";
    listeners = {};
    addEventListener(type, handler) { this.listeners[type] = handler; }
    send(data) {
        if (data) process.stdout.write(Buffer.from(data).toString("hex") + "\n");
    }
}
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
    navigator: {xr}, location: {search: "?ws=wss%3A%2F%2Fxr.example%3A8012%2F"},
    document: {
        addEventListener(type, handler) { if (type === "DOMContentLoaded") ready = handler; },
        getElementById: id => ({
            "webxr-start": start, "webxr-sim": sim, "webxr-display-status": status,
            root: {querySelectorAll: () => [native]},
        })[id],
    },
    MutationObserver: class { observe() {} },
    performance: {now: () => 0}, URL, URLSearchParams, TextEncoder, WebSocket, DOMException,
    Blob, ArrayBuffer, Uint8Array, DataView, setInterval, clearInterval,
});

(async () => {
    const socket = new WebSocket();
    socket.send(null); // captures Vuer's socket
    ready();
    await tick();
    assert.equal(sim.disabled, false);

    sim.click();
    await tick();
    assert.equal(sessions, 1);
    assert.equal(sim.disabled, true);

    // Larger messages are Vuer's own, even if they contain the marker.
    const padded = Buffer.concat([endEvent, Buffer.alloc(200)]);
    await socket.listeners.message({data: new Blob([padded])});
    await tick();
    assert.equal(ends, 0);

    await socket.listeners.message({data: new Blob([endEvent])});
    await tick();
    assert.equal(ends, 1);
    assert.equal(start.disabled, false);

    start.click();
    await tick();
    assert.equal(sessions, 2);
    await socket.listeners.message({data: endEvent.buffer.slice(
        endEvent.byteOffset, endEvent.byteOffset + endEvent.length)});
    await tick();
    assert.equal(ends, 2);
})().catch(error => { console.error(error); process.exitCode = 1; });
