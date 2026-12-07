// The page reloads when the bridge comes back, and does nothing when Vuer
// has reconnected by itself.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const script = fs.readFileSync(process.argv[2], "utf8");

function page() {
    const state = {now: 0, up: false, reloads: 0, polls: 0, tick: undefined, cleared: false};
    class WebSocket {
        static OPEN = 1;
        readyState = 1;
        url = "wss://xr.example:8012/?protocol=2";
        listeners = {};
        addEventListener(type, handler) { this.listeners[type] = handler; }
        send() {}
        close() { this.readyState = 3; this.listeners.close?.(); }
    }
    vm.runInNewContext(script, {
        navigator: {xr: {requestSession: async () => ({})}},
        location: {search: "?ws=wss%3A%2F%2Fxr.example%3A8012%2F", reload: () => { state.reloads++; }},
        document: {addEventListener() {}},
        performance: {now: () => state.now},
        setInterval: handler => { state.tick = handler; return 1; },
        clearInterval: () => { state.cleared = true; },
        fetch: async () => {
            state.polls++;
            if (!state.up) throw new TypeError("Failed to fetch");
            return {ok: true};
        },
        URL, URLSearchParams, TextEncoder, WebSocket, DOMException,
    });
    state.connect = () => {
        const socket = new WebSocket();
        socket.send(null); // Vuer's first send (INIT) on a new socket
        return socket;
    };
    state.poll = async ms => {
        state.now = ms;
        await state.tick();
    };
    return state;
}

(async () => {
    // The bridge restarts: no reload while it is down, reload once it answers.
    let p = page();
    p.connect().close();
    assert.ok(p.tick, "closing the socket starts polling");
    await p.poll(500);
    await p.poll(1000);
    assert.equal(p.reloads, 0, "no reload while the bridge is down");
    p.up = true;
    await p.poll(1500);
    assert.equal(p.reloads, 1);
    assert.ok(p.cleared);

    // Vuer reconnects by itself first: no reload, polling stops.
    p = page();
    p.connect().close();
    await p.poll(500);
    p.connect();
    p.up = true;
    await p.poll(1000);
    await p.poll(1500);
    assert.equal(p.reloads, 0);
    assert.ok(p.cleared);
    assert.equal(p.polls, 1, "no more polls after Vuer reconnected");
    console.log("reconnect: ok");
})().catch(error => { console.error(error); process.exitCode = 1; });
