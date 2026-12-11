"""Serve Vuer's bundled viewer and feed its WebSocket events to tracking."""

import asyncio
import logging
import signal
from contextlib import suppress
from importlib.resources import files
from pathlib import Path, PurePosixPath
from time import monotonic

import qrcode
from aiohttp import web
from vuer import Vuer
from vuer.schemas import Billboard, Hands, Head, MotionControllers, Scene, Text

from .events import CONTROLLERS_KEY, HANDS_KEY, HEAD_KEY, STATUS_EVENT
from .message import XrMessage, ahead_of, should_move
from .sim import (
    MESH_TYPES,
    MODE_EVENT,
    PACKAGE_ROUTE,
    URDF_ROUTE,
    EndXrSession,
    SimView,
)

LOGGER = logging.getLogger(__name__)
MESSAGE_KEY = "xr-message"
MESSAGE_PERIOD = 0.1  # s between checks of the text and the head
# Sim updates wait while this many events are still queued for the client, so
# a slow link drops robot frames instead of falling behind.
SIM_QUEUE_LIMIT = 2
# troika-three-text, behind Vuer's Text, resolves its fonts here.
FONT_RESOLVER = "https://cdn.jsdelivr.net/gh/lojjic/unicode-font-resolver@v1.0.1/packages/data/"

# Tele-Operation (tracking only) is the main button; Sim sits apart at the right edge.
DISPLAY_CONTROLS = """
<div id="webxr-display">
  <nav aria-label="XR">
    <button id="webxr-start" type="button" disabled>Tele-Operation</button>
  </nav>{sim_button}
  <p id="webxr-display-status" role="status" hidden></p>
</div>
"""
SIM_BUTTON = """
  <nav id="webxr-sim-nav" aria-label="Sim">
    <button id="webxr-sim" type="button" disabled>Sim</button>
  </nav>"""


class TrackingVuer(Vuer):
    async def uplink(self, session):
        """Wait between idle polls instead of continuously waking the event loop."""
        sid = session.CURRENT_WS_ID
        queue = session.uplink_queue
        while sid in self.ws:
            if not queue:
                await asyncio.sleep(0.005)
                continue
            try:
                await self.send(sid, event_bytes=queue.popleft())
            except ConnectionError:
                ws = self.ws.get(sid)
                if ws is not None:
                    await ws.close()
                return


def print_connection(network, qr_code):
    print("webxr_tracking_ros2", flush=True)
    print(f"Server: listening on {network.listen_host} port {network.port} (HTTPS / WSS)", flush=True)
    print(f"Network mode: {network.mode}", flush=True)
    print(f"Quest WebXR URL: {network.url}", flush=True)
    print("XR device: disconnected (waiting for connection)", flush=True)
    if qr_code:
        qr = qrcode.QRCode(border=4)
        qr.add_data(network.url)
        qr.print_ascii(tty=False, invert=True)
        print(flush=True)


def message_element(text, position):
    return Billboard(
        Text(
            text, fontSize=0.045, color="white", outlineWidth=0.004, outlineColor="black",
            maxWidth=0.8, textAlign="center", anchorX="center", anchorY="middle",
        ),
        key=MESSAGE_KEY, position=list(position),
    )


async def show_messages(session, message, head):
    """Keep ``message`` in front of the user: follow its text, and the head lazily."""
    revision, position = None, None
    while True:
        if not message.text:
            if position is not None:
                session.remove @ MESSAGE_KEY
            revision, position = message.revision, None
        else:
            pose = head()
            # Without a head pose, a shown text stays where it is.
            target = ahead_of(pose) if pose is not None or position is None else None
            moved = target is not None and should_move(position, target)
            if moved:
                position = target
            if position is not None and (moved or revision != message.revision):
                session.upsert @ message_element(message.text, position)
                revision = message.revision
        await asyncio.sleep(MESSAGE_PERIOD)


