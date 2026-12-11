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

A control with ``choices`` shows one button per choice; one with ``step``
shows - and + buttons around its value. The ROS side (node.py) fills in the
values and sends the requests; everything here runs on the Vuer event loop.
"""

from dataclasses import dataclass
from math import isfinite
from pathlib import Path

import yaml

KEYS = {"parameter", "label", "choices", "step", "min", "max"}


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


def load_panel(path) -> tuple[str, tuple[Control, ...]]:
    """The node and controls of a panel file; ValueError names what is wrong."""
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ValueError(f"sim.panel_file {path}: {error}") from error
    if not isinstance(data, dict) or set(data) - {"node", "controls"}:
        raise ValueError(f"sim.panel_file {path}: expected only node and controls")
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
    return node, controls


class ParameterPanel:
    """The remote node's values as last read, and a way to ask for new ones."""

    def __init__(self, node: str, controls):
        self.node = node
        self.controls = tuple(controls)
        self.values = {}
        self.error = f"Waiting for {node}"
        self.request = None  # set by the ROS side: (parameter, value) -> None

    def set_values(self, values: dict) -> None:
        names = {control.parameter for control in self.controls}
        self.values.update({k: v for k, v in values.items() if k in names})

    def press(self, control: Control, action) -> None:
        value = control.value_after(self.values.get(control.parameter), action)
        if value is not None and value != self.values.get(control.parameter) and self.request:
            self.request(control.parameter, value)
