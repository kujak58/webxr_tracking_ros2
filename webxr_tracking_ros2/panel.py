"""Sim's panel: buttons in XR that set another node's parameters.

A YAML file names the node and its controls::

    node: /ryote_teleop
    controls:
      - parameter: method
        choices: [direct, vector, position, dexpilot]
      - parameter: scaling_factor
        step: 0.05
        min: 0.5
        max: 2.0
    hand_scale: scaling_factor
    hand_anchor:
      joint: middle-finger-phalanx-proximal
      link: middle_proximal_link

A control with ``choices`` shows one button per choice; one with ``step``
shows - and + buttons around its value. The ROS side (node.py) fills in the
values and sends the requests; everything here runs on the Vuer event loop.

``hand_scale`` (optional) names a number parameter of the node: robot size /
human size, for Sim's overlay of the user's hand and the robot.

``hand_anchor`` (optional) puts a WebXR hand joint of the overlay on a URDF
link's origin (taken with every joint at 0), instead of the wrist on the root
link: use the point the node aligns the hand on.
"""

from dataclasses import dataclass
from math import isfinite
from pathlib import Path

import yaml

KEYS = {"parameter", "label", "choices", "step", "min", "max"}
PANEL_KEYS = {"node", "controls", "hand_scale", "hand_anchor"}
# The WebXR hand joints, in the order of a hand's 25 points
HAND_JOINTS = (
    "wrist",
    "thumb-metacarpal",
    "thumb-phalanx-proximal",
    "thumb-phalanx-distal",
    "thumb-tip",
    *(
        f"{finger}-{part}"
        for finger in ("index-finger", "middle-finger", "ring-finger", "pinky-finger")
        for part in ("metacarpal", "phalanx-proximal", "phalanx-intermediate", "phalanx-distal", "tip")
    ),
)


@dataclass(frozen=True)
class Control:
    parameter: str
    label: str = ""
    choices: tuple = ()
    step: float | None = None
    minimum: float | None = None
    maximum: float | None = None

    @property
    def title(self) -> str:
        return self.label or self.parameter

    def value_after(self, current, action):
        """The value a press of the button for ``action`` asks for, or None."""
        if self.choices:
            return action
        if not isinstance(current, (int, float)) or isinstance(current, bool):
            return None
        value = current + action * self.step
        if self.minimum is not None:
            value = max(value, self.minimum)
        if self.maximum is not None:
            value = min(value, self.maximum)
        value = round(value, 9)  # 1.2 + 0.05 is 1.25, not 1.2500000000000002
        return float(value) if isinstance(current, float) else value


def control_from(item, where: str) -> Control:
    if not isinstance(item, dict):
        raise ValueError(f"{where}: expected a mapping with parameter and choices or step")  # noqa: TRY004
    unknown = sorted(set(item) - KEYS)
    if unknown:
        raise ValueError(f"{where}: unknown keys {', '.join(unknown)}")
    parameter = item.get("parameter")
    if not isinstance(parameter, str) or not parameter:
        raise ValueError(f"{where}: parameter must be a parameter name")
    choices, step = item.get("choices"), item.get("step")
    if (choices is None) == (step is None):
        raise ValueError(f"{where} ({parameter}): give either choices or step")
    if choices is not None:
        if not isinstance(choices, list) or not choices or len(set(map(repr, choices))) != len(choices):
            raise ValueError(f"{where} ({parameter}): choices must be a list of distinct values")
        return Control(parameter, str(item.get("label", "")), tuple(choices))
    bounds = [item.get("min"), item.get("max")]
    for name, value in (("step", step), ("min", bounds[0]), ("max", bounds[1])):
        if value is not None and (
            not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value)
        ):
            raise ValueError(f"{where} ({parameter}): {name} must be a number, got {value!r}")
    if step <= 0:
        raise ValueError(f"{where} ({parameter}): step must be positive, got {step!r}")
    if None not in bounds and bounds[0] >= bounds[1]:
        raise ValueError(f"{where} ({parameter}): min {bounds[0]} must be below max {bounds[1]}")
    return Control(parameter, str(item.get("label", "")), step=step, minimum=bounds[0], maximum=bounds[1])


def load_panel(path) -> tuple[str, tuple[Control, ...], str | None, tuple[int, str] | None]:
    """The node, controls, hand_scale and hand_anchor (joint index, link) of a panel
    file; ValueError names what is wrong."""
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ValueError(f"sim.panel_file {path}: {error}") from error
    if not isinstance(data, dict) or set(data) - PANEL_KEYS:
        raise ValueError(
            f"sim.panel_file {path}: expected only node, controls, hand_scale and hand_anchor"
        )
    node = data.get("node")
    if not isinstance(node, str) or not node.startswith("/"):
        raise ValueError(f"sim.panel_file {path}: node must be a full node name like /ryote_teleop")
    items = data.get("controls")
    if not isinstance(items, list) or not items:
        raise ValueError(f"sim.panel_file {path}: controls must be a non-empty list")
    controls = tuple(control_from(item, f"{path} controls[{i}]") for i, item in enumerate(items))
    names = [control.parameter for control in controls]
    if len(set(names)) != len(names):
        raise ValueError(f"sim.panel_file {path}: a parameter appears twice")
    hand_scale = data.get("hand_scale")
    if hand_scale is not None and (not isinstance(hand_scale, str) or not hand_scale):
        raise ValueError(f"sim.panel_file {path}: hand_scale must be a parameter name")
    return node, controls, hand_scale, anchor_from(data.get("hand_anchor"), path)


def anchor_from(item, path) -> tuple[int, str] | None:
    """hand_anchor {joint, link} -> (WebXR joint index, link name)."""
    if item is None:
        return None
    if not isinstance(item, dict) or set(item) != {"joint", "link"}:
        raise ValueError(f"sim.panel_file {path}: hand_anchor needs joint and link")
    joint, link = item["joint"], item["link"]
    if joint not in HAND_JOINTS:
        raise ValueError(
            f"sim.panel_file {path}: hand_anchor joint {joint!r} is not a WebXR hand joint "
            f"(e.g. wrist, middle-finger-phalanx-proximal)"
        )
    if not isinstance(link, str) or not link:
        raise ValueError(f"sim.panel_file {path}: hand_anchor link must be a URDF link name")
    return HAND_JOINTS.index(joint), link


class ParameterPanel:
    """The remote node's values as last read, and a way to ask for new ones."""

    def __init__(self, node: str, controls, hand_scale: str | None = None, hand_anchor=None):
        self.node = node
        self.controls = tuple(controls)
        self.hand_scale = hand_scale
        self.hand_anchor = hand_anchor  # (WebXR joint index, URDF link), or None: the wrist
        self.values = {}
        self.error = f"Waiting for {node}"
        self.request = None  # set by the ROS side: (parameter, value) -> None

    @property
    def names(self) -> list[str]:
        """The parameters to read: the controls', then hand_scale's."""
        names = [control.parameter for control in self.controls]
        if self.hand_scale and self.hand_scale not in names:
            names.append(self.hand_scale)
        return names

    @property
    def scale(self) -> float:
        """hand_scale's value, or 1 while unknown or not a positive number."""
        value = self.values.get(self.hand_scale)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and value > 0:
            return float(value)
        return 1.0

    def set_values(self, values: dict) -> None:
        names = set(self.names)
        self.values.update({k: v for k, v in values.items() if k in names})

    def press(self, control: Control, action) -> None:
        value = control.value_after(self.values.get(control.parameter), action)
        if value is not None and value != self.values.get(control.parameter) and self.request:
            self.request(control.parameter, value)
