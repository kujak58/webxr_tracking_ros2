import asyncio
import shutil
import socket
import ssl
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("vuer")
from aiohttp import ClientSession, WSServerHandshakeError
from vuer.protocol import pack_event, unpack_event

from webxr_tracking_ros2.network import resolve_network


@pytest.mark.skipif(not shutil.which("openssl"), reason="openssl is needed for the TLS integration test")
def test_real_vuer_https_and_wss(tmp_path):
    cert = tmp_path / "test.crt"
    key = tmp_path / "test.key"
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", key, "-out", cert,
    ], check=True, capture_output=True)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    network = resolve_network("local", "127.0.0.1", port, "127.0.0.1")
    origin, url = network.origin, network.url
    child = """
import asyncio
import json
import sys
from webxr_tracking_ros2.network import resolve_network, tls_context
from webxr_tracking_ros2.server import make_server, serve
from webxr_tracking_ros2.tracking import Tracking

directory, port = sys.argv[1:]
def data(topic, pose, stamp):
    print("DATA", json.dumps([topic, pose.position, stamp]), flush=True)
def status(topic, value):
    print("STATUS", topic, value, flush=True)
tracking = Tracking(0.5, data, status)
network = resolve_network("local", "127.0.0.1", int(port), "127.0.0.1")
tls = tls_context("local", directory + "/test.crt", directory + "/test.key")
app = make_server(network=network, fps=30, input_mode="both", tracking=tracking,
                  clock=lambda: "receive-time")
asyncio.run(serve(app, network, tls, qr_code=True))
"""

    async def check():
        context = ssl.create_default_context(cafile=str(cert))
        async with ClientSession() as client:
            for _ in range(100):
                try:
                    async with client.get(url, ssl=context) as response:
                        assert response.status == 200
                        page = await response.text()
                        policy = response.headers["Content-Security-Policy"]
                        assert "unicode-font-resolver" in policy and "mujoco" not in policy
                        assert 'src="/tracking-status.js"' in page
                        assert "Tele-Operation</button>" in page
                        assert "ブラウザ表示" not in page
                    break
                except OSError:
                    await asyncio.sleep(0.05)
            else:
                pytest.fail("Vuer TLS server failed to start")
            async with client.get(f"{origin}/tracking-status.js", ssl=context) as response:
                assert "XR_TRACKING_STATUS" in await response.text()
            async with client.get(f"{origin}/tracking-display.css", ssl=context) as response:
                assert response.content_type == "text/css"
            async with client.get(f"{origin}/workspace/test.key", ssl=context) as response:
                assert response.status == 404

            async def send(ws, etype, value, key=None):
                await ws.send_bytes(pack_event({"etype": etype, "ts": 1.0, "value": value, "key": key}))

            endpoint = f"wss://127.0.0.1:{port}/"
            with pytest.raises(WSServerHandshakeError) as denied:
                await client.ws_connect(endpoint, origin="https://different.example", ssl=context)
            assert denied.value.status == 403
            for _ in range(2):
                async with client.ws_connect(endpoint, origin=origin, ssl=context) as ws:
                    await send(ws, "INIT", {"client": "browser"})
                    while True:
                        message = unpack_event((await ws.receive(timeout=2)).data)
                        if message["etype"] == "SET":
                            break
                    assert {item["tag"] for item in message["data"]["bgChildren"]} == {
                        "Head", "Hands", "MotionControllers",
                    }
                    await send(ws, "XR_TRACKING_STATUS", 1)
                    await send(ws, "HEAD_MOVE", {"matrix": [
                        1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1.25, 2.5, 5, 1,
                    ]}, "xr-head")
                    await asyncio.sleep(0.05)

    log = tmp_path / "vuer.log"
    with log.open("w") as output:
        process = subprocess.Popen(
            [sys.executable, "-c", child, str(tmp_path), str(port)],
            stdout=output, stderr=subprocess.STDOUT,
        )
        try:
            asyncio.run(check())
        finally:
            process.send_signal(2)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    report = log.read_text()
    assert f"Quest WebXR URL: {url}" in report
    assert "Network mode: local" in report
    assert "Server: listening on 127.0.0.1" in report
    assert "██" in report
    assert report.count('DATA ["head/pose", [1.25, 2.5, 5.0], "receive-time"]') == 2, report
    assert report.count("STATUS connected True") == 2, report
    assert report.count("STATUS connected False") == 3, report
    assert process.returncode == 0, report


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is optional for testing the browser observer")
def test_browser_observer_uses_the_existing_vuer_socket():
    test_path = Path(__file__).parent
    observer = test_path.parent / "webxr_tracking_ros2" / "tracking_status.js"
    result = subprocess.run(
        ["node", test_path / "status_observer.cjs", observer], check=True, capture_output=True, text=True,
    )
    events = [unpack_event(bytes.fromhex(line)) for line in result.stdout.splitlines()]
    assert all(event["ts"] > 0 for event in events)
    status = [event["value"] for event in events if event["etype"] == "XR_TRACKING_STATUS"]
    assert status == [19, 19, 1, 0, 1, 0]
    # Tele-Operation (no Sim): the session start and its end both say Sim is off.
    assert [event["value"] for event in events if event["etype"] == "XR_SIM_MODE"] == [0, 0]
    assert len(status) + 2 == len(events)


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is optional for testing the browser observer")
def test_page_reloads_when_the_bridge_comes_back():
    test_path = Path(__file__).parent
    observer = test_path.parent / "webxr_tracking_ros2" / "tracking_status.js"
    result = subprocess.run(
        ["node", test_path / "reconnect.cjs", observer], check=False, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