async def show_sim(session, view, tracking, period):
    """Keep Sim's robots and Back button up to date while the client keeps up.

    A failure here stops Sim only: tracking goes on.
    """
    try:
        while True:
            if len(session.uplink_queue) < SIM_QUEUE_LIMIT:
                for operation, argument in view.step(
                    monotonic(), tracking.head, tracking.pointers, tracking.grabbers, tracking.hands,
                ):
                    if operation == "upsert":
                        session.upsert @ argument
                    elif operation == "remove":
                        session.remove @ argument
                    else:
                        session.send(EndXrSession())
            await asyncio.sleep(period)
    except Exception:
        LOGGER.exception("Sim stopped; tracking goes on")


def package_file(root, path):
    """``path`` inside the package folder ``root``, or None if it leaves it or is no mesh."""
    relative = PurePosixPath(path)
    if relative.is_absolute() or ".." in relative.parts or relative.suffix.lower() not in MESH_TYPES:
        return None
    file = Path(root, *relative.parts)
    return file if file.is_file() else None


def make_server(
    *, network, fps, input_mode, tracking, clock, poll_ros=lambda: None, message=None,
    sim=None, package_dir=None,
):
    """``sim``: a SimRobot to offer the Sim view; ``package_dir``: package name -> share folder."""
    app = TrackingVuer(
        host=network.listen_host, port=network.port, cors=network.origin,
        workspace=".", auth=False, free_port=False,
    )
    index = (app.client_root / "index.html").read_text(encoding="utf-8")
    if "</head>" not in index or "</body>" not in index:
        raise RuntimeError("The bundled Vuer index has no HTML head or body")
    index = index.replace(
        "</head>",
        '<link rel="stylesheet" href="/tracking-display.css">'
        '<script src="/tracking-status.js"></script></head>',
        1,
    ).replace(
        "</body>",
        DISPLAY_CONTROLS.format(sim_button=SIM_BUTTON if sim is not None else "") + "</body>",
        1,
    )
    package = files(__package__)
    status_script = package.joinpath("tracking_status.js").read_text(encoding="utf-8")
    display_style = package.joinpath("tracking_display.css").read_text(encoding="utf-8")
    assets = (app.client_root / "assets").resolve()
    sockets = set()
    message = message or XrMessage()
    views = {}  # Sim view of the connected client

    # Allow stock WebXR input models and Text's fonts while blocking the starter
    # MuJoCo script. Text's font worker loads its code from blob: URLs.
    csp = (
        "script-src 'self' 'wasm-unsafe-eval' blob:; "
        f"connect-src 'self' data: blob: {network.websocket} "
        f"https://cdn.jsdelivr.net/npm/@webxr-input-profiles/assets@1.0/dist/profiles/ {FONT_RESOLVER}"
    )

    async def client_index(request):
        if request.headers.get("Upgrade", "").lower() != "websocket":
            if request.query.get("ws") != network.websocket:
                raise web.HTTPFound(network.url)
            return web.Response(
                text=index, content_type="text/html", headers={"Content-Security-Policy": csp},
            )

        if request.headers.get("Origin") not in (None, network.origin):
            raise web.HTTPForbidden(text="Origin not allowed")

        # Keep Vuer's session and event handling, with heartbeat and message limits.
        ws = web.WebSocketResponse(heartbeat=3, max_msg_size=65536)
        await ws.prepare(request)
        sockets.add(ws)
        try:
            await app.downlink(request, ws)
        except (ValueError, TypeError, ConnectionError) as error:
            LOGGER.debug("WebSocket ended: %s", error)
        finally:
            for sid, connection in tuple(app.ws.items()):
                if connection is ws:
                    await app.close_ws(sid)
                    break
            await ws.close()
            sockets.discard(ws)
        return ws

    async def client_asset(request):
        asset = (assets / request.match_info["filename"]).resolve()
        if not asset.is_relative_to(assets) or not asset.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(asset)

    async def client_status(_):
        return web.Response(text=status_script, content_type="text/javascript")

    async def client_display_style(_):
        return web.Response(text=display_style, content_type="text/css")

    async def client_metadata(request):
        return web.FileResponse(app.client_root / request.path[1:])

    async def sim_urdf(_):
        if sim is None or sim.urdf is None:
            raise web.HTTPNotFound()
        return web.Response(
            text=sim.urdf, content_type="text/xml", headers={"Cache-Control": "no-store"},
        )

    async def sim_package_file(request):
        package = request.match_info["package"]
        if sim is None or package_dir is None or package not in sim.packages:
            raise web.HTTPNotFound()
        try:
            root = package_dir(package)
        except LookupError as error:  # ament_index's PackageNotFoundError
            LOGGER.warning("Sim: no package %s for the robot's meshes: %s", package, error)
            raise web.HTTPNotFound() from error
        file = package_file(root, request.match_info["path"])
        if file is None:
            raise web.HTTPNotFound()
        return web.FileResponse(file, headers={"Cache-Control": "no-cache"})

    app.app.router.add_get("/", client_index, allow_head=False)
    app.app.router.add_get(URDF_ROUTE, sim_urdf)
    app.app.router.add_get(PACKAGE_ROUTE + "/{package}/{path:.*}", sim_package_file)
    app.app.router.add_get("/assets/{filename:.*}", client_asset)
    app.app.router.add_get("/tracking-status.js", client_status)
    app.app.router.add_get("/tracking-display.css", client_display_style)
    app.app.router.add_get("/index.pageContext.json", client_metadata)
    app.app.router.add_get("/favicon.ico", client_metadata)

    @app.spawn
    async def stream(session):
        client = session.CURRENT_WS_ID
        if not tracking.connect(client):
            LOGGER.info("Rejected an additional Vuer client")
            return
        try:
            print("XR device: connected", flush=True)
            components = [Head(key=HEAD_KEY, stream=True, fps=fps)]
            if input_mode in ("both", "hands"):
                components.append(Hands(
                    key=HANDS_KEY, stream=True, fps=fps, hideLeft=True, hideRight=True,
                ))
            if input_mode in ("both", "controllers"):
                components.append(MotionControllers(
                    key=CONTROLLERS_KEY, stream=True, fps=fps, left=True, right=True,
                ))
            session.set @ Scene(bgChildren=components, frameloop="always")
            tasks = [show_messages(session, message, lambda: tracking.head)]
            if sim is not None:
                views[client] = SimView(sim)
                tasks.append(show_sim(session, views[client], tracking, 1.0 / sim.settings.fps))
            await asyncio.gather(*tasks)
        finally:
            views.pop(client, None)
            tracking.disconnect(client)
            print("XR device: disconnected", flush=True)

    async def receive(event, session):
        tracking.receive(
            session.CURRENT_WS_ID, event.etype, getattr(event, "key", None), event.value,
            monotonic(), clock(),
        )

    for event in (STATUS_EVENT, "HEAD_MOVE", "HAND_MOVE", "CONTROLLER_MOVE"):
        app.add_handler(event, receive)

    async def sim_mode(event, session):
        view = views.get(session.CURRENT_WS_ID)
        if view is not None:
            view.request(event.value == 1)

    app.add_handler(MODE_EVENT, sim_mode)

    async def housekeep():
        while True:
            poll_ros()
            tracking.expire(monotonic())
            await asyncio.sleep(0.02)

    async def housekeeping(_):
        task = asyncio.create_task(housekeep())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def close_clients(_):
        # WS receive loops otherwise wait for clients during aiohttp shutdown.
        await asyncio.gather(*(ws.close() for ws in tuple(sockets)))

    app.app.cleanup_ctx.append(housekeeping)
    app.app.on_shutdown.append(close_clients)
    return app


async def serve(app, network, tls, qr_code):
    runner = web.AppRunner(app.app, access_log=None)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals = (signal.SIGINT, signal.SIGTERM)
    for signum in signals:
        loop.add_signal_handler(signum, stop.set)
    try:
        await runner.setup()
        site = web.TCPSite(runner, network.listen_host, network.port, ssl_context=tls)
        await site.start()
        print_connection(network, qr_code)
        await stop.wait()
    finally:
        for signum in signals:
            loop.remove_signal_handler(signum)
        await runner.cleanup()
