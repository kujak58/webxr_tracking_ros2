from math import sqrt

import pytest

from webxr_tracking_ros2.coordinates import to_rep103
from webxr_tracking_ros2.events import RigidPose


@pytest.mark.parametrize(("webxr", "ros"), [
    ((1, 0, 0), (0, -1, 0)),
    ((0, 1, 0), (0, 0, 1)),
    ((0, 0, -1), (1, 0, 0)),
])
def test_webxr_directions_become_ros_directions(webxr, ros):
    result = to_rep103(RigidPose(webxr, (0, 0, 0, 1)))
    assert result.position == ros
    assert result.quaternion == (0, 0, 0, 1)


def test_webxr_turn_about_up_becomes_ros_yaw():
    half = sqrt(0.5)
    result = to_rep103(RigidPose((0.3, 1.1, -0.4), (0, half, 0, half)))
    assert result.position == pytest.approx((0.4, -0.3, 1.1))
    assert result.quaternion == pytest.approx((0, 0, half, half))


def test_webxr_turn_about_forward_becomes_ros_roll():
    half = sqrt(0.5)
    result = to_rep103(RigidPose((0, 0, 0), (0, 0, -half, half)))
    assert result.quaternion == pytest.approx((half, 0, 0, half))
