"""A short text from ROS, shown in front of the XR user."""

from math import hypot

from .events import RigidPose

MAX_LENGTH = 200
DISTANCE = 1.0  # m ahead of the head, on the horizontal
DROP = 0.15  # m below eye level
FOLLOW = 0.35  # m the place ahead may drift before the text moves there
DEFAULT_POSITION = (0.0, 1.45, -DISTANCE)  # before the first head pose


class XrMessage:
    """The latest text. Empty hides it. ``revision`` counts changes."""

    def __init__(self):
        self.text = ""
        self.revision = 0

    def set(self, text):
        text = " ".join(text.split())[:MAX_LENGTH]
        if text != self.text:
            self.text = text
            self.revision += 1


def heading(head: RigidPose):
    """The head's forward axis on the horizontal, (x, z) in WebXR; None looking up or down."""
    qx, qy, qz, qw = head.quaternion
    # -z rotated by the quaternion, flattened.
    fx = -2 * (qx * qz + qw * qy)
    fz = -(1 - 2 * (qx * qx + qy * qy))
    norm = hypot(fx, fz)
    if norm < 1e-3:
        return None
    return fx / norm, fz / norm


def ahead_of(head: RigidPose | None):
    """The place for the text in WebXR coordinates (y up, -z forward)."""
    if head is None:
        return DEFAULT_POSITION
    forward = heading(head)
    if forward is None:  # looking straight up or down: keep it where it was
        return None
    x, y, z = head.position
    return (x + DISTANCE * forward[0], y - DROP, z + DISTANCE * forward[1])


def should_move(shown, target):
    return shown is None or hypot(*(a - b for a, b in zip(shown, target))) >= FOLLOW
