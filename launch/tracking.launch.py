from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

ARGUMENTS = {
    "network": ("network.mode", "Connection mode (local or tailscale)"),
    "host": ("network.host", "Advertised IP or DNS name in the TLS certificate"),
    "listen_host": ("network.listen_host", "Server bind address"),
    "port": ("network.port", "HTTPS and WSS listening port"),
    "stream_fps": ("stream_fps", "Target tracking rate in Hz (1–120)"),
    "cert_file": ("cert_file", "PEM server certificate or full chain"),
    "key_file": ("key_file", "PEM server private key"),
    "sim_description": ("sim.robot_description_topic", "Sim: URDF topic (std_msgs/String)"),
    "sim_joint_states": ("sim.joint_states_topic", "Sim: measured joints (sensor_msgs/JointState)"),
    "sim_command": ("sim.command_topic", "Sim: commanded joints in URDF terms; shown as a ghost"),
    "sim_distance": ("sim.distance", "Sim: m from the head to the robot base, on the horizontal"),
    "sim_drop": ("sim.drop", "Sim: m from eye level down to the robot base"),
    "sim_yaw_deg": ("sim.yaw_deg", "Sim: turn of the robot about the vertical, degrees"),
    "sim_panel": ("sim.panel_file", "Sim: YAML of buttons that set a node's parameters"),
}
INTEGERS = ("port", "stream_fps")
FLOATS = ("sim_distance", "sim_drop", "sim_yaw_deg")


def launch_tracking(context):
    config = LaunchConfiguration("config_file").perform(context)
    overrides = {}
    for name, (parameter, _) in ARGUMENTS.items():
        value = LaunchConfiguration(name).perform(context)
        if value:
            overrides[parameter] = (
                int(value) if name in INTEGERS else float(value) if name in FLOATS else value
            )
    for name, parameter in (("raw", "raw"), ("sim", "sim.enabled"), ("sim_overlay", "sim.overlay")):
        value = LaunchConfiguration(name).perform(context)
        if value:
            overrides[parameter] = value == "true"
    return [Node(
        package="webxr_tracking_ros2",
        executable="bridge",
        parameters=[config, overrides],
        output="screen",
        output_format="{line}",
    )]


def generate_launch_description():
    share = Path(get_package_share_directory("webxr_tracking_ros2"))
    return LaunchDescription([
        DeclareLaunchArgument("config_file", default_value=str(share / "config" / "bridge.yaml")),
        DeclareLaunchArgument(
            "raw", default_value="", choices=["", "true", "false"],
            description="Publish original WebXR axes when true; otherwise use the YAML setting.",
        ),
        DeclareLaunchArgument(
            "sim", default_value="", choices=["", "true", "false"],
            description="Offer the Sim button (a robot from ROS in XR); empty uses the YAML setting.",
        ),
        DeclareLaunchArgument(
            "sim_overlay", default_value="", choices=["", "true", "false"],
            description="Sim: offer the hand/robot Overlay menu (robot hands); empty uses the YAML.",
        ),
        *(DeclareLaunchArgument(name, default_value="", description=description)
          for name, (_, description) in ARGUMENTS.items()),
        OpaqueFunction(function=launch_tracking),
    ])
