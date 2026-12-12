import pytest

pytest.importorskip("vuer")

from webxr_tracking_ros2.events import RigidPose
from webxr_tracking_ros2.panel import Control, ParameterPanel, load_panel
from webxr_tracking_ros2.sim import (
    BUTTON_HOLD_SEC,
    CHOSEN_COLORS,
    PANEL_STATUS_KEY,
    PanelLayout,
    SimRobot,
    SimSettings,
    SimView,
    place,
)

HEAD = RigidPose((0.0, 1.6, 0.0), (0.0, 0.0, 0.0, 1.0))
PANEL = """
node: /ryote_teleop
controls:
  - parameter: method
    choices: [direct, vector, position, dexpilot]
  - parameter: scaling_factor
    label: scaling
    step: 0.05
    min: 0.5
    max: 2.0
hand_scale: scaling_factor
hand_anchor: {joint: middle-finger-phalanx-proximal, link: middle_proximal_link}
"""


def write(tmp_path, text):
    path = tmp_path / "panel.yaml"
    path.write_text(text)
    return path


def test_load_panel(tmp_path):
    node, controls, hand_scale, hand_anchor = load_panel(write(tmp_path, PANEL))
    assert hand_scale == "scaling_factor"
    assert hand_anchor == (11, "middle_proximal_link")
    assert node == "/ryote_teleop"
    assert controls[0] == Control("method", choices=("direct", "vector", "position", "dexpilot"))
    assert controls[1] == Control("scaling_factor", "scaling", step=0.05, minimum=0.5, maximum=2.0)


@pytest.mark.parametrize("text,message", [
    ("node: ryote_teleop\ncontrols: [{parameter: a, step: 1}]", "full node name"),
    ("node: /n\ncontrols: []", "non-empty"),
    ("node: /n\ncontrols: [{parameter: a}]", "either choices or step"),
    ("node: /n\ncontrols: [{parameter: a, choices: [x], step: 1}]", "either choices or step"),
    ("node: /n\ncontrols: [{parameter: a, choices: [x, x]}]", "distinct"),
    ("node: /n\ncontrols: [{parameter: a, step: 0}]", "step must be positive"),
    ("node: /n\ncontrols: [{parameter: a, step: 1, min: 2, max: 1}]", "below max"),
    ("node: /n\ncontrols: [{parameter: a, step: .nan}]", "must be a number"),
    ("node: /n\ncontrols: [{parameter: a, step: 1, colour: red}]", "unknown keys colour"),
    ("node: /n\ncontrols: [{parameter: a, step: 1}, {parameter: a, step: 2}]", "twice"),
    ("node: /n\ncontrols: [{parameter: a, step: 1}]\nhand_scale: 2", "hand_scale must be"),
    ("node: /n\ncontrols: [{parameter: a, step: 1}]\nhand_anchor: {joint: knuckle, link: l}",
     "not a WebXR hand joint"),
    ("node: /n\ncontrols: [{parameter: a, step: 1}]\nhand_anchor: {joint: wrist}", "needs joint and link"),
])
def test_bad_panel_files_say_what_is_wrong(tmp_path, text, message):
    with pytest.raises(ValueError, match=message):
        load_panel(write(tmp_path, text))


def test_steps_stay_inside_their_range_and_round():
    control = Control("scaling_factor", step=0.05, minimum=0.5, maximum=2.0)
    assert control.value_after(1.2, 1) == 1.25
    assert control.value_after(1.2, -1) == 1.15
    assert control.value_after(1.98, 1) == 2.0
    assert control.value_after(0.5, -1) == 0.5
    assert control.value_after(None, 1) is None  # not read yet
    assert Control("count", step=1).value_after(3, 1) == 4


