"""Sim: show a robot from ROS in XR, with its measured and commanded joints.

The robot comes from ``robot_description`` (URDF) and joint states. It stands at
a fixed place in front of the user, chosen when Sim starts: its base frame like
``xr_origin`` (+X away from the user, +Z up), turned by ``yaw_deg``. A Back
button beside it ends the XR session when a fingertip or controller pushes it.
All calls are made on the Vuer event loop.
"""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from math import atan2, cos, hypot, isfinite, radians, sin

from vuer.events import ServerEvent
from vuer.schemas import Billboard, Box, DirectionalLight, HemisphereLight, Text, Urdf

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
# Back button: size (m), place beside the robot base (m: toward the user's
# right, up), how far a pointer may be off its face, and how long it must stay
# pushed: a hand passing through does not end the session.
BACK_SIZE = (0.12, 0.05, 0.015)
BACK_PLACE = (-0.2, 0.05)
BACK_MARGIN = 0.015
BACK_DEPTH = 0.03
BACK_HOVER = 0.08
BACK_HOLD_SEC = 0.25
BACK_COLORS = ("#3b4257", "#5b6cff")  # idle, hovered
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

    def __init__(self, settings: SimSettings | None = None):
        self.settings = settings or SimSettings()
        self.urdf = None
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


class BackButton:
    """A box the user pushes with a fingertip or controller."""

    def __init__(self, placement: Placement):
        self.placement = placement
        self.center = placement.point(*BACK_PLACE)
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
        """Track the pointers; True once one has stayed on the button for BACK_HOLD_SEC."""
        width, height, depth = BACK_SIZE
        inside = hovered = False
        for point in pointers:
            dx, dy, dz = self._local(point)
            if (
                abs(dx) <= width / 2 + BACK_MARGIN
                and abs(dy) <= height / 2 + BACK_MARGIN
                and -depth / 2 - BACK_DEPTH <= dz <= depth / 2 + BACK_MARGIN
            ):
                inside = True
            if hypot(dx, dy, dz) <= BACK_HOVER:
                hovered = True
        self.hovered = hovered or inside
        if not inside:
            self._armed = True
            self._pushed_at = None
            return False
        if not self._armed:
            return False
        if self._pushed_at is None:
            self._pushed_at = now
        return now - self._pushed_at >= BACK_HOLD_SEC

    def elements(self):
        rotation = self.placement.facing_user()
        label = self.placement.point(*BACK_PLACE, forward=-(BACK_SIZE[2] / 2 + 0.002))
        return [
            Box(
                key=BACK_KEY,
                args=list(BACK_SIZE),
                position=list(self.center),
                rotation=rotation,
                materialType="standard",
                material={"color": BACK_COLORS[self.hovered]},
            ),
            Text(
                "Back",
                key=BACK_LABEL_KEY,
                fontSize=0.025,
                color="white",
                anchorX="center",
                anchorY="middle",
                position=list(label),
                rotation=rotation,
            ),
        ]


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
        self.placement = self.button = None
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

    def step(self, now: float, head, pointers):
        if not self.requested:
            return self._clear()
        ops, upserts = [], []
        if self.placement is None:
            self.placement = place(head, self.robot.settings)
            if self.placement is None:
                return []
            self.button = BackButton(self.placement)
            upserts += self._lights()
        if self.button.update(pointers, now):
            self.requested = False
            return [*self._clear(), ("end", None)]

        hovered = self.button.hovered
        if self._sent.get(BACK_KEY) != hovered:
            upserts += self.button.elements()
            self._sent[BACK_KEY] = hovered

        status = self._status(now)
        if self._sent.get(STATUS_KEY) != status:
            if status:
                upserts.append(Billboard(
                    Text(status, fontSize=0.02, color="white", outlineWidth=0.002,
                         outlineColor="black", maxWidth=0.5, textAlign="center",
                         anchorX="center", anchorY="top"),
                    key=STATUS_KEY,
                    position=list(self.placement.point(0.0, -0.04)),
                ))
            elif STATUS_KEY in self._shown:
                ops.append(("remove", [STATUS_KEY]))
                self._shown.discard(STATUS_KEY)
            self._sent[STATUS_KEY] = status

        robot = self.robot
        if robot.urdf is not None:
            revision = robot.revision
            if self._sent.get("revision") != revision:
                self._sent = {k: v for k, v in self._sent.items() if k in (BACK_KEY, STATUS_KEY)}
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

        if upserts:
            ops.insert(0, ("upsert", upserts))
            self._shown.update(element.key for element in upserts)
        return ops
