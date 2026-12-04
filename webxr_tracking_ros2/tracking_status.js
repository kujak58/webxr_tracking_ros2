/* SPDX-License-Identifier: MIT
 * Vuer 0.2.0 keeps the last head/controller matrices when a pose is lost.
 * Observe WebXR availability and send it on the existing Vuer socket.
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
        const overlay = document.getElementById("webxr-display");
        const passthrough = document.getElementById("webxr-passthrough");
        const browser = document.getElementById("webxr-browser");
        const status = document.getElementById("webxr-display-status");
        const vuerRoot = document.getElementById("root");
        let nativeButton;
        let session;
        let available = false;
        let opening = false;

        function update() {
            passthrough.disabled = !available || !nativeButton?.isConnected || opening || !!session;
            passthrough.setAttribute("aria-pressed", String(!!session));
            browser.setAttribute("aria-pressed", String(!session));
            browser.disabled = opening;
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
        passthrough.addEventListener("click", () => nativeButton?.click());
        browser.addEventListener("click", async () => {
            try {
                if (session) await session.end();
                setMessage("");
            } catch {
                setMessage("パススルーを終了できませんでした。");
            }
        });
        overlay.querySelector("nav").addEventListener("beforexrselect", event => event.preventDefault());

        Promise.resolve(xr?.isSessionSupported("immersive-ar")).then(supported => {
            available = Boolean(supported);
            if (!available) setMessage("このブラウザではパススルーを利用できません。");
            update();
        }).catch(() => setMessage("パススルーの対応状況を取得できませんでした。"));

        return {
            overlay,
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
        };
    }

    const endpoint = new URL(wsUrl).href;
    const send = WebSocket.prototype.send;
    let socket;
    let lastMask = -1;
    let lastSent = -Infinity;
    WebSocket.prototype.send = function (data) {
        if (socket !== this && (this.url === endpoint || this.url.startsWith(endpoint + "?"))) {
            socket = this;
            lastMask = -1;
        }
        return send.call(this, data);
    };

    // MessagePack {etype: "XR_TRACKING_STATUS", ts: float64, value: uint5}.
    const encoder = new TextEncoder();
    const fixstr = text => [0xa0 + text.length, ...encoder.encode(text)];
    const prefix = [
        0x83, ...fixstr("etype"), ...fixstr("XR_TRACKING_STATUS"),
        ...fixstr("ts"), 0xcb,
    ];
    const suffix = fixstr("value");

    function report(mask, now = performance.now()) {
        if (socket?.readyState !== WebSocket.OPEN || socket.bufferedAmount > 65536) return;
        if (mask === lastMask && now - lastSent < 100) return;
        const message = new Uint8Array(prefix.length + 8 + suffix.length + 1);
        message.set(prefix);
        new DataView(message.buffer).setFloat64(prefix.length, Date.now() / 1000);
        message.set(suffix, prefix.length + 8);
        message[message.length - 1] = mask;
        send.call(socket, message);
        lastMask = mask;
        lastSent = now;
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
            const optionalFeatures = new Set(options?.optionalFeatures);
            if (!options?.requiredFeatures?.includes("dom-overlay")) optionalFeatures.add("dom-overlay");
            options = {...options, optionalFeatures: [...optionalFeatures], domOverlay: {root: display.overlay}};
            display.setMessage("");
            display.setOpening(true);
        }
        try {
            const session = await requestSession.call(this, mode, options);
            observe(session);
            display?.setSession(session);
            return session;
        } catch (error) {
            display?.setMessage("パススルーを開始できませんでした。");
            throw error;
        } finally {
            display?.setOpening(false);
        }
    };
})();
