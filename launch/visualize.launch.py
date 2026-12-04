from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    share = Path(get_package_share_directory("webxr_tracking_ros2"))
    topic_namespace = LaunchConfiguration("topic_namespace")
    return LaunchDescription([
        DeclareLaunchArgument("rviz", default_value="true", description="Open the RViz window"),
        DeclareLaunchArgument("topic_namespace", default_value="/xr", description="Bridge topic namespace"),
        Node(
            package="webxr_tracking_ros2",
            executable="rviz_markers",
            parameters=[{"topic_namespace": ParameterValue(topic_namespace, value_type=str)}],
            output="screen",
        ),
        Node(
            package="rviz2",
            executable="rviz2",
            arguments=["-d", str(share / "rviz" / "tracking.rviz")],
            condition=IfCondition(LaunchConfiguration("rviz")),
            output="screen",
        ),
    ])
