"""Sim: show a robot from ROS in XR, with its measured and commanded joints.

The robot comes from ``robot_description`` (URDF) and joint states. It stands at
a fixed place in front of the user, chosen when Sim starts: its base frame like
``xr_origin`` (+X away from the user, +Z up), turned by ``yaw_deg``. A Back
button beside it ends the XR session when a fingertip or controller pushes it.
An optional panel on the other side sets another node's parameters (panel.py).
A handle below the robot moves all of it (position only) while pinched or
gripped. For a robot hand, an optional menu under Back draws the user's right
hand on the robot.
All calls are made on the Vuer event loop.
"""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from math import atan2, cos, isfinite, radians, sin

from vuer.events import ServerEvent
from vuer.schemas import (
    Billboard,
    Box,
    DirectionalLight,
    HemisphereLight,
    Line,
    Sphere,
    Text,
    Urdf,
)

from .message import heading

URDF_ROUTE = "/sim/robot.urdf"
PACKAGE_ROUTE = "/sim/packages"
MESH_TYPES = frozenset({".stl", ".dae", ".obj", ".glb", ".gltf", ".png", ".jpg", ".jpeg"})
ROBOT_KEY = "sim-robot"
COMMAND_KEY = "sim-command"
BACK_KEY = "sim-back"
BACK_LABEL_KEY = "sim-back-label"
STATUS_KEY = "sim-status"
LIGHT_KEYS = ("sim-light-ambient", "sim-light-key")
END_SESSION_EVENT = "XR_END_SESSION"
MODE_EVENT = "XR_SIM_MODE"
# Vuer applies a Urdf's opacity once, to the meshes loaded by then. Alternate it
# slightly so it reaches meshes that load later.
GHOST_OPACITY = (0.35, 0.36)
GHOST_REFRESH_SEC = 1.0
STALE_SEC = 1.0  # measured joints older than this are reported missing
JOINT_TOLERANCE = 1e-4  # rad (or m): smaller changes are not sent
# Buttons: how far a pointer may be off a face, how far behind it a push
# reaches, how near counts as hovering, and how long a push must last: a hand
# passing through presses nothing.
BUTTON_MARGIN = 0.015
BUTTON_DEPTH = 0.03
BUTTON_HOVER = 0.05
BUTTON_HOLD_SEC = 0.25
BACK_HOLD_SEC = BUTTON_HOLD_SEC
# (idle, hovered) colors, of a button and of the panel's chosen value
BUTTON_COLORS = ("#3b4257", "#5b6cff")
CHOSEN_COLORS = ("#2f7d4f", "#45b06f")
# Back: size (m) and place beside the robot base (m: toward the user's right, up)
BACK_SIZE = (0.12, 0.05, 0.015)
BACK_PLACE = (-0.2, 0.05)
# Panel: its first row's center (right, up), row pitch, choice button size,
# gap between buttons, the - and + buttons' size and their offset from the value
PANEL_PLACE = (0.3, 0.17)
PANEL_ROW = 0.085
PANEL_BUTTON = (0.07, 0.034, 0.012)
PANEL_GAP = 0.006
PANEL_STEP_BUTTON = (0.04, 0.034, 0.012)
PANEL_STEP_OFFSET = 0.075
PANEL_STATUS_KEY = "sim-panel-status"
# Handle: its place below the robot base (m, up), its radius, how near a pinch
# or grip must start to take it, and how far it must move before Sim resends
# everything. Colors: idle, in reach, held.
HANDLE_KEY = "sim-handle"
HANDLE_UP = -0.03
HANDLE_RADIUS = 0.012
HANDLE_REACH = 0.05
MOVE_STEP = 0.002
HANDLE_COLORS = ("#8a8fa3", "#5b6cff", "#45b06f")
STATUS_UP = -0.06  # the status text, below the handle
# Overlay of the user's hand and the robot, aligned the way retargeting aligns
# them: the hand frame (z from the wrist toward the middle MCP, y from the
# index MCP toward the pinky's, x = y cross z, mirrored for a left hand) along
# the URDF's root link (the palm), the hand scaled by the panel's hand_scale,
# with the wrist on the root's origin or the panel's hand_anchor joint on its link.
OVERLAY_MODES = (("off", "Off"), ("hand", "Hand on robot"))
OVERLAY_PLACE = (-0.215, -0.035)  # the buttons' center (m: right, up)
OVERLAY_SIDE = "right"  # the hand drawn
OVERLAY_BUTTON = (0.085, 0.03, 0.012)
OVERLAY_TITLE_KEY = "sim-overlay-title"
HAND_JOINT_KEY = "sim-hand-joint"
HAND_BONES_KEY = "sim-hand-bones"
HAND_COLOR = "#ffb347"
HAND_OPACITY = 0.6
HAND_JOINT_RADIUS = 0.004
POINT_TOLERANCE = 1e-3  # m: smaller moves of the overlay are not sent
WRIST, INDEX_MCP, MIDDLE_MCP, PINKY_MCP = 0, 6, 11, 21  # WebXR hand joints
HAND_CHAINS = ((1, 2, 3, 4), (5, 6, 7, 8, 9), (10, 11, 12, 13, 14), (15, 16, 17, 18, 19),
               (20, 21, 22, 23, 24))
