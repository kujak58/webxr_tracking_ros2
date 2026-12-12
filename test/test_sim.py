import asyncio
import shutil
import socket
import subprocess
from math import cos, radians, sin
from pathlib import Path

import pytest

pytest.importorskip("vuer")
from aiohttp import ClientSession
from aiohttp.test_utils import TestServer
from vuer.protocol import pack_event, unpack_event

from webxr_tracking_ros2.events import (
    CONTROLLERS_KEY,
    HEAD_KEY,
    STATUS_EVENT,
    RigidPose,
)
from webxr_tracking_ros2.network import resolve_network
from webxr_tracking_ros2.server import make_server, package_file
from webxr_tracking_ros2.sim import (
    BACK_HOLD_SEC,
    BACK_KEY,
    BACK_LABEL_KEY,
    BUTTON_HOLD_SEC,
    CHOSEN_COLORS,
    COMMAND_KEY,
    END_SESSION_EVENT,
    GHOST_OPACITY,
    GHOST_REFRESH_SEC,
    HAND_BONES_KEY,
    HAND_JOINT_KEY,
    HANDLE_COLORS,
    HANDLE_KEY,
    HANDLE_REACH,
    HANDLE_UP,
    LIGHT_KEYS,
    MODE_EVENT,
    OVERLAY_TITLE_KEY,
    PACKAGE_ROUTE,
    ROBOT_KEY,
    STATUS_KEY,
    EndXrSession,
    SimRobot,
    SimSettings,
    SimView,
    back_button,
    hand_axes,
    hand_on_robot,
    link_origin,
    mesh_packages,
    movable_joints,
    place,
)
from webxr_tracking_ros2.tracking import MASKS, Tracking

URDF = """<robot name="toy">
  <link name="base"><visual><geometry>
    <mesh filename="package://toy_description/meshes/base.stl"/>
  </geometry></visual></link>
  <link name="finger"/><link name="tip"/><link name="nail"/>
  <joint name="mcp_joint" type="revolute">
    <parent link="base"/><child link="finger"/><axis xyz="0 1 0"/>
    <limit lower="-1" upper="1" effort="1" velocity="1"/>
  </joint>
  <joint name="dip_joint" type="revolute">
    <parent link="finger"/><child link="tip"/><axis xyz="0 1 0"/>
    <limit lower="-1" upper="1" effort="1" velocity="1"/>
    <mimic joint="mcp_joint" multiplier="1.5"/>
  </joint>
  <joint name="nail_joint" type="fixed"><parent link="tip"/><child link="nail"/></joint>
</robot>"""
HEAD = RigidPose((0.0, 1.6, 0.0), (0.0, 0.0, 0.0, 1.0))  # looking along -z
IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def column(matrix, index):
    return tuple(matrix[4 * index:4 * index + 3])


def test_urdf_joints_and_mesh_packages():
    assert movable_joints(URDF) == {"mcp_joint"}
    assert mesh_packages(URDF) == {"toy_description"}
    with pytest.raises(ValueError, match="<robot>"):
        movable_joints("<sdf/>")


def test_robot_keeps_the_latest_valid_joint_values():
    robot = SimRobot(SimSettings(joint_prefix="right_"))
    robot.set_description(URDF)
    robot.set_description(URDF)
    assert robot.revision == 1 and robot.joints == {"mcp_joint"}
    robot.set_description("<robot")
    assert "Bad URDF" in robot.error and robot.revision == 1
    robot.set_description(URDF)
    assert robot.error == ""
    robot.set_measured(["right_mcp_joint", "other"], [0.5, float("nan")], 2.0)
    assert robot.measured == {"mcp_joint": 0.5} and robot.measured_time == 2.0


@pytest.mark.parametrize("name,value", [("fps", 0), ("fps", 91), ("distance", 0), ("drop", float("inf"))])
def test_invalid_settings(name, value):
    with pytest.raises(ValueError, match=name):
        SimSettings(**{name: value})


