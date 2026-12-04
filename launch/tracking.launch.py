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
}


def launch_tracking(context):
    config = LaunchConfiguration("config_file").perform(context)
    overrides = {}
    for name, (parameter, _) in ARGUMENTS.items():
        value = LaunchConfiguration(name).perform(context)
        if value:
            overrides[parameter] = int(value) if name in ("port", "stream_fps") else value
    raw = LaunchConfiguration("raw").perform(context)
    if raw:
        overrides["raw"] = raw == "true"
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
        *(DeclareLaunchArgument(name, default_value="", description=description)
          for name, (_, description) in ARGUMENTS.items()),
        OpaqueFunction(function=launch_tracking),
    ])