BONES = tuple(
    pair for chain in HAND_CHAINS for pair in zip((WRIST, *chain[:-1]), chain)
)
_PACKAGE = re.compile(r"package://([A-Za-z0-9_]+)/")


class EndXrSession(ServerEvent):
    """Asks tracking_status.js to end the WebXR session (Vuer itself ignores it)."""

    etype = END_SESSION_EVENT

    def __init__(self):
        super().__init__(data={})


@dataclass(frozen=True)
class SimSettings:
    description_topic: str = "/robot_description"
    joint_states_topic: str = "/joint_states"
    command_topic: str = ""  # empty: no commanded (ghost) robot
    joint_prefix: str = ""  # removed from joint state names to get the URDF's
    fps: float = 30.0
    distance: float = 0.45  # m ahead of the head, on the horizontal
    drop: float = 0.25  # m below eye level
    yaw_deg: float = 0.0  # turns the robot about the vertical, counterclockwise from above
    overlay: bool = False  # the Overlay menu: for a robot hand whose URDF root is its palm

    def __post_init__(self):
        if not (isfinite(self.fps) and 1 <= self.fps <= 90):
            raise ValueError("sim.fps must be 1..90")
        for name in ("distance", "drop", "yaw_deg"):
            if not isfinite(getattr(self, name)):
                raise ValueError(f"sim.{name} must be finite")
        if self.distance <= 0:
            raise ValueError("sim.distance must be positive")


def mesh_packages(urdf: str) -> frozenset[str]:
    """The packages the URDF's ``package://`` files are in: what the server may serve."""
    return frozenset(_PACKAGE.findall(urdf))


def movable_joints(urdf: str) -> frozenset[str]:
    """Joints a joint state can set: not fixed and not a mimic."""
    root = ET.fromstring(urdf)
    if root.tag != "robot":
        raise ValueError(f"expected a <robot> URDF, got <{root.tag}>")
    return frozenset(
        joint.get("name")
        for joint in root.iter("joint")
        if joint.get("type") not in (None, "fixed", "floating", "planar")
        and joint.find("mimic") is None
    )


class SimRobot:
    """The robot to show, kept up to date from ROS."""

    def __init__(self, settings: SimSettings | None = None, panel=None):
        self.settings = settings or SimSettings()
        self.panel = panel  # a ParameterPanel, or None
        self.urdf = None
        self.anchor = None  # (WebXR joint index, point in the root link's frame), or None
        self.packages = frozenset()
        self.joints = frozenset()
        self.revision = 0
        self.error = ""
        self.measured = {}
        self.measured_time = None
        self.command = {}
        self.command_time = None

    def set_description(self, urdf: str) -> None:
        try:
            joints = movable_joints(urdf)
        except (ET.ParseError, ValueError) as error:
            self.error = f"Bad URDF on {self.settings.description_topic}: {error}"
            return
        self.error = ""
        if urdf != self.urdf:
            self.urdf, self.packages, self.joints = urdf, mesh_packages(urdf), joints
            self.revision += 1
            self.anchor = None
            anchor = self.panel.hand_anchor if self.panel is not None else None
            if anchor is not None:
                point = link_origin(urdf, anchor[1])
                if point is None:
                    self.error = f"hand_anchor link {anchor[1]} is not in the URDF"
                else:
                    self.anchor = (anchor[0], point)

    def _positions(self, names, positions) -> dict[str, float]:
        prefix = self.settings.joint_prefix
        return {
            name.removeprefix(prefix): float(value)
            for name, value in zip(names, positions)
            if isinstance(value, (int, float)) and isfinite(value)
        }

    def set_measured(self, names, positions, now: float) -> None:
        self.measured.update(self._positions(names, positions))
        self.measured_time = now

    def set_command(self, names, positions, now: float) -> None:
        self.command.update(self._positions(names, positions))
        self.command_time = now