def test_robot_stands_ahead_with_its_palm_toward_the_user():
    placement = place(HEAD, SimSettings(distance=0.5, drop=0.3))
    assert placement.origin == pytest.approx((0, 1.3, -0.5))
    matrix = placement.robot_matrix()
    # URDF +X (the back of a right hand) away from the user, +Z (fingers) up:
    # the palm (-X) faces the user and the thumb (-Y) is on the user's right.
    assert column(matrix, 0) == pytest.approx((0, 0, -1))
    assert column(matrix, 1) == pytest.approx((-1, 0, 0))
    assert column(matrix, 2) == pytest.approx((0, 1, 0))
    assert matrix[12:] == pytest.approx([0, 1.3, -0.5, 1])
    turned = place(HEAD, SimSettings(yaw_deg=90)).robot_matrix()
    assert column(turned, 0) == pytest.approx((-1, 0, 0))  # counterclockwise from above
    # Looking straight down gives no direction.
    down = RigidPose((0, 1.6, 0), (-(0.5**0.5), 0, 0, 0.5**0.5))
    assert place(down, SimSettings()) is None
    assert place(None, SimSettings()) is None


def test_back_button_needs_a_push_from_outside_held_for_a_moment():
    button = back_button(place(HEAD, SimSettings()))
    x, y, z = button.center
    on_face = (x, y, z + 0.01)
    assert not button.update([on_face], 0.0)  # a hand already there when Sim starts
    assert not button.update([on_face], 1.0)
    assert not button.update([(x, y, z + 0.05)], 1.1)
    assert button.hovered
    assert not button.update([on_face], 1.2)
    assert not button.update([(x, y, z + 0.05)], 1.3)  # passing through
    assert not button.update([on_face], 1.4)
    assert not button.update([on_face], 1.4 + BACK_HOLD_SEC / 2)
    assert button.update([on_face], 1.4 + BACK_HOLD_SEC)
    far = back_button(place(HEAD, SimSettings()))
    assert not far.update([(x + 0.3, y, z)], 0.0) and not far.hovered


def test_back_button_faces_the_user():
    placement = place(HEAD, SimSettings())
    box, label = back_button(placement).elements()
    assert box.key == BACK_KEY and label.key == BACK_LABEL_KEY
    assert box.rotation == pytest.approx([0, 0, 0])
    assert label.position[2] > box.position[2]  # in front of the box, toward the user
    turned = place(RigidPose((0, 1.6, 0), (0, 2**-0.5, 0, 2**-0.5)), SimSettings())  # facing -x
    assert back_button(turned).elements()[0].rotation == pytest.approx([0, radians(90), 0])


def upserted(ops):
    return {element.key: element for op, items in ops if op == "upsert" for element in items}


MENU_KEYS = {OVERLAY_TITLE_KEY} | {f"sim-overlay-{i}{suffix}" for i in range(2) for suffix in ("", "-label")}


def test_view_sends_only_changes_and_ends_on_back():
    robot = SimRobot(SimSettings(command_topic="/command"))
    view = SimView(robot)
    assert view.step(0.0, HEAD, []) == []
    view.request(True)
    assert view.step(0.0, None, []) == []  # waits for the head
    first = upserted(view.step(0.0, HEAD, []))
    assert set(first) == {BACK_KEY, BACK_LABEL_KEY, STATUS_KEY, HANDLE_KEY, *LIGHT_KEYS}  # no menu
    assert "Waiting for /robot_description" in first[STATUS_KEY].children[0].children[0]
    assert view.step(0.1, HEAD, []) == []

    robot.set_description(URDF)
    robot.set_measured(["mcp_joint", "dip_joint"], [0.2, 0.3], 0.1)
    ops = view.step(0.2, HEAD, [])
    shown = upserted(ops)
    assert ("remove", [STATUS_KEY]) in ops
    urdf = shown[ROBOT_KEY]
    assert urdf.src == "/sim/robot.urdf?revision=1" and urdf.packages == PACKAGE_ROUTE
    assert urdf.jointValues == {"mcp_joint": 0.2}  # the mimic follows on the client
    assert urdf.enableJointDrag is False and urdf.materialType == ""
    assert COMMAND_KEY not in shown  # no command yet
    robot.set_measured(["mcp_joint"], [0.20001], 0.2)
    assert view.step(0.3, HEAD, []) == []

    robot.set_command(["dip_joint", "mcp_joint"], [0.0, 0.6], 0.3)
    ghost = upserted(view.step(0.4, HEAD, []))[COMMAND_KEY]
    assert ghost.jointValues == {"mcp_joint": 0.6} and ghost.opacity in GHOST_OPACITY
    assert view.step(0.5, HEAD, []) == []
    later = upserted(view.step(0.5 + GHOST_REFRESH_SEC, HEAD, []))
    assert {later[COMMAND_KEY].opacity, ghost.opacity} == set(GHOST_OPACITY)  # reaches meshes loaded later
    # The last joint state (at 0.2) is older than STALE_SEC by now.
    assert "No data on /joint_states" in later[STATUS_KEY].children[0].children[0]

    x, y, z = view.button.center
    view.step(2.1, HEAD, [(x, y, z + 0.2)])
    view.step(2.2, HEAD, [(x, y, z + 0.01)])
    ops = view.step(2.2 + BACK_HOLD_SEC, HEAD, [(x, y, z + 0.01)])
    assert ops[-1] == ("end", None)
    removed = {key for op, keys in ops if op == "remove" for key in keys}
    assert removed == {
        BACK_KEY, BACK_LABEL_KEY, STATUS_KEY, ROBOT_KEY, COMMAND_KEY, HANDLE_KEY, *LIGHT_KEYS,
    }
    assert not view.requested and view.step(3.0, HEAD, []) == []


