"""ament_python entry point and ROS message publishers."""

import argparse
import asyncio
import logging
import sys
from math import isfinite
from time import monotonic

import rclpy
from geometry_msgs.msg import Pose, PoseArray, PoseStamped
from rcl_interfaces.msg import ParameterDescriptor, ParameterType
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter, parameter_value_to_python
from rclpy.parameter_client import AsyncParameterClient
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from rclpy.signals import SignalHandlerOptions
from rclpy.utilities import remove_ros_args
from sensor_msgs.msg import JointState, Joy
from std_msgs.msg import Bool, Header, String

from .coordinates import default_frame_id, to_rep103
from .message import XrMessage
from .network import resolve_network, tls_context
from .panel import ParameterPanel, load_panel
from .server import make_server, serve
from .sim import SimRobot, SimSettings
from .tracking import MASKS, VALIDITY, Tracking

# ROS callbacks run between WebSocket events: up to this many every 20 ms, so a
# 100 Hz joint state cannot fall behind.
CALLBACKS_PER_POLL = 4
PANEL_REFRESH_SEC = 1.0  # how often the panel reads its node's parameters
PANEL_NOTICE_SEC = 4.0  # how long a rejected change stays on the panel


def package_share(name):
    from ament_index_python.packages import get_package_share_directory

    return get_package_share_directory(name)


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
            "sim.enabled": True,
            "sim.robot_description_topic": "/robot_description",
            "sim.joint_states_topic": "/joint_states",
            "sim.command_topic": "",
            "sim.joint_prefix": "",
            "sim.fps": 30,
            "sim.distance": 0.45,
            "sim.drop": 0.25,
            "sim.yaw_deg": 0.0,
            "sim.panel_file": "",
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
        self.sim = self.configure_sim(settings, status_qos) if settings["sim.enabled"] else None
        return settings

    def configure_sim(self, settings, description_qos):
        panel = self.configure_panel(settings["sim.panel_file"]) if settings["sim.panel_file"] else None
        sim = SimRobot(SimSettings(**{
            name: settings[f"sim.{name}"] for name in (
                "joint_states_topic", "command_topic", "joint_prefix", "fps", "distance", "drop",
                "yaw_deg",
            )
        }, description_topic=settings["sim.robot_description_topic"]), panel=panel)
        joint_qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST, depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
        )
        self.create_subscription(
            String, sim.settings.description_topic, lambda msg: sim.set_description(msg.data),
            description_qos,
        )
        self.create_subscription(
            JointState, sim.settings.joint_states_topic,
            lambda msg: sim.set_measured(msg.name, msg.position, monotonic()), joint_qos,
        )
        if sim.settings.command_topic:
            self.create_subscription(
                JointState, sim.settings.command_topic,
                lambda msg: sim.set_command(msg.name, msg.position, monotonic()), joint_qos,
            )
        return sim

    def configure_panel(self, path):
        """Sim's panel: read and set the parameters a panel file names."""
        node_name, controls = load_panel(path)
        panel = ParameterPanel(node_name, controls)
        client = AsyncParameterClient(self, node_name)
        names = [control.parameter for control in controls]
        # reading: when the pending read was sent (a node that restarts may never answer it)
        state = {"reading": None, "rejected": None}  # rejected: (reason, time)

        def rejection():
            rejected = state["rejected"]
            if rejected is not None and monotonic() - rejected[1] < PANEL_NOTICE_SEC:
                return rejected[0]
            return ""

        def read(future):
            state["reading"] = None
            try:
                values = future.result().values
            except Exception as error:  # noqa: BLE001 - the node went away during the call
                panel.error = f"{node_name}: {error}"
                return
            missing = [n for n, v in zip(names, values) if v.type == ParameterType.PARAMETER_NOT_SET]
            panel.set_values({
                n: parameter_value_to_python(v) for n, v in zip(names, values) if n not in missing
            })
            panel.error = (f"{node_name} has no {', '.join(missing)}" if missing else "") or rejection()

        def refresh():
            if not client.services_are_ready():
                panel.error = f"Waiting for {node_name}"
            elif state["reading"] is None or monotonic() - state["reading"] > 3 * PANEL_REFRESH_SEC:
                state["reading"] = monotonic()
                client.get_parameters(names, callback=read)

        def changed(event):
            if event.node == node_name:
                panel.set_values({
                    p.name: parameter_value_to_python(p.value)
                    for p in (*event.new_parameters, *event.changed_parameters)
                })

        def done(name, value, future):
            try:
                result = future.result().results[0]
            except Exception as error:  # noqa: BLE001
                result = None
                reason = str(error)
            if result is not None and result.successful:
                state["rejected"] = None
                panel.error = ""
                return
            reason = result.reason if result is not None else reason
            state["rejected"] = (f"{name} {value!r} refused: {reason}", monotonic())
            panel.error = rejection()
            self.get_logger().warning(panel.error)

        def request(name, value):
            client.set_parameters(
                [Parameter(name, value=value)], callback=lambda future: done(name, value, future),
            )

        panel.request = request
        client.on_parameter_event(changed)
        self.create_timer(PANEL_REFRESH_SEC, refresh)
        return panel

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


def poll(executor):
    for _ in range(CALLBACKS_PER_POLL):
        executor.spin_once(timeout_sec=0)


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
            poll_ros=lambda: poll(executor), message=node.message,
            sim=node.sim, package_dir=package_share,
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