@dataclass(frozen=True)
class Placement:
    """Where Sim shows things, in WebXR coordinates (y up)."""

    origin: tuple[float, float, float]
    forward: tuple[float, float, float]  # horizontal, away from the user
    yaw: float  # rad, the robot's turn about the vertical

    @property
    def right(self):
        fx, _, fz = self.forward
        return (-fz, 0.0, fx)

    def point(self, right: float, up: float, forward: float = 0.0):
        return tuple(
            o + right * r + forward * f + up * u
            for o, r, f, u in zip(self.origin, self.right, self.forward, (0.0, 1.0, 0.0))
        )

    def robot_matrix(self) -> list[float]:
        """Column-major 4x4: the robot's +X away from the user (then yawed), +Z up."""
        fx, _, fz = self.forward
        c, s = cos(self.yaw), sin(self.yaw)
        # x axis: forward turned by yaw toward the user's left; y = z cross x.
        xx, xz = c * fx + s * fz, c * fz - s * fx
        x = (xx, 0.0, xz)
        y = (xz, 0.0, -xx)
        z = (0.0, 1.0, 0.0)
        return [*x, 0.0, *y, 0.0, *z, 0.0, *self.origin, 1.0]

    def facing_user(self) -> list[float]:
        """Euler XYZ that turns a +Z-facing element (box face, text) toward the user."""
        fx, _, fz = self.forward
        return [0.0, atan2(-fx, -fz), 0.0]


def place(head, settings: SimSettings) -> Placement | None:
    """In front of the head, ``distance`` ahead and ``drop`` below; None looking up or down."""
    direction = heading(head) if head is not None else None
    if direction is None:
        return None
    fx, fz = direction
    x, y, z = head.position
    origin = (x + settings.distance * fx, y - settings.drop, z + settings.distance * fz)
    return Placement(origin, (fx, 0.0, fz), radians(settings.yaw_deg))


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _unit(v):
    norm = _dot(v, v) ** 0.5
    return None if norm < 1e-9 else tuple(x / norm for x in v)


def hand_axes(points, side: str):
    """The hand frame's x, y, z in the points' coordinates; None for a degenerate hand."""
    z = _unit(_sub(points[MIDDLE_MCP], points[WRIST]))
    if z is None:
        return None
    across = _sub(points[PINKY_MCP], points[INDEX_MCP])
    y = _unit(_sub(across, tuple(_dot(across, z) * c for c in z)))
    if y is None:
        return None
    x = (y[1] * z[2] - y[2] * z[1], y[2] * z[0] - y[0] * z[2], y[0] * z[1] - y[1] * z[0])
    if side == "left":
        x = tuple(-c for c in x)  # a reflection: the left hand becomes a right one
    return x, y, z


def transform(matrix, point):
    """``point`` through a column-major 4x4 ``matrix``."""
    return tuple(
        matrix[i] * point[0] + matrix[4 + i] * point[1] + matrix[8 + i] * point[2] + matrix[12 + i]
        for i in range(3)
    )


def hand_on_robot(points, side: str, scale: float, robot_matrix, anchor=None):
    """The hand's 25 joints, scaled, with its frame along the robot's root; None if degenerate.

    ``anchor`` (joint index, point in the root's frame) puts that joint on the
    point; None puts the wrist on the root's origin.
    """
    axes = hand_axes(points, side)
    if axes is None:
        return None
    index, at = anchor if anchor is not None else (WRIST, (0.0, 0.0, 0.0))
    base = points[index]
    return [
        transform(
            robot_matrix,
            tuple(a + scale * _dot(_sub(p, base), axis) for a, axis in zip(at, axes)),
        )
        for p in points
    ]


def _rpy_matrix(rpy):
    """URDF rpy (fixed x, y, z) -> 3x3 rows."""
    r, p, y = rpy
    cr, sr, cp, sp, cy, sy = cos(r), sin(r), cos(p), sin(p), cos(y), sin(y)
    return (
        (cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr),
        (sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr),
        (-sp, cp * sr, cp * cr),
    )


