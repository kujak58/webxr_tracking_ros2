from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue

from webxr_tracking_ros2.coordinates import default_frame_id


def launch_visualization(context, share):
    raw = LaunchConfiguration("raw").perform(context) == "true"
    frame = LaunchConfiguration("frame_id").perform(context) or default_frame_id(raw)
    return [
        Node(
            package="webxr_tracking_ros2",
            executable="rviz_markers",
            parameters=[{
                "topic_namespace": ParameterValue(LaunchConfiguration("topic_namespace"), value_type=str),
                "raw": raw,
            }],
            output="screen",
        ),
        Node(
            package="rviz2",
            executable="rviz2",
            arguments=["-d", str(share / "rviz" / "tracking.rviz"), "--fixed-frame", frame],
            condition=IfCondition(LaunchConfiguration("rviz")),
            output="screen",
        ),
    ]


def generate_launch_description():
    share = Path(get_package_share_directory("webxr_tracking_ros2"))
    return LaunchDescription([
        DeclareLaunchArgument("rviz", default_value="true", description="Open the RViz window"),
        DeclareLaunchArgument("topic_namespace", default_value="/xr", description="Bridge topic namespace"),
        DeclareLaunchArgument(
            "raw", default_value="false", choices=["true", "false"], description="Match the bridge's raw mode",
        ),
        DeclareLaunchArgument("frame_id", default_value="", description="Override the RViz fixed frame"),
        OpaqueFunction(function=launch_visualization, args=[share]),
    ])
