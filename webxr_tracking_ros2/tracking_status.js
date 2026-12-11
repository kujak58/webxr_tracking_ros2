/* SPDX-License-Identifier: MIT
 * Vuer 0.2.0 keeps the last head/controller matrices when a pose is lost.
 * Observe WebXR availability and send it on the existing Vuer socket.
 * Reload the page when the bridge comes back after a restart.
 * Sim: tell the bridge to show the robot, and end the session when it asks.
 */
(() => {
    const wsUrl = new URLSearchParams(location.search).get("ws");
    const xr = navigator.xr;
    let display;
    document.addEventListener("DOMContentLoaded", () => {
        display = setupDisplay();
    }, {once: true});
    if (!wsUrl || !xr) return;

    function setupDisplay() {
        const start = document.getElementById("webxr-start");
        const sim = document.getElementById("webxr-sim");
        const status = document.getElementById("webxr-display-status");
        const vuerRoot = document.getElementById("root");
        let nativeButton;
        let session;
        let available = false;
        let opening = false;

        function update() {
            start.disabled = !available || !nativeButton?.isConnected || opening || !!session;
            if (sim) sim.disabled = start.disabled;
        }

        function setMessage(message) {
            status.textContent = message;
            status.hidden = !message;
        }

        // Delegate the user's tap to Vuer's own AR entry point so its renderer
        // can attach to the WebXR session. Keep that toolbar out of the UI.
        function findNativeButton() {
            if (nativeButton?.isConnected) return;
            nativeButton = Array.from(vuerRoot.querySelectorAll("button")).find(button =>
                button.textContent.trim() === "Pass-through" &&
                button.previousElementSibling?.textContent.trim() === "Virtual Reality"
            );
            if (nativeButton) nativeButton.parentElement.dataset.webxrNativeModes = "";
            update();
        }

        new MutationObserver(findNativeButton).observe(vuerRoot, {childList: true, subtree: true});
        findNativeButton();
        // The session ends from the Quest system menu, or from Sim's Back
        // button: Quest Browser shows no DOM overlay in immersive-ar, so a
        // page button could not be reached.
        function enter(withSim) {
            if (wsUrl && xr) {  // otherwise the socket code below never ran
                simRequested = withSim;
                reportSim();
            }
            nativeButton?.click();
        }
        start.addEventListener("click", () => enter(false));
        sim?.addEventListener("click", () => enter(true));

        Promise.resolve(xr?.isSessionSupported("immersive-ar")).then(supported => {
            available = Boolean(supported);
            if (!available) setMessage("This browser does not support passthrough.");
            update();
        }).catch(() => setMessage("Could not check passthrough support."));

        return {
            setMessage,
            setOpening(value) {
                opening = value;
                update();
            },
            setSession(value) {
                session = value;
                value.addEventListener("end", () => {
                    session = undefined;
                    update();
                }, {once: true});
                update();
            },
            endSession() {
                session?.end().catch(() => {});
            },
        };
    }

    const endpoint = new URL(wsUrl).href;
    const send = WebSocket.prototype.send;
    let socket;
    let lastMask = -1;
    let lastSent = -Infinity;
    let simRequested = false;
    WebSocket.prototype.send = function (data) {
        if (socket !== this && (this.url === endpoint || this.url.startsWith(endpoint + "?"))) {
            socket = this;
            lastMask = -1;
            this.addEventListener("close", () => {
                if (socket === this) watchReconnect(this);
            });
            this.addEventListener("message", event => {
                if (socket === this) checkEndSession(event.data);
            });
        }
        return send.call(this, data);
    };

    // Vuer retries 5 times over about 30 s with growing gaps, and then gives
    // up. Once the socket closes, poll the bridge and reload as soon as it
    // answers, unless Vuer has reconnected by then. A reload also ends a
    // running XR session: press Tele-Operation again.
    const RECONNECT_POLL_MS = 500;
    let watching = false;

    function watchReconnect(closed) {
        if (watching) return;
        watching = true;
        display?.setMessage("Lost the bridge. Waiting for it to come back…");
        let busy = false;
        const timer = setInterval(async () => {
            if (busy) return;
            if (socket !== closed && socket?.readyState === WebSocket.OPEN) {
                clearInterval(timer);
                watching = false;
                display?.setMessage("");
                return;
            }
            busy = true;
            let up = false;
            try {
                up = (await fetch("/tracking-status.js", {cache: "no-store"})).ok;
            } catch {
                up = false;
            }
            busy = false;
            if (up) {
                clearInterval(timer);
                location.reload();
            }
        }, RECONNECT_POLL_MS);
    }

    // MessagePack {etype: <name>, ts: float64, value: uint5}.
    const encoder = new TextEncoder();
    const fixstr = text => [0xa0 + text.length, ...encoder.encode(text)];
    const suffix = fixstr("value");

    function packEvent(etype, value) {
        const prefix = [0x83, ...fixstr("etype"), ...fixstr(etype), ...fixstr("ts"), 0xcb];
        const message = new Uint8Array(prefix.length + 8 + suffix.length + 1);
        message.set(prefix);
        new DataView(message.buffer).setFloat64(prefix.length, Date.now() / 1000);
        message.set(suffix, prefix.length + 8);
        message[message.length - 1] = value;
        return message;
    }

    function report(mask, now = performance.now()) {
        if (socket?.readyState !== WebSocket.OPEN || socket.bufferedAmount > 65536) return;
        if (mask === lastMask && now - lastSent < 100) return;
        send.call(socket, packEvent("XR_TRACKING_STATUS", mask));
        lastMask = mask;
        lastSent = now;
    }

    function reportSim() {
        if (socket?.readyState === WebSocket.OPEN) {
            send.call(socket, packEvent("XR_SIM_MODE", simRequested ? 1 : 0));
        }
    }

    // The bridge's request to end the session: a small message whose etype is
    // XR_END_SESSION. Vuer's own messages are larger or carry other types.
    const endMarker = [...fixstr("etype"), ...fixstr("XR_END_SESSION")];
    const END_MESSAGE_MAX = 128;

    function hasMarker(bytes) {
        search: for (let i = 0; i + endMarker.length <= bytes.length; i++) {
            for (let j = 0; j < endMarker.length; j++) {
                if (bytes[i + j] !== endMarker[j]) continue search;
            }
            return true;
        }
        return false;
    }

    async function checkEndSession(data) {
        let bytes;
        if (data instanceof ArrayBuffer) {
            if (data.byteLength > END_MESSAGE_MAX) return;
            bytes = new Uint8Array(data);
        } else if (typeof Blob !== "undefined" && data instanceof Blob) {
            if (data.size > END_MESSAGE_MAX) return;
            bytes = new Uint8Array(await data.arrayBuffer());
        } else {
            return;
        }
        if (hasMarker(bytes)) display?.endSession();
    }

    function observe(session) {
        let ended = false;
        let referenceSpace;
        let mask = 0;
        let sampledAt = -Infinity;
        const handSpaces = new WeakMap();
        const matrices = new Float32Array(25 * 16);

        function hasHand(frame, hand) {
            let joints = handSpaces.get(hand);
            if (!joints) {
                joints = Array.from(hand.values());
                handSpaces.set(hand, joints);
            }
            if (joints.length !== 25) return false;
            if (frame.fillPoses) return frame.fillPoses(joints, referenceSpace, matrices);
            return joints.every(joint => frame.getJointPose(joint, referenceSpace));
        }

        function available(frame) {
            const viewer = frame.getViewerPose(referenceSpace);
            let result = viewer ? 1 : 0;
            for (const input of session.inputSources) {
                const {hand, handedness, gamepad, targetRaySpace, targetRayMode} = input;
                if (handedness !== "left" && handedness !== "right") continue;
                const side = handedness === "left" ? 0 : 1;
                if (hand && hasHand(frame, hand)) result |= 2 << side;
                if (!hand && gamepad?.buttons.length >= 6 && targetRayMode === "tracked-pointer") {
                    const pose = frame.getPose(targetRaySpace, referenceSpace);
                    if (pose) result |= 8 << side;
                }
            }
            return result;
        }

        function sample(now, frame) {
            if (ended) return;
            session.requestAnimationFrame(sample);
            if (now - sampledAt < 1000 / 60) return;
            sampledAt = now;
            try {
                mask = referenceSpace && session.visibilityState !== "hidden" ? available(frame) : 0;
            } catch {
                mask = 0;
            }
            report(mask);
        }

        function invalidate() {
            mask = 0;
            sampledAt = -Infinity;
            report(mask);
        }

        session.addEventListener("end", () => {
            ended = true;
            invalidate();
            simRequested = false;
            reportSim();
        }, {once: true});
        session.addEventListener("visibilitychange", invalidate);
        session.addEventListener("inputsourceschange", () => { sampledAt = -Infinity; });
        session.requestReferenceSpace("local-floor").then(space => {
            referenceSpace = space;
            space.addEventListener("reset", invalidate);
        }).catch(() => invalidate());
        session.requestAnimationFrame(sample);
    }

    const requestSession = xr.requestSession;
    xr.requestSession = async function (mode, options) {
        if (mode === "immersive-vr") {
            throw new DOMException("Only immersive AR is available.", "NotSupportedError");
        }
        if (mode !== "immersive-ar") return requestSession.call(this, mode, options);

        if (display) {
            display.setMessage("");
            display.setOpening(true);
        }
        try {
            const session = await requestSession.call(this, mode, options);
            observe(session);
            display?.setSession(session);
            reportSim();
            return session;
        } catch (error) {
            display?.setMessage("Could not start passthrough.");
            simRequested = false;
            reportSim();
            throw error;
        } finally {
            display?.setOpening(false);
        }
    };
})();