def link_origin(urdf: str, link: str):
    """Where ``link``'s origin is in the root link's frame with every joint at 0; None
    if the URDF has no such link."""
    root = ET.fromstring(urdf)
    by_child = {joint.find("child").get("link"): joint for joint in root.iter("joint")
                if joint.find("child") is not None and joint.find("parent") is not None}
    if link not in {element.get("name") for element in root.iter("link")}:
        return None
    point = (0.0, 0.0, 0.0)
    joint = by_child.get(link)
    while joint is not None:
        origin = joint.find("origin")
        xyz = [float(v) for v in (origin.get("xyz", "0 0 0") if origin is not None else "0 0 0").split()]
        rpy = [float(v) for v in (origin.get("rpy", "0 0 0") if origin is not None else "0 0 0").split()]
        rows = _rpy_matrix(rpy)
        point = tuple(_dot(row, point) + offset for row, offset in zip(rows, xyz))
        joint = by_child.get(joint.find("parent").get("link"))
    return point


class PushButton:
    """A box the user pushes with a fingertip or controller: one press per push."""

    def __init__(self, placement: Placement, key: str, label: str, right: float, up: float,
                 size=BACK_SIZE, font_size=0.025, margin=(BUTTON_MARGIN, BUTTON_MARGIN)):
        self.placement = placement
        self.key = key
        self.label = label
        self.size = size
        self.font_size = font_size
        self.margin = margin  # (sideways, up): less than half the gap to a neighbor
        self.center = placement.point(right, up)
        self._label_at = placement.point(right, up, forward=-(size[2] / 2 + 0.002))
        self.hovered = False
        self._armed = False  # a pointer must be away first, so a hand resting there does not fire
        self._pushed_at = None

    def _local(self, point):
        d = [p - c for p, c in zip(point, self.center)]
        right, forward = self.placement.right, self.placement.forward
        return (
            sum(a * b for a, b in zip(d, right)),
            d[1],
            -sum(a * b for a, b in zip(d, forward)),  # toward the user
        )

    def update(self, pointers, now: float) -> bool:
        """Track the pointers; True once one has stayed on the button for BUTTON_HOLD_SEC."""
        width, height, depth = self.size
        inside = hovered = False
        for point in pointers:
            dx, dy, dz = self._local(point)
            if abs(dx) >= width / 2 + self.margin[0] or abs(dy) >= height / 2 + self.margin[1]:
                continue
            if -depth / 2 - BUTTON_DEPTH <= dz <= depth / 2 + BUTTON_MARGIN:
                inside = True
            if -depth / 2 - BUTTON_DEPTH <= dz <= depth / 2 + BUTTON_HOVER:
                hovered = True  # in front of the face, about to push
        self.hovered = hovered or inside
        if not inside:
            self._armed = True
            self._pushed_at = None
            return False
        if not self._armed:
            return False
        if self._pushed_at is None:
            self._pushed_at = now
        if now - self._pushed_at < BUTTON_HOLD_SEC:
            return False
        self._armed = False  # pressed: the pointer must leave before the next press
        return True

    def elements(self, chosen=False):
        colors = CHOSEN_COLORS if chosen else BUTTON_COLORS
        rotation = self.placement.facing_user()
        return [
            Box(
                key=self.key,
                args=list(self.size),
                position=list(self.center),
                rotation=rotation,
                materialType="standard",
                material={"color": colors[self.hovered]},
            ),
            Text(
                self.label,
                key=f"{self.key}-label",
                fontSize=self.font_size,
                color="white",
                anchorX="center",
                anchorY="middle",
                position=list(self._label_at),
                rotation=rotation,
            ),
        ]


def back_button(placement: Placement) -> PushButton:
    return PushButton(placement, BACK_KEY, "Back", *BACK_PLACE)


def label(placement: Placement, key: str, text: str, right: float, up: float, font_size=0.014):
    return Text(
        text, key=key, fontSize=font_size, color="white", outlineWidth=0.001,
        outlineColor="black", anchorX="center", anchorY="middle",
        position=list(placement.point(right, up)), rotation=placement.facing_user(),
    )


def number_text(value) -> str:
    if isinstance(value, float):
        return f"{value:.2f}"
    return "-" if value is None else str(value)


