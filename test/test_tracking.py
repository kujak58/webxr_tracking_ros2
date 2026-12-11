from math import cos, pi, sin

import pytest

from webxr_tracking_ros2.events import (
    CONTROLLERS_KEY, HANDS_KEY, HEAD_KEY, STATUS_EVENT,
    JoyState, controller_joy, hand_gestures, hand_poses, matrix_pose,
)
from webxr_tracking_ros2.tracking import Tracking

IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
CONTROLLER = {
    "trigger": True, "squeeze": True, "touchpad": "touched", "thumbstick": False,
    "aButton": True, "bButton": False, "triggerValue": 0.75, "squeezeValue": 0.5,
    "touchpadValue": [-0.2, 0.3], "thumbstickValue": [0.9, -0.8],
}
GESTURES = {"pinch": True, "squeeze": False, "pinchValue": 0.008, "squeezeValue": 0.09}
# 25 joints 1 cm apart along x
HAND = [v for i in range(25) for v in (*IDENTITY[:12], 0.01 * i, 0, 0, 1)]


@pytest.mark.parametrize("axis,angle", [(2, pi / 2), (0, pi), (1, pi), (2, pi)])
def test_column_major_quaternion(axis, angle):
    matrix = IDENTITY.copy()
    a, b = (axis + 1) % 3, (axis + 2) % 3
    matrix[4 * a + a] = matrix[4 * b + b] = cos(angle)
    matrix[4 * a + b], matrix[4 * b + a] = sin(angle), -sin(angle)
    matrix[12:15] = [2, -3, 4]
    pose = matrix_pose(matrix)
    expected = [0, 0, 0, cos(angle / 2)]
    expected[axis] = sin(angle / 2)
    assert pose.position == (2, -3, 4)
    assert pose.quaternion == pytest.approx(expected)


@pytest.mark.parametrize("matrix", [
    None, [0] * 16, IDENTITY[:-1], [float("nan"), *IDENTITY[1:]], [True, *IDENTITY[1:]],
    [-1, *IDENTITY[1:]], [2, *IDENTITY[1:]], [1, 0.2, *IDENTITY[2:]], [10**500, *IDENTITY[1:]],
])
def test_invalid_pose_matrices(matrix):
    assert matrix_pose(matrix) is None


def test_complete_hand_preserves_joint_order():
    frame = []
    for i in range(25):
        matrix = IDENTITY.copy()
        matrix[12] = i
        frame.extend(matrix)
    assert [pose.position[0] for pose in hand_poses(frame)] == list(range(25))
    assert hand_poses(frame[16:]) is None
    frame[24 * 16] = None
    assert hand_poses(frame) is None


def test_hand_with_every_joint_at_one_pose_is_no_hand():
    # What Quest Browser sends while the hand is out of view
    out_of_view = [*IDENTITY[:12], 0, 1.0286, 0, 1] * 25
    assert hand_poses(out_of_view) is None
    assert hand_poses(HAND) is not None


def test_input_mapping_preserves_vuer_states_and_axes():
    assert controller_joy(CONTROLLER) == JoyState(
        (0.75, 0.5, -0.2, 0.3, 0.9, -0.8), (1, 1, 0, 0, 1, 0, 1),
    )
    assert controller_joy({**CONTROLLER, "touchpad": "pressed"}).buttons[2] == 1
    assert controller_joy({**CONTROLLER, "thumbstickValue": []}) is None
    assert controller_joy({**CONTROLLER, "triggerValue": 1e100}) is None
    assert hand_gestures(GESTURES) == JoyState((0.008, 0.09), (1, 0))
    assert hand_gestures({**GESTURES, "pinchValue": float("inf")}) is None


@pytest.fixture
def bridge():
    output, status = [], {}
    state = Tracking(0.5, lambda *sample: output.append(sample), status.__setitem__)
    return state, output, status


def test_tracking_loss_masks_cached_native_matrices_and_recovers(bridge):
    state, output, status = bridge
    assert not any(status.values())
    assert state.connect("quest")
    assert not state.connect("second")
    state.receive("quest", "HEAD_MOVE", HEAD_KEY, {"matrix": IDENTITY}, 0.1, "no mask")
    assert not output
    state.receive("quest", STATUS_EVENT, None, 1 | 8, 0.2, None)
    state.receive("quest", "HEAD_MOVE", HEAD_KEY, {"matrix": IDENTITY}, 0.3, "ROS timestamp")
    state.receive("quest", "CONTROLLER_MOVE", CONTROLLERS_KEY, {
        "left": IDENTITY, "leftState": CONTROLLER, "right": IDENTITY,
    }, 0.3, None)
    assert [item[0] for item in output] == ["head/pose", "left/controller_pose", "left/joy"]
    assert output[0][2] == "ROS timestamp"
    assert status["head/tracking_valid"] and status["left/controller_valid"] and status["left/joy_valid"]
    assert not status["right/tracking_valid"]
    state.receive("quest", STATUS_EVENT, None, 1, 0.35, None)
    state.receive("quest", "CONTROLLER_MOVE", CONTROLLERS_KEY, {
        "left": IDENTITY, "leftState": CONTROLLER,
    }, 0.4, None)
    assert len(output) == 3
    assert not status["left/tracking_valid"] and not status["left/joy_valid"]
    assert status["head/tracking_valid"]
    state.receive("quest", STATUS_EVENT, None, 1 | 8, 0.5, None)
    assert not status["left/controller_valid"]
    state.receive("quest", "CONTROLLER_MOVE", CONTROLLERS_KEY, {"left": IDENTITY}, 0.6, None)
    assert status["left/controller_valid"] and not status["left/joy_valid"]


