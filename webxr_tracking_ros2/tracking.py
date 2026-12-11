"""Single-client tracking state. All calls are made on the Vuer event loop."""

from collections.abc import Mapping

from .events import (
    CONTROLLERS_KEY, HANDS_KEY, HEAD_KEY, SIDES, STATUS_EVENT,
    controller_joy, hand_gestures, hand_poses, matrix_pose,
)

# Keep the bits in sync with tracking_status.js.
STATUS_STREAMS = (
    ("head/pose",),
    ("left/hand_joints", "left/hand_gestures"),
    ("right/hand_joints", "right/hand_gestures"),
    ("left/controller_pose", "left/joy"),
    ("right/controller_pose", "right/joy"),
)
MASKS = {stream: 1 << bit for bit, group in enumerate(STATUS_STREAMS) for stream in group}
INDEX_TIP = 9  # WebXR hand joint: index-finger-tip
VALIDITY = {
    "head/pose": "head/tracking_valid",
    **{f"{side}/{data}": f"{side}/{status}" for side in SIDES for data, status in (
        ("hand_joints", "hand_valid"), ("controller_pose", "controller_valid"),
        ("joy", "joy_valid"), ("hand_gestures", "hand_gestures_valid"),
    )},
}


class Tracking:
    def __init__(self, timeout, publish_data, publish_status, *, sample_interval=0.0):
        self.timeout = timeout
        self.sample_timeout = max(timeout, 2 * sample_interval)
        self.publish_data = publish_data
        self.publish_status = publish_status
        self.client = None
        self.status_time = None
        self.mask = 0
        self.last_sample = {}
        self.validity = {}
        self._head = None
        self._pointers = {}
        self._update_validity()

    @property
    def head(self):
        """The latest head pose in WebXR coordinates, None while not tracked."""
        return self._head if "head/pose" in self.last_sample else None

    @property
    def pointers(self):
        """Where the user can touch things: index fingertips and controllers (WebXR)."""
        return [p for stream, p in self._pointers.items() if stream in self.last_sample]

    def connect(self, client):
        if self.client is not None:
            return False
        self.client = client
        self._update_validity()
        return True

    def disconnect(self, client):
        if client != self.client:
            return
        self.client = None
        self.status_time = None
        self.mask = 0
        self.last_sample.clear()
        self._pointers.clear()
        self._update_validity()

    def _update_validity(self):
        status = {flag: stream in self.last_sample for stream, flag in VALIDITY.items()}
        for side in SIDES:
            status[f"{side}/tracking_valid"] = (
                status[f"{side}/hand_valid"] or status[f"{side}/controller_valid"]
            )
        status["connected"] = self.client is not None
        for topic, value in status.items():
            if self.validity.get(topic) != value:
                self.publish_status(topic, value)
        self.validity = status

    def _set_mask(self, mask):
        self.mask = mask
        for stream in tuple(self.last_sample):
            if not (mask & MASKS[stream]):
                self.last_sample.pop(stream)

    def expire(self, now):
        if self.status_time is not None and now - self.status_time >= self.timeout:
            self.status_time = None
            self._set_mask(0)
        for stream, received in tuple(self.last_sample.items()):
            if now - received >= self.sample_timeout:
                self.last_sample.pop(stream)
        self._update_validity()

    def _sample(self, stream, sample, received, stamp):
        if sample is None or not (self.mask & MASKS[stream]):
            self.last_sample.pop(stream, None)
            return
        self.publish_data(stream, sample, stamp)
        self.last_sample[stream] = received

    def receive(self, client, event, key, value, received, stamp):
        if client != self.client or client is None:
            return
        self.expire(received)
        if event == STATUS_EVENT:
            mask = value if type(value) is int and 0 <= value < 32 else 0
            self.status_time = received
            self._set_mask(mask)
        elif (event, key) == ("HEAD_MOVE", HEAD_KEY):
            frame = value if isinstance(value, Mapping) else {}
            self._head = matrix_pose(frame.get("matrix"))
            self._sample("head/pose", self._head, received, stamp)
        elif (event, key) in (("HAND_MOVE", HANDS_KEY), ("CONTROLLER_MOVE", CONTROLLERS_KEY)):
            frame = value if isinstance(value, Mapping) else {}
            hand = event == "HAND_MOVE"
            for side in SIDES:
                if hand:
                    pose_topic, input_topic = f"{side}/hand_joints", f"{side}/hand_gestures"
                    decode_pose, decode_input = hand_poses, hand_gestures
                else:
                    pose_topic, input_topic = f"{side}/controller_pose", f"{side}/joy"
                    decode_pose, decode_input = matrix_pose, controller_joy
                pose = decode_pose(frame.get(side)) if self.mask & MASKS[pose_topic] else None
                state = decode_input(frame.get(f"{side}State")) if pose is not None else None
                self._sample(pose_topic, pose, received, stamp)
                self._sample(input_topic, state, received, stamp)
                if pose is not None:
                    self._pointers[pose_topic] = (pose[INDEX_TIP] if hand else pose).position
        self._update_validity()