class PanelLayout:
    """The panel's buttons and labels: rows of choices, or - value + for numbers."""

    def __init__(self, placement: Placement, panel):
        self.placement = placement
        self.panel = panel
        self.buttons = []  # (PushButton, control, action)
        self.titles = []
        self.values = []  # (key, control, right, up)
        x, top = PANEL_PLACE
        for i, control in enumerate(panel.controls):
            up = top - i * PANEL_ROW
            base = f"sim-panel-{i}"
            self.titles.append(label(placement, f"{base}-title", control.title, x, up + 0.032))
            if control.choices:
                pitch = PANEL_BUTTON[0] + PANEL_GAP
                for j, choice in enumerate(control.choices):
                    right = x + (j - (len(control.choices) - 1) / 2) * pitch
                    button = PushButton(placement, f"{base}-{j}", str(choice), right, up,
                                        PANEL_BUTTON, font_size=0.0125,
                                        margin=(PANEL_GAP / 2, BUTTON_MARGIN))
                    self.buttons.append((button, control, choice))
            else:
                for j, (sign, text) in enumerate(((-1, "-"), (1, "+"))):
                    button = PushButton(placement, f"{base}-{j}", text,
                                        x + sign * PANEL_STEP_OFFSET, up, PANEL_STEP_BUTTON,
                                        font_size=0.02)
                    self.buttons.append((button, control, sign))
                self.values.append((f"{base}-value", control, x, up))
        self.status_place = (x, top - len(panel.controls) * PANEL_ROW + 0.035)

    def chosen(self, control, action) -> bool:
        return bool(control.choices) and self.panel.values.get(control.parameter) == action

    def value_elements(self):
        for key, control, right, up in self.values:
            value = self.panel.values.get(control.parameter)
            yield key, number_text(value), label(self.placement, key, number_text(value), right, up, 0.018)


