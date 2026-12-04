"""Coordinate conventions used for published XR poses."""

from .events import RigidPose

ROS_FRAME_ID = "xr_origin"
RAW_FRAME_ID = "webxr"


def default_frame_id(raw: bool) -> str:
    return RAW_FRAME_ID if raw else ROS_FRAME_ID


def to_rep103(pose: RigidPose) -> RigidPose:
    """Re-express both pose frames in the ROS forward-left-up basis."""
    x, y, z = pose.position
    qx, qy, qz, qw = pose.quaternion
    # C rotates WebXR axes into ROS axes. C R C^-1 rotates the quaternion's
    # vector part by C and preserves its scalar part.
    return RigidPose((-z, -x, y), (-qz, -qx, qy, qw))
