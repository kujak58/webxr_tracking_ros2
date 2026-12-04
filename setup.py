from setuptools import setup

PACKAGE = "webxr_tracking_ros2"

setup(
    name=PACKAGE,
    version="0.1.0",
    packages=[PACKAGE],
    package_data={PACKAGE: ["tracking_status.js", "tracking_display.css"]},
    data_files=[
        ("share/ament_index/resource_index/packages", [f"resource/{PACKAGE}"]),
        (f"share/{PACKAGE}", [
            "package.xml", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.md", "requirements.txt",
        ]),
        (f"share/{PACKAGE}/licenses", ["licenses/vuer-MIT.txt", "licenses/qrcode-BSD-3-Clause.txt"]),
        (f"share/{PACKAGE}/launch", [
            "launch/tracking.launch.py", "launch/bridge.launch.py", "launch/visualize.launch.py",
        ]),
        (f"share/{PACKAGE}/config", ["config/bridge.yaml"]),
        (f"share/{PACKAGE}/rviz", ["rviz/tracking.rviz"]),
        (f"lib/{PACKAGE}", ["scripts/bridge", "scripts/rviz_markers"]),
    ],
    install_requires=["setuptools", "vuer==0.2.0", "qrcode==8.2", "aiohttp>=3.10.5,<4"],
    extras_require={"test": ["pytest"]},
    python_requires=">=3.10",
    zip_safe=False,
    maintainer="Hideki Shimobayashi",
    maintainer_email="37392625+kujak58@users.noreply.github.com",
    description="Lightweight WebXR tracking for ROS 2, powered by Vuer.",
    url="https://github.com/Partmaton/webxr_tracking_ros2",
    license="MIT",
)
