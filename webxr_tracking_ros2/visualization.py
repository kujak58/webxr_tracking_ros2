"""Render tracking poses in RViz using standard ROS markers."""

import rclpy
from geometry_msgs.msg import Point, PoseArray, PoseStamped, Vector3
from rclpy.duration import Duration
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
from std_msgs.msg import Bool, ColorRGBA
from visualization_msgs.msg import Marker, MarkerArray

from .events import JOINT_COUNT

# The WebXR joint order starts at the wrist, then follows each finger to its tip.
FINGERS = (
    (0, 1, 2, 3, 4),
    (0, 5, 6, 7, 8, 9),
    (0, 10, 11, 12, 13, 14),
    (0, 15, 16, 17, 18, 19),
    (0, 20, 21, 22, 23, 24),
)
BONES = tuple((a, b) for finger in FINGERS for a, b in zip(finger, finger[1:]))
PALM = (0, 1, 6, 0, 6, 11, 0, 11, 16, 0, 16, 21)
COLORS = {
    "left": (0.22, 0.76, 0.98),
    "right": (1.0, 0.52, 0.22),
}
STREAMS = (
    ("head", "head/pose", "head/tracking_valid", PoseStamped),
    ("left", "left/hand_joints", "left/hand_valid", PoseArray),
    ("right", "right/hand_joints", "right/hand_valid", PoseArray),
)


def make_marker(header, name, marker_id, marker_type, size, color):
    marker = Marker(
        header=header, ns=name, id=marker_id, type=marker_type,
        scale=Vector3(x=size[0], y=size[1], z=size[2]),
        color=ColorRGBA(r=color[0], g=color[1], b=color[2], a=color[3]),
        lifetime=Duration(seconds=2.5).to_msg(),
    )
    marker.pose.orientation.w = 1.0
    return marker


def head_markers(message, raw):
    width, height, depth = 0.19, 0.10, 0.08
    size = (width, height, depth) if raw else (depth, width, height)
    box = make_marker(message.header, "head", 0, Marker.CUBE, size, (0.76, 0.83, 0.94, 1.0))
    box.pose = message.pose

    forward = make_marker(message.header, "head", 1, Marker.ARROW,
                          (0.012, 0.027, 0.022), (1.0, 0.64, 0.20, 1.0))
    forward.pose = message.pose
    # The points are local to the headset: forward is -Z in WebXR and +X in ROS.
    distances = (depth / 2, depth / 2 + 0.07)
    forward.points = [Point(z=-d) if raw else Point(x=d) for d in distances]
    return [box, forward]


def hand_markers(side, message):
    positions = [pose.position for pose in message.poses]
    color = COLORS[side]
    palm = make_marker(message.header, side, 0, Marker.TRIANGLE_LIST, (1.0, 1.0, 1.0), (*color, 0.44))
    palm.points = [positions[index] for index in PALM]
    bones = make_marker(message.header, side, 1, Marker.LINE_LIST, (0.006, 0.0, 0.0), (*color, 1.0))
    bones.points = [positions[index] for pair in BONES for index in pair]
    joints = make_marker(message.header, side, 2, Marker.SPHERE_LIST, (0.011, 0.011, 0.011), (*color, 1.0))
    joints.points = positions
    return [palm, bones, joints]


class TrackingMarkers(Node):
    def __init__(self):
        super().__init__("webxr_tracking_markers")
        namespace = self.declare_parameter("topic_namespace", "/xr").value
        self.raw = self.declare_parameter("raw", False).value
        prefix = namespace.rstrip("/") + "/" if namespace else ""
        self.publisher = self.create_publisher(MarkerArray, f"{prefix}markers", 10)
        self.valid = {}
        self.latest = {}
        self.visible = {}

        status_qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        for name, pose_topic, status_topic, msg_type in STREAMS:
            self.create_subscription(
                msg_type, f"{prefix}{pose_topic}",
                lambda message, name=name: self.receive_pose(name, message), qos_profile_sensor_data,
            )
            self.create_subscription(
                Bool, f"{prefix}{status_topic}",
                lambda message, name=name: self.set_valid(name, message.data), status_qos,
            )

    def receive_pose(self, name, message):
        if name != "head" and len(message.poses) != JOINT_COUNT:
            self.latest.pop(name, None)
            self.clear_markers(name)
            return
        self.latest[name] = message
        if self.valid.get(name):
            self.publish_pose(name, message)

    def set_valid(self, name, valid):
        self.valid[name] = valid
        if valid:
            if name in self.latest:
                self.publish_pose(name, self.latest[name])
        else:
            self.latest.pop(name, None)
            self.clear_markers(name)

    def publish_pose(self, name, message):
        markers = head_markers(message, self.raw) if name == "head" else hand_markers(name, message)
        self.publisher.publish(MarkerArray(markers=markers))
        self.visible[name] = markers

    def clear_markers(self, name):
        previous = self.visible.pop(name, ())
        if previous:
            self.publisher.publish(MarkerArray(markers=[
                Marker(header=marker.header, ns=name, id=marker.id, action=Marker.DELETE)
                for marker in previous
            ]))


def main(args=None):
    rclpy.init(args=args)
    node = TrackingMarkers()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
