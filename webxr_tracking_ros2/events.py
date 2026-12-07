"""Decode the tracking events emitted by the bundled Vuer 0.2.0 client."""

from collections.abc import Mapping
from dataclasses import dataclass
from math import dist, isclose, isfinite, sqrt

SIDES = ("left", "right")
JOINT_COUNT = 25
HEAD_KEY = "xr-head"
HANDS_KEY = "xr-hands"
CONTROLLERS_KEY = "xr-controllers"
STATUS_EVENT = "XR_TRACKING_STATUS"
COLLAPSED_HAND_M = 1e-6  # every joint this close to the wrist: no hand


@dataclass(frozen=True)
class RigidPose:
    position: tuple[float, float, float]
    quaternion: tuple[float, float, float, float]


@dataclass(frozen=True)
class JoyState:
    axes: tuple[float, ...]
    buttons: tuple[int, ...]


def number(value):
    if type(value) not in (int, float):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if isfinite(value) else None


def matrix_pose(matrix):
    """Convert a finite, rigid, column-major transform to XYZ and XYZW."""
    if not isinstance(matrix, (list, tuple)) or len(matrix) != 16:
        return None
    values = tuple(map(number, matrix))
    if None in values:
        return None
    xx, yx, zx, w0, xy, yy, zy, w1, xz, yz, zz, w2, x, y, z, w3 = values
    if any(abs(v) > 1e-4 for v in (w0, w1, w2)) or abs(w3 - 1) > 1e-4:
        return None

    a, b, c = (xx, yx, zx), (xy, yy, zy), (xz, yz, zz)
    if any(abs(v) > 1.001 for v in (*a, *b, *c)):
        return None
    cross = (yx * zy - zx * yy, zx * xy - xx * zy, xx * yy - yx * xy)
    if (
        not all(isclose(sum(v * v for v in col), 1.0, abs_tol=1e-3) for col in (a, b, c))
        or abs(sum(u * v for u, v in zip(a, b))) > 1e-3
        or any(abs(u - v) > 1e-3 for u, v in zip(cross, c))
    ):
        return None

    trace = xx + yy + zz
    if trace > 0:
        s = 2 * sqrt(1 + trace)
        q = ((zy - yz) / s, (xz - zx) / s, (yx - xy) / s, s / 4)
    elif xx >= yy and xx >= zz:
        s = 2 * sqrt(1 + xx - yy - zz)
        q = (s / 4, (xy + yx) / s, (xz + zx) / s, (zy - yz) / s)
    elif yy >= zz:
        s = 2 * sqrt(1 + yy - xx - zz)
        q = ((xy + yx) / s, s / 4, (yz + zy) / s, (xz - zx) / s)
    else:
        s = 2 * sqrt(1 + zz - xx - yy)
        q = ((xz + zx) / s, (yz + zy) / s, s / 4, (yx - xy) / s)
    norm = sqrt(sum(v * v for v in q))
    return RigidPose((x, y, z), tuple(v / norm for v in q))


def hand_poses(value):
    if not isinstance(value, (list, tuple)) or len(value) != JOINT_COUNT * 16:
        return None
    poses = tuple(matrix_pose(value[i:i + 16]) for i in range(0, len(value), 16))
    if None in poses:
        return None
    # While a hand is out of view, Quest Browser keeps reporting it with every
    # joint at one pose. That is no hand.
    wrist = poses[0].position
    if all(dist(pose.position, wrist) < COLLAPSED_HAND_M for pose in poses):
        return None
    return poses


def controller_joy(state):
    if not isinstance(state, Mapping):
        return None
    touchpad = state.get("touchpad")
    buttons = tuple(state.get(key) for key in ("trigger", "squeeze", "thumbstick", "aButton", "bButton"))
    if any(type(button) is not bool for button in buttons):
        return None
    if touchpad is not False and touchpad not in ("pressed", "touched"):
        return None
    pad_axes = state.get("touchpadValue")
    stick_axes = state.get("thumbstickValue")
    if any(not isinstance(v, (list, tuple)) or len(v) != 2 for v in (pad_axes, stick_axes)):
        return None
    axes = tuple(map(number, (state.get("triggerValue"), state.get("squeezeValue"), *pad_axes, *stick_axes)))
    if any(v is None for v in axes) or any(abs(v) > 3.402823466e38 for v in axes):
        return None
    trigger, squeeze, thumbstick, a, b = buttons
    return JoyState(axes, tuple(map(int, (trigger, squeeze, touchpad == "pressed", thumbstick, a, b, bool(touchpad)))))


def hand_gestures(state):
    if not isinstance(state, Mapping):
        return None
    axes = tuple(map(number, (state.get("pinchValue"), state.get("squeezeValue"))))
    buttons = (state.get("pinch"), state.get("squeeze"))
    if any(v is None or not 0 <= v <= 3.402823466e38 for v in axes):
        return None
    if any(type(v) is not bool for v in buttons):
        return None
    return JoyState(axes, tuple(map(int, buttons)))