def test_handle_moves_everything_while_held():
    robot = SimRobot()
    robot.set_description(URDF)
    robot.set_measured(["mcp_joint"], [0.1], 0.0)
    view = SimView(robot)
    view.request(True)
    view.step(0.0, HEAD, [])
    origin = view.placement.origin
    handle = view.placement.point(0.0, HANDLE_UP)
    near = (handle[0] + 0.02, handle[1], handle[2])
    far = (handle[0] + 2 * HANDLE_REACH, handle[1], handle[2])

    # Closing far away, or arriving already closed, takes nothing.
    view.step(0.1, HEAD, [], [("right/hand_joints", far, True)])
    shown = upserted(view.step(0.2, HEAD, [], [("right/hand_joints", near, True)]))
    assert view._held is None
    assert shown[HANDLE_KEY].material["color"] == HANDLE_COLORS[1]  # in reach
    assert view.step(0.3, HEAD, [], [("right/hand_joints", near, False)]) == []
    shown = upserted(view.step(0.4, HEAD, [], [("right/hand_joints", near, True)]))
    assert shown[HANDLE_KEY].material["color"] == HANDLE_COLORS[2]  # held

    moved = (near[0] + 0.1, near[1] + 0.05, near[2] - 0.2)
    shown = upserted(view.step(0.5, HEAD, [], [("right/hand_joints", moved, True)]))
    expected = (origin[0] + 0.1, origin[1] + 0.05, origin[2] - 0.2)
    assert view.placement.origin == pytest.approx(expected)
    assert view.placement.forward == pytest.approx((0.0, 0.0, -1.0))  # not turned
    assert shown[ROBOT_KEY].matrix[12:15] == pytest.approx(expected)
    assert shown[BACK_KEY].position == pytest.approx(view.button.center)
    assert shown[HANDLE_KEY].position == pytest.approx(view.placement.point(0.0, HANDLE_UP))
    # Smaller than MOVE_STEP: nothing is sent again.
    nudged = (moved[0] + 0.0005, moved[1], moved[2])
    assert view.step(0.6, HEAD, [], [("right/hand_joints", nudged, True)]) == []

    # Buttons do not fire while moving, even with the handle dragged onto Back.
    x, y, z = view.button.center
    view.step(0.7, HEAD, [(x, y, z + 0.01)], [("right/hand_joints", moved, True)])
    ops = view.step(2.0, HEAD, [(x, y, z + 0.01)], [("right/hand_joints", moved, True)])
    assert ("end", None) not in ops

    view.step(2.1, HEAD, [], [("right/hand_joints", moved, False)])
    assert view._held is None
    let_go = view.placement.origin
    view.step(2.2, HEAD, [], [("right/hand_joints", (0.0, 0.0, 0.0), True)])
    assert view.placement.origin == let_go


def test_view_without_command_topic_shows_no_ghost():
    robot = SimRobot()
    robot.set_description(URDF)
    robot.set_measured(["mcp_joint"], [0.1], 0.0)
    robot.set_command(["mcp_joint"], [0.5], 0.0)
    view = SimView(robot)
    view.request(True)
    assert COMMAND_KEY not in upserted(view.step(0.0, HEAD, []))


def test_package_file_stays_inside_the_package(tmp_path):
    (tmp_path / "meshes").mkdir()
    (tmp_path / "meshes" / "base.STL").write_bytes(b"solid")
    (tmp_path / "meshes" / "notes.txt").write_text("x")
    assert package_file(tmp_path, "meshes/base.STL") == tmp_path / "meshes" / "base.STL"
    for path in ("meshes/notes.txt", "meshes/missing.stl", "../meshes/base.STL", "/etc/a.stl", "meshes"):
        assert package_file(tmp_path, path) is None


