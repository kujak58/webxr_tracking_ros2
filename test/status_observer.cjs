const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

let now = 0;
let callback;
const listeners = new Map();
const referenceSpace = {addEventListener() {}};
const session = {
    visibilityState: "visible",
    addEventListener(type, handler) { listeners.set(type, handler); },
    requestAnimationFrame(handler) { callback = handler; },
    requestReferenceSpace(type) { assert.equal(type, "local-floor"); return Promise.resolve(referenceSpace); },
    inputSources: [
        {handedness: "left", hand: new Map(Array.from({length: 25}, (_, i) => [i, {}]))},
        {handedness: "right", gamepad: {buttons: Array(6)}, targetRayMode: "tracked-pointer",
            targetRaySpace: {}},
    ],
};
class WebSocket {
    static OPEN = 1;
    readyState = 1;
    bufferedAmount = 0;
    url = "wss://xr.example:8012/?protocol=2";
    addEventListener() {}
    send(data) {
        if (data) process.stdout.write(Buffer.from(data).toString("hex") + "\n");
    }
}
const requestedModes = [];
const xr = {requestSession: async mode => { requestedModes.push(mode); return session; }};
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
    navigator: {xr}, location: {search: "?ws=wss%3A%2F%2Fxr.example%3A8012%2F"},
    document: {addEventListener() {}},
    performance: {now: () => now}, URL, URLSearchParams, TextEncoder, WebSocket, DOMException,
});

(async () => {
    const socket = new WebSocket();
    socket.send(null); // The first Vuer send captures its actual protocol-2 socket.
    await assert.rejects(xr.requestSession("immersive-vr"), {name: "NotSupportedError"});
    await xr.requestSession("immersive-ar");
    assert.deepEqual(requestedModes, ["immersive-ar"]);
    const frame = {
        getViewerPose(space) { assert.equal(space, referenceSpace); return {}; },
        fillPoses(joints) { assert.equal(joints.length, 25); return true; },
        getPose() { return {}; },
    };
    function tick(ms) { now = ms; callback(now, frame); }
    tick(0);
    tick(50); // Identical valid state inside the heartbeat interval.
    tick(110);
    frame.fillPoses = () => false;
    frame.getPose = () => null;
    tick(130); // Partial left hand and lost right controller.
    session.visibilityState = "hidden";
    listeners.get("visibilitychange")();
    session.visibilityState = "visible";
    tick(155);
    listeners.get("end")();
    tick(200);
})().catch(error => { console.error(error); process.exitCode = 1; });
