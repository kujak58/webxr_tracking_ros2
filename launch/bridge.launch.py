"""Compatibility entry point for tracking.launch.py."""

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource


def generate_launch_description():
    share = Path(get_package_share_directory("webxr_tracking_ros2"))
    return LaunchDescription([
        IncludeLaunchDescription(PythonLaunchDescriptionSource(str(share / "launch/tracking.launch.py"))),
    ])