class SimView:
    """What Sim shows for one client, as scene operations for the server to send.

    ``step`` returns ``("upsert", [elements])``, ``("remove", [keys])`` and
    ``("end", None)`` (end the XR session) operations.
    """

    def __init__(self, robot: SimRobot):
        self.robot = robot
        self.requested = False
        self.placement = None
        self.button = None
        self.layout = None
        self._held = None  # (grabber, offset from it to the origin) while moving
        self.overlay = "off"
        self.overlay_buttons = []  # (PushButton, mode)
        self._closed = {}  # grabber -> closed at the last step: a grab starts on closing
        self._shown = set()
        self._sent = {}  # key -> what was last sent, to skip repeats
        self._ghost_refresh = None
        self._ghost_phase = 0

    def request(self, active: bool) -> None:
        self.requested = bool(active)

    def _clear(self):
        keys = sorted(self._shown)
        self._shown.clear()
        self._sent.clear()
        self.placement = self.button = self.layout = None
        self._held = None
        self._closed.clear()
        self._ghost_refresh = None
        return [("remove", keys)] if keys else []

    def _status(self, now: float) -> str:
        robot, settings = self.robot, self.robot.settings
        if robot.error:
            return robot.error
        if robot.urdf is None:
            return f"Waiting for {settings.description_topic}"
        if robot.measured_time is None or now - robot.measured_time > STALE_SEC:
            return f"No data on {settings.joint_states_topic}"
        if not robot.joints & robot.measured.keys():
            return f"No joint of the URDF on {settings.joint_states_topic}"
        return ""

    def _robot(self, key, values, **style):
        robot = self.robot
        return Urdf(
            key=key,
            src=f"{URDF_ROUTE}?revision={robot.revision}",
            packages=PACKAGE_ROUTE,  # package://<name>/<path> -> /sim/packages/<name>/<path>
            matrix=self.placement.robot_matrix(),
            jointValues={k: v for k, v in values.items() if k in robot.joints},
            enableJointDrag=False,
            materialType="",  # keep the URDF's own colors
            **style,
        )

    @staticmethod
    def _changed(old, new) -> bool:
        if old is None or old.keys() != new.keys():
            return True
        return any(abs(old[k] - new[k]) > JOINT_TOLERANCE for k in new)

    def _lights(self):
        """The bridge's scene has no lights of its own (Vuer's defaults are replaced)."""
        return [
            HemisphereLight(
                key=LIGHT_KEYS[0], skyColor="#ffffff", groundColor="#6b6b78", intensity=1.6,
            ),
            # From above the user, toward the palm side. Vuer's default would
            # render a shadow map every frame.
            DirectionalLight(
                key=LIGHT_KEYS[1], position=list(self.placement.point(0.3, 1.2, -1.0)),
                intensity=2.0, castShadow=False,
            ),
        ]

    def _build(self, placement):
        """Everything placed at ``placement``; what was sent is sent again."""
        self.placement = placement
        self.button = back_button(placement)
        self._sent = {k: v for k, v in self._sent.items() if k == "revision"}
        upserts = self._lights()
        if self.robot.panel is not None:
            self.layout = PanelLayout(placement, self.robot.panel)
            upserts += self.layout.titles
        self.overlay_buttons = []
        if not self.robot.settings.overlay:
            return upserts
        x, top = OVERLAY_PLACE
        pitch = OVERLAY_BUTTON[0] + PANEL_GAP
        for i, (mode, text) in enumerate(OVERLAY_MODES):
            right = x + (i - (len(OVERLAY_MODES) - 1) / 2) * pitch
            button = PushButton(
                placement, f"sim-overlay-{i}", text, right, top,
                OVERLAY_BUTTON, font_size=0.0105, margin=(PANEL_GAP / 2, BUTTON_MARGIN),
            )
            self.overlay_buttons.append((button, mode))
        upserts.append(label(placement, OVERLAY_TITLE_KEY, "Overlay", x, top + 0.03))
        return upserts

    def _overlay_menu(self, pointers, now):
        upserts = []
        for button, mode in self.overlay_buttons:
            if button.update(pointers, now):
                self.overlay = mode
        for button, mode in self.overlay_buttons:
            chosen = mode == self.overlay
            look = (button.hovered, chosen)
            if self._sent.get(button.key) != look:
                upserts += button.elements(chosen=chosen)
                self._sent[button.key] = look
        return upserts

    @property
    def scale(self) -> float:
        return self.robot.panel.scale if self.robot.panel is not None else 1.0

    def _hand_overlay(self, hands, ops):
        """The user's right hand drawn on the robot (Hand on robot), or its removal."""
        points = hands.get(OVERLAY_SIDE) if self.overlay == "hand" else None
        joints = None
        if points is not None and len(points) == 25:
            joints = hand_on_robot(points, OVERLAY_SIDE, self.scale, self.placement.robot_matrix(),
                                   self.robot.anchor)
        keys = [f"{HAND_JOINT_KEY}-{i}" for i in range(25)] + [HAND_BONES_KEY]
        if joints is None:
            shown = [key for key in keys if key in self._shown]
            if shown:
                ops.append(("remove", shown))
                self._shown.difference_update(shown)
            self._sent.pop(HAND_BONES_KEY, None)
            return []
        last = self._sent.get(HAND_BONES_KEY)
        if last is not None and all(
            max(abs(a - b) for a, b in zip(p, q)) < POINT_TOLERANCE for p, q in zip(joints, last)
        ):
            return []
        self._sent[HAND_BONES_KEY] = joints
        material = {"color": HAND_COLOR, "transparent": True, "opacity": HAND_OPACITY}
        return [
            *(
                Sphere(key=key, args=[HAND_JOINT_RADIUS, 10, 8], position=list(point),
                       materialType="standard", material=material)
                for key, point in zip(keys, joints)
            ),
            Line(
                key=HAND_BONES_KEY,
                points=[list(joints[i]) for bone in BONES for i in bone],
                segments=True, color=HAND_COLOR, lineWidth=3, transparent=True,
                opacity=HAND_OPACITY,
            ),
        ]

    def _handle(self, grabbers):
        """Grab, move or let go of the handle; the upserts that brings."""
        handle = self.placement.point(0.0, HANDLE_UP)
        closed, self._closed = self._closed, {key: shut for key, _, shut in grabbers}
        points = {key: point for key, point, _ in grabbers}
        upserts = []
        if self._held is not None:
            key, offset = self._held
            if self._closed.get(key):
                origin = tuple(p + o for p, o in zip(points[key], offset))
                if max(abs(a - b) for a, b in zip(origin, self.placement.origin)) >= MOVE_STEP:
                    upserts += self._build(replace(self.placement, origin=origin))
            else:
                self._held = None
        near = [
            key for key, point, _ in grabbers
            if sum((a - b) ** 2 for a, b in zip(point, handle)) <= HANDLE_REACH ** 2
        ]
        if self._held is None:
            for key in near:
                if self._closed[key] and not closed.get(key, True):  # closed just now, here
                    offset = tuple(o - p for o, p in zip(self.placement.origin, points[key]))
                    self._held = (key, offset)
                    break
        look = 2 if self._held is not None else int(bool(near))
        if self._sent.get(HANDLE_KEY) != look:
            upserts.append(Sphere(
                key=HANDLE_KEY,
                args=[HANDLE_RADIUS, 16, 12],
                position=list(self.placement.point(0.0, HANDLE_UP)),
                materialType="standard",
                material={"color": HANDLE_COLORS[look]},
            ))
            self._sent[HANDLE_KEY] = look
        return upserts

    def _panel(self, pointers, now, ops):
        layout, panel, upserts = self.layout, self.robot.panel, []
        for button, control, action in layout.buttons:
            if button.update(pointers, now):
                panel.press(control, action)
            look = (button.hovered, layout.chosen(control, action))
            if self._sent.get(button.key) != look:
                upserts += button.elements(chosen=look[1])
                self._sent[button.key] = look
        for key, text, element in layout.value_elements():
            if self._sent.get(key) != text:
                upserts.append(element)
                self._sent[key] = text
        if self._sent.get(PANEL_STATUS_KEY) != panel.error:
            if panel.error:
                upserts.append(label(self.placement, PANEL_STATUS_KEY, panel.error,
                                     *layout.status_place, font_size=0.012))
            elif PANEL_STATUS_KEY in self._shown:
                ops.append(("remove", [PANEL_STATUS_KEY]))
                self._shown.discard(PANEL_STATUS_KEY)
            self._sent[PANEL_STATUS_KEY] = panel.error
        return upserts

    def step(self, now: float, head, pointers, grabbers=(), hands=None):
        if not self.requested:
            return self._clear()
        ops, upserts = [], []
        if self.placement is None:
            placement = place(head, self.robot.settings)
            if placement is None:
                return []
            upserts += self._build(placement)
        upserts += self._handle(grabbers)
        if self._held is not None:
            pointers = []  # no button presses while moving
        if self.button.update(pointers, now):
            self.requested = False
            return [*self._clear(), ("end", None)]

        hovered = self.button.hovered
        if self._sent.get(BACK_KEY) != hovered:
            upserts += self.button.elements()
            self._sent[BACK_KEY] = hovered
        if self.layout is not None:
            upserts += self._panel(pointers, now, ops)
        upserts += self._overlay_menu(pointers, now)
        hands = hands or {}

        status = self._status(now)
        if self._sent.get(STATUS_KEY) != status:
            if status:
                upserts.append(Billboard(
                    Text(status, fontSize=0.02, color="white", outlineWidth=0.002,
                         outlineColor="black", maxWidth=0.5, textAlign="center",
                         anchorX="center", anchorY="top"),
                    key=STATUS_KEY,
                    position=list(self.placement.point(0.0, STATUS_UP)),
                ))
            elif STATUS_KEY in self._shown:
                ops.append(("remove", [STATUS_KEY]))
                self._shown.discard(STATUS_KEY)
            self._sent[STATUS_KEY] = status

        robot = self.robot
        if robot.urdf is not None:
            revision = robot.revision
            if self._sent.get("revision") != revision:
                self._sent = {k: v for k, v in self._sent.items() if k not in (ROBOT_KEY, COMMAND_KEY)}
                self._sent["revision"] = revision
            measured = dict(robot.measured)
            if self._changed(self._sent.get(ROBOT_KEY), measured):
                upserts.append(self._robot(ROBOT_KEY, measured))
                self._sent[ROBOT_KEY] = measured
            if robot.settings.command_topic and robot.command:
                # Joints the command leaves out (the driver decides them) show as measured.
                command = {**measured, **robot.command}
                refresh = self._ghost_refresh is None or now - self._ghost_refresh >= GHOST_REFRESH_SEC
                if refresh or self._changed(self._sent.get(COMMAND_KEY), command):
                    if refresh:
                        self._ghost_phase ^= 1
                        self._ghost_refresh = now
                    upserts.append(self._robot(
                        COMMAND_KEY, command, opacity=GHOST_OPACITY[self._ghost_phase],
                    ))
                    self._sent[COMMAND_KEY] = command
            upserts += self._hand_overlay(hands, ops)

        if upserts:
            ops.insert(0, ("upsert", upserts))
            self._shown.update(element.key for element in upserts)
        return ops