def test_partial_hands_timeouts_and_reconnect(bridge):
    state, output, status = bridge
    state.connect("quest")
    state.receive("quest", STATUS_EVENT, None, 2 | 4, 0.0, None)
    state.receive("quest", "HAND_MOVE", HANDS_KEY, {
        "left": HAND, "leftState": GESTURES, "right": HAND[16:],
    }, 0.1, None)
    assert len(output[0][1]) == 25
    assert status["left/hand_valid"] and status["left/hand_gestures_valid"]
    assert not status["right/hand_valid"]
    state.receive("quest", STATUS_EVENT, None, 2, 0.4, None)
    state.expire(0.7)
    assert status["connected"] and not status["left/tracking_valid"]
    state.receive("quest", "HAND_MOVE", HANDS_KEY, {"left": HAND}, 0.8, None)
    assert status["left/hand_valid"]
    state.expire(0.95)
    assert not status["left/hand_valid"]
    state.receive("quest", STATUS_EVENT, None, 2, 1.0, None)
    state.receive("quest", "HAND_MOVE", "unrelated", {"left": HAND}, 1.1, None)
    assert not status["left/hand_valid"]
    state.disconnect("other")
    assert status["connected"]
    state.disconnect("quest")
    assert not any(status.values())
    assert state.connect("reconnected")
    state.receive("quest", STATUS_EVENT, None, 2, 1.2, None)
    state.receive("reconnected", "HAND_MOVE", HANDS_KEY, {"left": HAND}, 1.3, None)
    assert not status["left/hand_valid"]


def test_slow_stream_uses_sample_interval_without_delaying_status_expiry():
    statuses = {}
    tracker = Tracking(0.5, lambda *args: None, statuses.__setitem__, sample_interval=1.0)
    tracker.connect("client")
    tracker.receive("client", STATUS_EVENT, None, 1, 0.0, None)
    tracker.receive("client", "HEAD_MOVE", HEAD_KEY, {"matrix": IDENTITY}, 0.0, "stamp")
    tracker.receive("client", STATUS_EVENT, None, 1, 0.4, None)
    tracker.expire(0.75)
    assert statuses["head/tracking_valid"]
    tracker.expire(0.91)
    assert not statuses["head/tracking_valid"]


def hand_with_gap(gap):
    """HAND, with the thumb tip (joint 4) ``gap`` from the index tip (joint 9) along y."""
    joints = [HAND[16 * i:16 * i + 16] for i in range(25)]
    thumb = list(joints[9])
    thumb[13] = gap
    joints[4] = thumb
    return [v for joint in joints for v in joint]


def test_grabbers_pinch_with_a_gap_and_squeeze(bridge):
    state, _, _ = bridge
    state.connect("quest")
    state.receive("quest", STATUS_EVENT, None, 4 | 8, 0.0, None)

    def pinch(gap, t):
        state.receive("quest", "HAND_MOVE", HANDS_KEY, {"right": hand_with_gap(gap)}, t, None)
        [(stream, point, closed)] = state.grabbers
        assert stream == "right/hand_joints" and point == pytest.approx((0.09, gap / 2, 0.0))
        return closed

    assert [pinch(g, 0.1 + i / 100) for i, g in enumerate((0.05, 0.03, 0.015, 0.03, 0.045, 0.03))] == [
        False, False, True, True, False, False,
    ]
    state.receive("quest", STATUS_EVENT, None, 8, 0.2, None)
    state.receive("quest", "CONTROLLER_MOVE", CONTROLLERS_KEY, {
        "left": IDENTITY, "leftState": CONTROLLER,
    }, 0.21, None)
    assert state.grabbers == [("left/controller_pose", (0.0, 0.0, 0.0), True)]
    state.receive("quest", "CONTROLLER_MOVE", CONTROLLERS_KEY, {
        "left": IDENTITY, "leftState": {**CONTROLLER, "squeeze": False},
    }, 0.22, None)
    assert state.grabbers == [("left/controller_pose", (0.0, 0.0, 0.0), False)]
    state.disconnect("quest")
    assert state.grabbers == []
