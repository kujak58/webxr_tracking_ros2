import asyncio
from math import cos, isclose, pi, sin

import pytest

from webxr_tracking_ros2.events import HEAD_KEY, STATUS_EVENT, RigidPose
from webxr_tracking_ros2.message import (
    DEFAULT_POSITION,
    DISTANCE,
    DROP,
    MAX_LENGTH,
    XrMessage,
    ahead_of,
    should_move,
)
from webxr_tracking_ros2.tracking import Tracking


def yawed(angle, position=(0.5, 1.6, 2.0)):
    """A head turned left by ``angle`` around WebXR's y axis (up)."""
    return RigidPose(position, (0.0, sin(angle / 2), 0.0, cos(angle / 2)))


def test_text_is_one_trimmed_line_and_changes_count():
    message = XrMessage()
    message.set("  Torque is off.\n Call  enable_torque ")
    assert message.text == "Torque is off. Call enable_torque"
    assert message.revision == 1
    message.set("Torque is off. Call enable_torque")
    assert message.revision == 1
    message.set("x" * 500)
    assert len(message.text) == MAX_LENGTH
    message.set("")
    assert (message.text, message.revision) == ("", 3)


@pytest.mark.parametrize("angle,forward", [(0, (0, -1)), (pi / 2, (-1, 0)), (pi, (0, 1))])
def test_text_goes_ahead_of_the_head_below_eye_level(angle, forward):
    x, y, z = ahead_of(yawed(angle))
    assert isclose(x, 0.5 + DISTANCE * forward[0], abs_tol=1e-9)
    assert isclose(y, 1.6 - DROP)
    assert isclose(z, 2.0 + DISTANCE * forward[1], abs_tol=1e-9)


def test_text_ignores_pitch_and_waits_while_looking_straight_down():
    down_a_bit = RigidPose((0, 1.6, 0), (sin(-pi / 8), 0, 0, cos(-pi / 8)))
    assert all(isclose(a, b, abs_tol=1e-9) for a, b in zip(ahead_of(down_a_bit), (0, 1.6 - DROP, -DISTANCE)))
    straight_down = RigidPose((0, 1.6, 0), (sin(-pi / 4), 0, 0, cos(-pi / 4)))
    assert ahead_of(straight_down) is None
    assert ahead_of(None) == DEFAULT_POSITION


def test_text_follows_the_head_lazily():
    assert should_move(None, (0, 0, 0))
    assert not should_move((0, 0, 0), (0.2, 0, 0.2))
    assert should_move((0, 0, 0), (0.3, 0, 0.3))


def test_tracking_keeps_the_head_pose_only_while_tracked():
    tracking = Tracking(0.5, lambda *_: None, lambda *_: None)
    tracking.connect("quest")
    tracking.receive("quest", STATUS_EVENT, None, 1, 0.0, None)
    matrix = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1, 2, 3, 1]
    tracking.receive("quest", "HEAD_MOVE", HEAD_KEY, {"matrix": matrix}, 0.0, None)
    assert tracking.head.position == (1, 2, 3)
    tracking.expire(1.0)
    assert tracking.head is None


class Session:
    def __init__(self):
        self.sent = []

    @property
    def upsert(self):
        return Operation(lambda element: self.sent.append(("upsert", element)))

    @property
    def remove(self):
        return Operation(lambda key: self.sent.append(("remove", key)))


class Operation:
    def __init__(self, fn):
        self.fn = fn

    def __matmul__(self, arg):
        self.fn(arg)


def test_messages_are_shown_moved_and_removed(monkeypatch):
    from webxr_tracking_ros2 import server

    monkeypatch.setattr(server, "MESSAGE_PERIOD", 0)
    session, message = Session(), XrMessage()
    head = {"pose": yawed(0)}
    steps = iter([
        lambda: None,  # nothing to show yet
        lambda: message.set("Torque is off"),
        lambda: head.update(pose=yawed(0.1)),  # a small turn: the text stays
        lambda: head.update(pose=yawed(pi / 2)),  # a large turn: it moves
        lambda: head.update(pose=None),  # head tracking lost: it stays
        lambda: message.set("Torque is on"),
        lambda: message.set(""),
    ])

    async def run():
        task = asyncio.create_task(server.show_messages(session, message, lambda: head["pose"]))
        for step in steps:
            step()
            for _ in range(3):
                await asyncio.sleep(0)
        task.cancel()

    asyncio.run(run())
    # The elements as Vuer sends them
    ops = [(op, item._serialize() if op == "upsert" else item) for op, item in session.sent]
    texts = [item["children"][0]["children"][0] for op, item in ops if op == "upsert"]
    assert [op for op, _ in ops] == ["upsert", "upsert", "upsert", "remove"]
    assert texts == ["Torque is off", "Torque is off", "Torque is on"]
    positions = [item["position"] for op, item in ops if op == "upsert"]
    assert positions[0] == pytest.approx([0.5, 1.6 - DROP, 2.0 - DISTANCE])
    assert positions[1] == pytest.approx([0.5 - DISTANCE, 1.6 - DROP, 2.0])
    assert positions[2] == positions[1]
    assert ops[3][1] == server.MESSAGE_KEY