def test_press_asks_only_for_a_change():
    panel = ParameterPanel("/n", [Control("method", choices=("a", "b")), Control("k", step=0.5, maximum=1.0)])
    asked = []
    panel.request = lambda name, value: asked.append((name, value))
    panel.set_values({"method": "a", "k": 1.0, "other": 3})
    assert panel.values == {"method": "a", "k": 1.0}
    panel.press(panel.controls[0], "a")
    panel.press(panel.controls[1], 1)  # already at max
    panel.press(panel.controls[0], "b")
    panel.press(panel.controls[1], -1)
    assert asked == [("method", "b"), ("k", 0.5)]


def test_layout_keeps_buttons_apart():
    panel = ParameterPanel("/n", load_panel_controls())
    layout = PanelLayout(place(HEAD, SimSettings()), panel)
    assert len(layout.buttons) == 4 + 2
    centers = [button.center for button, _, _ in layout.buttons]
    for i, a in enumerate(centers):
        for b in centers[i + 1:]:
            assert max(abs(x - y) for x, y in zip(a, b)) > 0.04
    # A pointer between two choices presses neither.
    (left, _, _), (right, _, _) = layout.buttons[:2]
    between = [(left.center[0] + right.center[0]) / 2, left.center[1], left.center[2] + 0.005]
    for button in (left, right):
        button.update([], 0.0)
        assert not button.update([between], 1.0) and not button.update([between], 2.0)


def load_panel_controls():
    return (
        Control("method", choices=("direct", "vector", "position", "dexpilot")),
        Control("scaling_factor", step=0.05, minimum=0.5, maximum=2.0),
    )


def upserted(ops):
    return {element.key: element for op, items in ops if op == "upsert" for element in items}


def test_view_presses_panel_buttons_and_shows_the_values():
    panel = ParameterPanel("/ryote_teleop", load_panel_controls())
    asked = []
    panel.request = lambda name, value: asked.append((name, value))
    view = SimView(SimRobot(panel=panel))
    view.request(True)
    first = upserted(view.step(0.0, HEAD, []))
    assert first["sim-panel-0-title"].children[0] == "method"
    assert first[PANEL_STATUS_KEY].children[0] == "Waiting for /ryote_teleop"
    assert first["sim-panel-1-value"].children[0] == "-"

    panel.set_values({"method": "direct", "scaling_factor": 1.2})
    panel.error = ""
    ops = view.step(0.1, HEAD, [])
    shown = upserted(ops)
    assert shown["sim-panel-0-0"].material["color"] == CHOSEN_COLORS[0]  # direct is chosen
    assert shown["sim-panel-1-value"].children[0] == "1.20"
    assert ("remove", [PANEL_STATUS_KEY]) in ops

    vector = next(b for b, _, action in view.layout.buttons if action == "vector")
    x, y, z = vector.center
    view.step(0.2, HEAD, [(x, y, z + 0.01)])
    view.step(0.2 + BUTTON_HOLD_SEC, HEAD, [(x, y, z + 0.01)])
    view.step(0.3 + BUTTON_HOLD_SEC, HEAD, [(x, y, z + 0.01)])  # held on: no second press
    assert asked == [("method", "vector")]
    plus = next(b for b, control, action in view.layout.buttons if action == 1)
    x, y, z = plus.center
    view.step(1.0, HEAD, [(x, y, z + 0.2)])
    view.step(1.1, HEAD, [(x, y, z + 0.01)])
    view.step(1.1 + BUTTON_HOLD_SEC, HEAD, [(x, y, z + 0.01)])
    assert asked[-1] == ("scaling_factor", 1.25)


def test_hand_scale_is_read_and_falls_back_to_one():
    panel = ParameterPanel("/n", [Control("method", choices=("a",))], hand_scale="scaling_factor")
    assert panel.names == ["method", "scaling_factor"]
    assert panel.scale == 1.0
    panel.set_values({"scaling_factor": 1.25})
    assert panel.scale == 1.25
    panel.set_values({"scaling_factor": 0.0})
    assert panel.scale == 1.0
