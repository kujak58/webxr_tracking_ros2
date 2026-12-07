"""ament_python entry point and ROS message publishers."""

import argparse
import asyncio
import logging
import sys
from math import isfinite

import rclpy
from geometry_msgs.msg import Pose, PoseArray, PoseStamped
from rcl_interfaces.msg import ParameterDescriptor
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from rclpy.signals import SignalHandlerOptions
from rclpy.utilities import remove_ros_args
from sensor_msgs.msg import Joy
from std_msgs.msg import Bool, Header, String

from .coordinates import default_frame_id, to_rep103
from .message import XrMessage
from .network import resolve_network, tls_context
from .server import make_server, serve
from .tracking import MASKS, VALIDITY, Tracking


def ros_pose(sample, raw):
    if not raw:
        sample = to_rep103(sample)
    pose = Pose()
    pose.position.x, pose.position.y, pose.position.z = sample.position
    pose.orientation.x, pose.orientation.y, pose.orientation.z, pose.orientation.w = sample.quaternion
    return pose


class Bridge(Node):
    def __init__(self, *, raw_requested=False):
        overrides = [Parameter("raw", value=True)] if raw_requested else []
        super().__init__("webxr_tracking_ros2", parameter_overrides=overrides)

    def configure(self):
        defaults = {
            "network.mode": "local",
            "network.host": "",
            "network.listen_host": "",
            "network.port": 8012,
            "cert_file": "",
            "key_file": "",
            "qr_code": True,
            "topic_namespace": "/xr",
            "raw": False,
            "frame_id": "",
            "qos_reliability": "best_effort",
            "qos_depth": 5,
            "stream_fps": 90,
            "tracking_timeout_sec": 0.5,
            "input_mode": "both",
        }
        params = self.declare_parameters("", [
            (name, value, ParameterDescriptor(read_only=True)) for name, value in defaults.items()
        ])
        settings = {param.name: param.value for param in params}
        fps = settings["stream_fps"]
        timeout = settings["tracking_timeout_sec"]
        depth = settings["qos_depth"]
        if not (1 <= fps <= 120 and 1 <= depth <= 1000):
            raise ValueError("Expected stream_fps 1..120 and qos_depth 1..1000")
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("tracking_timeout_sec must be finite and positive")
        self.raw = settings["raw"]
        self.frame_id = settings["frame_id"] or default_frame_id(self.raw)
        if self.frame_id.startswith("/") or any(c.isspace() for c in self.frame_id):
            raise ValueError("frame_id must be without whitespace or a leading slash")
        if settings["input_mode"] not in ("both", "hands", "controllers"):
            raise ValueError("input_mode must be both, hands or controllers")
        reliability = {
            "best_effort": ReliabilityPolicy.BEST_EFFORT,
            "reliable": ReliabilityPolicy.RELIABLE,
        }.get(settings["qos_reliability"])
        if reliability is None:
            raise ValueError("qos_reliability must be best_effort or reliable")

        data_qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST, depth=depth, durability=DurabilityPolicy.VOLATILE,
            reliability=reliability,
        )
        status_qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST, depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
            reliability=ReliabilityPolicy.RELIABLE,
        )
        prefix = settings["topic_namespace"].rstrip("/")
        separator = "/" if settings["topic_namespace"] else ""
        self.msg_types = {}
        self.data_publishers = {}
        for topic in MASKS:
            if topic.endswith("/hand_joints"):
                msg_type = PoseArray
            elif topic.endswith(("/joy", "/hand_gestures")):
                msg_type = Joy
            else:
                msg_type = PoseStamped
            self.msg_types[topic] = msg_type
            self.data_publishers[topic] = self.create_publisher(msg_type, f"{prefix}{separator}{topic}", data_qos)

        topics = [*VALIDITY.values(), "left/tracking_valid", "right/tracking_valid", "connected"]
        self.status_publishers = {
            topic: self.create_publisher(Bool, f"{prefix}{separator}{topic}", status_qos)
            for topic in topics
        }
        # Latched like the status topics: the current text reaches a late bridge.
        self.message = XrMessage()
        self.create_subscription(
            String, f"{prefix}{separator}message", lambda msg: self.message.set(msg.data), status_qos,
        )
        self.tracking = Tracking(
            timeout, self.publish_data, self.publish_status, sample_interval=1.0 / fps,
        )
        return settings

    def publish_data(self, topic, sample, stamp):
        header = Header(stamp=stamp, frame_id=self.frame_id)
        msg_type = self.msg_types[topic]
        if msg_type is PoseStamped:
            message = PoseStamped(header=header, pose=ros_pose(sample, self.raw))
        elif msg_type is PoseArray:
            message = PoseArray(header=header, poses=[ros_pose(pose, self.raw) for pose in sample])
        else:
            message = Joy(header=header, axes=list(sample.axes), buttons=list(sample.buttons))
        self.data_publishers[topic].publish(message)

    def publish_status(self, topic, value):
        self.status_publishers[topic].publish(Bool(data=value))


def main(args=None):
    argv = sys.argv if args is None else [sys.argv[0], *args]
    parser = argparse.ArgumentParser(description="Publish WebXR tracking in ROS coordinates.")
    parser.add_argument("--raw", action="store_true", help="Publish the original WebXR axes.")
    options = parser.parse_args(remove_ros_args(args=argv)[1:])
    logging.basicConfig(level=logging.INFO)
    rclpy.init(args=argv, signal_handler_options=SignalHandlerOptions.NO)
    executor = SingleThreadedExecutor()
    node = None
    try:
        node = Bridge(raw_requested=options.raw)
        settings = node.configure()
        network = resolve_network(
            settings["network.mode"], settings["network.host"], settings["network.port"],
            settings["network.listen_host"],
        )
        tls = tls_context(network.mode, settings["cert_file"], settings["key_file"])
        executor.add_node(node)
        app = make_server(
            network=network, fps=settings["stream_fps"], input_mode=settings["input_mode"],
            tracking=node.tracking, clock=lambda: node.get_clock().now().to_msg(),
            poll_ros=lambda: executor.spin_once(timeout_sec=0), message=node.message,
        )
        asyncio.run(serve(app, network, tls, settings["qr_code"]))
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError) as error:
        logging.error("Server failed to start: %s", error)
        raise SystemExit(1) from error
    finally:
        executor.shutdown()
        if node is not None:
            node.destroy_node()
        rclpy.try_shutdown()