def test_tracking_reports_fingertips_and_controllers():
    tracking = Tracking(0.5, lambda *_: None, lambda *_: None)
    tracking.connect("client")
    tracking.receive("client", STATUS_EVENT, None, 1 | MASKS["right/controller_pose"], 0.0, None)
    matrix = [*IDENTITY[:12], 0.1, 1.2, -0.3, 1]
    tracking.receive("client", "CONTROLLER_MOVE", CONTROLLERS_KEY, {"right": matrix}, 0.0, None)
    assert tracking.pointers == [(0.1, 1.2, -0.3)]
    hand = [v for i in range(25) for v in (*IDENTITY[:12], 0.01 * i, 1.0, 0.0, 1)]
    tracking.receive("client", STATUS_EVENT, None, MASKS["left/hand_joints"], 0.1, None)
    tracking.receive("client", "HAND_MOVE", "xr-hands", {"left": hand}, 0.1, None)
    assert tracking.pointers == [(0.09, 1.0, 0.0)]  # index-finger-tip, joint 9
    tracking.expire(1.0)
    assert tracking.pointers == []


def test_server_offers_sim_and_ends_the_session_from_the_back_button(tmp_path):
    (tmp_path / "meshes").mkdir()
    (tmp_path / "meshes" / "base.stl").write_bytes(b"solid toy")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    network = resolve_network("local", "127.0.0.1", port, "127.0.0.1")
    tracking = Tracking(0.5, lambda *_: None, lambda *_: None)
    robot = SimRobot(SimSettings(fps=60))
    packages = {"toy_description": tmp_path}

    def package_dir(name):
        return packages[name]

    app = make_server(
        network=network, fps=30, input_mode="both", tracking=tracking, clock=lambda: None,
        sim=robot, package_dir=package_dir,
    )
    plain = make_server(
        network=network, fps=30, input_mode="both", tracking=tracking, clock=lambda: None,
    )
    async def check():
        async with TestServer(app.app, port=port) as server, ClientSession() as client:
            base = f"http://127.0.0.1:{server.port}"
            async with client.get(f"{base}/", params={"ws": network.websocket}) as response:
                assert 'id="webxr-sim"' in await response.text()
            async with client.get(f"{base}/sim/robot.urdf") as response:
                assert response.status == 404
            robot.set_description(URDF)
            async with client.get(f"{base}/sim/robot.urdf?revision=1") as response:
                assert await response.text() == URDF
            async with client.get(f"{base}/sim/packages/toy_description/meshes/base.stl") as response:
                assert response.status == 200 and await response.read() == b"solid toy"
            for path in ("other_description/meshes/base.stl", "toy_description/meshes/../../x.stl"):
                async with client.get(f"{base}/sim/packages/{path}") as response:
                    assert response.status == 404, path

            async def send(ws, etype, value, key=None):
                await ws.send_bytes(pack_event({"etype": etype, "ts": 1.0, "value": value, "key": key}))

            async def receive_until(ws, etype):
                while True:
                    message = unpack_event((await ws.receive(timeout=2)).data)
                    if message["etype"] == etype:
                        return message

            async with client.ws_connect(f"ws://127.0.0.1:{server.port}/") as ws:
                await send(ws, "INIT", {"client": "browser"})
                await receive_until(ws, "SET")
                mask = 1 | MASKS["right/controller_pose"]
                await send(ws, MODE_EVENT, 1)
                await send(ws, STATUS_EVENT, mask)
                await send(ws, "HEAD_MOVE", {"matrix": [*IDENTITY[:12], 0, 1.6, 0, 1]}, HEAD_KEY)
                shown = await receive_until(ws, "UPSERT")
                keys = {node["key"] for node in shown["data"]["nodes"]}
                assert {BACK_KEY, ROBOT_KEY} <= keys
                x, y, z = back_button(place(HEAD, robot.settings)).center
                for offset in (0.2, 0.01):
                    matrix = [*IDENTITY[:12], x, y, z + offset, 1]
                    for _ in range(12):
                        await send(ws, STATUS_EVENT, mask)  # the page's heartbeat
                        await send(ws, "CONTROLLER_MOVE", {"right": matrix}, CONTROLLERS_KEY)
                        await asyncio.sleep(0.03)
                await receive_until(ws, END_SESSION_EVENT)

        async with TestServer(plain.app, port=port) as server, ClientSession() as client:
            base = f"http://127.0.0.1:{server.port}"
            async with client.get(f"{base}/", params={"ws": network.websocket}) as response:
                page = await response.text()
                assert "Tele-Operation</button>" in page and "webxr-sim" not in page
            async with client.get(f"{base}/sim/robot.urdf") as response:
                assert response.status == 404

    asyncio.run(check())


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is optional for testing the page script")
def test_page_sim_button_and_end_request():
    test_path = Path(__file__).parent
    script = test_path.parent / "webxr_tracking_ros2" / "tracking_status.js"
    event = EndXrSession()._serialize()
    event["ts"] = int(event["ts"] * 1000)  # as VuerSession.send packs it
    result = subprocess.run(
        ["node", test_path / "sim_page.cjs", script, pack_event(event, binary=True).hex()],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    sent = [unpack_event(bytes.fromhex(line)) for line in result.stdout.splitlines()]
    modes = [event["value"] for event in sent if event["etype"] == MODE_EVENT]
    # Sim click, session start, Back's end; Tele-Operation click, session start, end.
    assert modes == [1, 1, 0, 0, 0, 0]


def test_a_sim_failure_leaves_tracking_alone(caplog):
    from webxr_tracking_ros2.server import show_sim

    class Broken:
        def step(self, *_):
            raise RuntimeError("bug")

    class Session:
        uplink_queue = ()

    tracking = Tracking(0.5, lambda *_: None, lambda *_: None)
    asyncio.run(asyncio.wait_for(show_sim(Session(), Broken(), tracking, 0.01), 1))
    assert "Sim stopped; tracking goes on" in caplog.text


def posed_hand(side="right", seed=0):
    """25 joints of a plausible hand, turned and moved somewhere in front of the user."""
    import random

    rng = random.Random(seed)
    # In the hand frame: x out of the back, y toward the pinky, z toward the fingers.
    local = [(0.0, 0.0, 0.0)]
    for finger, y in enumerate((-0.03, -0.02, 0.0, 0.02, 0.035)):
        base = 0.02 if finger == 0 else 0.03
        count = 4 if finger == 0 else 5
        local += [(rng.uniform(-0.01, 0.01), y, base + 0.022 * k) for k in range(count)]
    if side == "left":
        local = [(-x, y, z) for x, y, z in local]  # the mirror image
    yaw, pitch = rng.uniform(-3, 3), rng.uniform(-1, 1)
    def turn(p):
        x, y, z = p
        y, z = y * cos(pitch) - z * sin(pitch), y * sin(pitch) + z * cos(pitch)
        x, z = x * cos(yaw) + z * sin(yaw), -x * sin(yaw) + z * cos(yaw)
        return (x + 0.1, y + 1.2, z - 0.3)
    return [turn(p) for p in local]


def test_hand_on_robot_puts_the_wrist_on_the_root_and_scales():
    points = posed_hand("right", seed=3)
    robot = place(HEAD, SimSettings()).robot_matrix()
    joints = hand_on_robot(points, "right", 1.25, robot)
    assert joints[0] == pytest.approx(tuple(robot[12:15]))
    def length(a, b):
        return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5
    assert length(joints[0], joints[11]) == pytest.approx(1.25 * length(points[0], points[11]))
    # A left hand is mirrored into the right hand of the same shape.
    left = hand_on_robot(posed_hand("left", seed=3), "left", 1.25, robot)
    assert [c for p in left for c in p] == pytest.approx([c for p in joints for c in p], abs=1e-9)


def test_hand_on_robot_can_put_another_joint_on_a_link():
    points = posed_hand("right", seed=3)
    robot = place(HEAD, SimSettings()).robot_matrix()
    at = (0.01, -0.012, 0.124)
    joints = hand_on_robot(points, "right", 1.1, robot, anchor=(11, at))
    root = hand_on_robot(points, "right", 1.1, IDENTITY, anchor=(11, at))
    assert root[11] == pytest.approx(at)
    plain = hand_on_robot(points, "right", 1.1, IDENTITY)
    # Only a translation: the middle MCP moves from where the wrist anchor put it onto the point
    shift = [a - b for a, b in zip(root[11], plain[11])]
    assert [c for p in root for c in p] == pytest.approx(
        [c + s for p in plain for c, s in zip(p, shift)], abs=1e-12)
    assert joints[11] == pytest.approx(tuple(
        sum(robot[4 * k + i] * at[k] for k in range(3)) + robot[12 + i] for i in range(3)))


def test_link_origin_follows_the_joint_origins():
    urdf = """<robot name="r"><link name="palm"/><link name="a"/><link name="b"/>
      <joint name="j1" type="fixed"><parent link="palm"/><child link="a"/>
        <origin xyz="0 0 0.1" rpy="0 0 1.5707963267948966"/></joint>
      <joint name="j2" type="revolute"><parent link="a"/><child link="b"/>
        <origin xyz="0.02 0 0.03"/><axis xyz="0 1 0"/>
        <limit lower="-1" upper="1" effort="1" velocity="1"/></joint></robot>"""
    assert link_origin(urdf, "palm") == pytest.approx((0, 0, 0))
    assert link_origin(urdf, "b") == pytest.approx((0.0, 0.02, 0.13))
    assert link_origin(urdf, "nowhere") is None


def test_a_missing_anchor_link_is_reported():
    from webxr_tracking_ros2.panel import Control, ParameterPanel
    panel = ParameterPanel("/n", [Control("a", step=1.0)], "a", (11, "palm_link"))
    robot = SimRobot(SimSettings(), panel=panel)
    robot.set_description(URDF)
    assert robot.error == "hand_anchor link palm_link is not in the URDF"
    assert robot.anchor is None
    panel.hand_anchor = (11, "finger")
    robot.set_description(URDF.replace("toy", "toy2"))
    assert robot.anchor == (11, (0.0, 0.0, 0.0))


def test_hand_frame_puts_the_middle_finger_on_z():
    points = posed_hand(seed=5)
    x, y, z = hand_axes(points, "right")
    local = [sum((p - w) * a for p, w, a in zip(points[11], points[0], axis)) for axis in (x, y, z)]
    assert local[0] == pytest.approx(0, abs=1e-9) and local[1] == pytest.approx(0, abs=1e-9)
    assert local[2] > 0
    assert hand_axes([points[0]] * 25, "right") is None


def test_overlay_menu_draws_the_right_hand_on_the_robot():
    robot = SimRobot(SimSettings(command_topic="/command", overlay=True))
    robot.set_description(URDF)
    robot.set_measured(["mcp_joint"], [0.1], 0.0)
    view = SimView(robot)
    view.request(True)
    first = upserted(view.step(0.0, HEAD, []))
    assert MENU_KEYS <= set(first)
    assert first["sim-overlay-0"].material["color"] == CHOSEN_COLORS[0]  # Off

    def press(mode, t, hands=None):
        button = next(b for b, m in view.overlay_buttons if m == mode)
        x, y, z = button.center
        view.step(t, HEAD, [(x, y, z + 0.2)], (), hands)
        view.step(t + 0.01, HEAD, [(x, y, z + 0.01)], (), hands)
        return view.step(t + 0.01 + BUTTON_HOLD_SEC, HEAD, [(x, y, z + 0.01)], (), hands)

    hand = posed_hand("right", seed=7)
    assert not any(HAND_BONES_KEY in k for k in upserted(view.step(0.5, HEAD, [], (), {"right": hand})))
    press("hand", 1.0)
    assert view.overlay == "hand"
    shown = upserted(view.step(2.0, HEAD, [], (), {"right": hand, "left": posed_hand("left")}))
    joints = hand_on_robot(hand, "right", 1.0, view.placement.robot_matrix())
    assert shown[f"{HAND_JOINT_KEY}-9"].position == pytest.approx(joints[9])
    assert len(shown[HAND_BONES_KEY].points) == 48
    assert view.step(2.1, HEAD, [], (), {"right": hand}) == []  # unchanged: nothing sent
    # The right hand lost: its drawing goes.
    ops = view.step(2.2, HEAD, [], (), {"left": posed_hand("left")})
    assert ("remove", [*(f"{HAND_JOINT_KEY}-{i}" for i in range(25)), HAND_BONES_KEY]) in ops
    view.step(2.3, HEAD, [], (), {"right": hand})
    ops = press("off", 3.0, {"right": hand})
    removed = {key for op, keys in ops if op == "remove" for key in keys}
    assert HAND_BONES_KEY in removed and f"{HAND_JOINT_KEY}-0" in removed
