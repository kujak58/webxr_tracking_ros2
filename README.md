# webxr_tracking_ros2

Lightweight WebXR tracking for ROS 2, powered by [Vuer](https://github.com/vuer-ai/vuer).

[日本語](README.ja.md)

Open a URL in the Meta Quest 3 browser and the headset, both hands (25 joints each) and the
controllers appear in ROS 2 as standard messages. Nothing is installed on the Quest: the
bridge serves the WebXR page over HTTPS and receives the tracking over a WebSocket (WSS).

- One `ament_python` package; messages from `geometry_msgs`, `sensor_msgs` and `std_msgs` only.
- Poses in ROS axes (REP-103, `xr_origin` frame), or the original WebXR axes with `raw:=true`.
- Validity flags per input, so a subscriber knows when a hand leaves the view or tracking stops.
- Hand gestures (pinch, squeeze) and controller buttons and axes as `sensor_msgs/Joy`.
- A short text from ROS (`/xr/message`) shown in front of the user inside XR.
- On a LAN with your own certificate, or across networks with Tailscale's HTTPS certificates.
- An RViz example that draws the head, hands and controllers.

## Requirements

- Meta Quest 3 with Quest Browser (hand tracking on, to use the hands).
- Ubuntu 24.04 with [ROS 2 Jazzy](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html)
  (`ros-jazzy-ros-base`; `ros-jazzy-rviz2` for the RViz example), and the system Python 3.12.
  amd64 and arm64 both work.
- A TLS certificate the Quest trusts: WebXR needs HTTPS. See [Certificates](#certificates).
- Internet access on the Quest: the page loads its fonts and controller models from jsDelivr.

## Install

```bash
sudo apt install python3-venv python3-colcon-common-extensions python3-rosdep openssl
source /opt/ros/jazzy/setup.bash
mkdir -p ~/xr_ws/src && cd ~/xr_ws
git clone https://github.com/Partmaton/webxr_tracking_ros2.git src/webxr_tracking_ros2
rosdep update   # run `sudo rosdep init` once before, if you have never used rosdep
rosdep install --from-paths src --ignore-src -r -y --rosdistro jazzy
/usr/bin/python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -r src/webxr_tracking_ros2/requirements.txt
colcon build --packages-select webxr_tracking_ros2
source install/setup.bash
```

With [uv](https://docs.astral.sh/uv/), replace the `venv` and `pip` lines (this also works
when the system Python has no `ensurepip`):

```bash
uv venv --allow-existing --system-site-packages --seed --python /usr/bin/python3 .venv
source .venv/bin/activate
uv pip install -r src/webxr_tracking_ros2/requirements.txt
```

In every new terminal, source `/opt/ros/jazzy/setup.bash`, `~/xr_ws/.venv/bin/activate` and
`~/xr_ws/install/setup.bash`, in this order.

## Quick start

1. Make a certificate (below), then start the bridge:

   ```bash
   ros2 launch webxr_tracking_ros2 tracking.launch.py                      # LAN
   ros2 launch webxr_tracking_ros2 tracking.launch.py network:=tailscale   # Tailscale
   ```

   The terminal shows the **Quest WebXR URL** and the same URL as a QR code (also over SSH).

2. Open the URL in Quest Browser and press **Start**. The passthrough (`immersive-ar`)
   session begins and the hands and controllers are published.
3. To end, leave the WebXR session with the Quest's system controls. Back on the page,
   **Start** begins a new session.

Check that data arrives:

```bash
ros2 topic echo /xr/connected --qos-durability transient_local
ros2 topic echo /xr/left/hand_valid --qos-durability transient_local
ros2 topic hz /xr/left/hand_joints
```

The bridge accepts one browser at a time; close the page in another tab first. If the
bridge restarts, the page reloads itself once the bridge answers again (press **Start**
again).

## Certificates

The bridge serves HTTPS and WSS on one port (default `8012`) and terminates TLS itself.
Keep the private key readable only by the user that runs the bridge, and restart the bridge
after renewing a certificate. Default files are looked up in `~/.config/webxr_tracking_ros2/`.

### LAN (`network:=local`, default)

Put the Quest and the computer on the same LAN. The bridge listens on `0.0.0.0` and shows
the LAN IP it finds (the default route's source when there are several). Set `host:=` to the
IP the Quest can reach, and `listen_host:=` to bind one interface only. Use a trusted LAN.

A self-signed certificate for the IP `192.168.1.50`:

```bash
LAN_IP=192.168.1.50
CERT_DIR="$HOME/.config/webxr_tracking_ros2"
umask 077 && mkdir -p "$CERT_DIR"
openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 365 \
  -keyout "$CERT_DIR/server.key" -out "$CERT_DIR/server.crt" \
  -subj "/CN=${LAN_IP}" \
  -addext "subjectAltName=IP:${LAN_IP},IP:127.0.0.1,DNS:localhost"
ros2 launch webxr_tracking_ros2 tracking.launch.py host:="$LAN_IP"
```

Accept the certificate warning in Quest Browser if it allows it. Where the WebSocket still
fails, use a certificate from a CA the Quest trusts, for example a public certificate for a
DNS name you control, resolved inside the LAN and issued with the ACME
[DNS-01 challenge](https://letsencrypt.org/docs/challenge-types/#dns-01-challenge):

```bash
ros2 launch webxr_tracking_ros2 tracking.launch.py \
  host:=xr.example.com cert_file:=/path/to/fullchain.pem key_file:=/path/to/privkey.pem
```

### Tailscale (`network:=tailscale`)

Join the computer and the Quest to one tailnet with
[MagicDNS and HTTPS certificates](https://tailscale.com/docs/how-to/set-up-https-certificates)
enabled, and allow `8012/tcp` in the access policy. The bridge reads `tailscale status --json`
and `tailscale ip -4`, listens on the tailnet IPv4 and advertises the MagicDNS name.

```bash
CERT_DIR="$HOME/.config/webxr_tracking_ros2"
mkdir -p "$CERT_DIR"
TAILNET_NAME=$(tailscale status --json | python3 -c \
  'import json, sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
# Add sudo if your Tailscale setup requires it
tailscale cert --cert-file="$CERT_DIR/tailscale.crt" \
  --key-file="$CERT_DIR/tailscale.key" "$TAILNET_NAME"
ros2 launch webxr_tracking_ros2 tracking.launch.py network:=tailscale
```

Issuing the certificate records the name in public Certificate Transparency logs. The bridge
does not configure Tailscale Serve or Funnel.

## Topics

The prefix is `/xr` (`topic_namespace`); `{side}` is `left` or `right`.

| Topic | Type | Content |
| --- | --- | --- |
| `/xr/head/pose` | `geometry_msgs/PoseStamped` | Headset pose |
| `/xr/{side}/hand_joints` | `geometry_msgs/PoseArray` | 25 hand joints, [WebXR order](#hand-joint-order) |
| `/xr/{side}/hand_gestures` | `sensor_msgs/Joy` | Pinch and squeeze |
| `/xr/{side}/controller_pose` | `geometry_msgs/PoseStamped` | Controller pose (`targetRaySpace`) |
| `/xr/{side}/joy` | `sensor_msgs/Joy` | Controller buttons and axes |
| `/xr/head/tracking_valid` | `std_msgs/Bool` | The headset pose is valid |
| `/xr/{side}/hand_valid` | `std_msgs/Bool` | All 25 joints of the hand are valid |
| `/xr/{side}/hand_gestures_valid` | `std_msgs/Bool` | The hand's gestures are valid |
| `/xr/{side}/controller_valid` | `std_msgs/Bool` | The controller pose is valid |
| `/xr/{side}/joy_valid` | `std_msgs/Bool` | The controller input is valid |
| `/xr/{side}/tracking_valid` | `std_msgs/Bool` | The hand or the controller pose is valid |
| `/xr/connected` | `std_msgs/Bool` | A browser is connected |

Data topics are Best Effort (`qos_reliability`), Volatile, Keep Last 5 (`qos_depth`). The
`*_valid` flags and `connected` are Reliable, Transient Local, Keep Last 1: they start
`false` and are published on every change. When an input is lost, its flag drops and its data
stops. A hand that Quest Browser reports with every joint at one point (it does so while
the hand is out of view) counts as lost. Topics arrive independently: check the flag and the
time stamp together.

`Joy` layouts:

| Topic | `axes` | `buttons` |
| --- | --- | --- |
| `joy` | trigger, squeeze, touchpad X, Y, thumbstick X, Y | trigger, squeeze, touchpad press, thumbstick press, A/X, B/Y, touchpad touch |
| `hand_gestures` | pinch distance (m), squeeze distance (m) | pinch, squeeze |

Pinch is measured between the thumb tip and the index tip, squeeze between the middle tip
and its proximal phalanx (a fist). The buttons use Vuer's thresholds.

### Message in XR

| Topic | Type | Content |
| --- | --- | --- |
| `/xr/message` | `std_msgs/String` | A short text (up to 200 characters) shown 1 m in front of the user; an empty string clears it |

The subscription is Reliable and Transient Local, so a text sent before the bridge started
still shows. The text follows the head when it turns far away.

```bash
ros2 topic pub --once --qos-durability transient_local /xr/message std_msgs/msg/String "{data: 'Torque is off'}"
ros2 topic pub --once --qos-durability transient_local /xr/message std_msgs/msg/String "{data: ''}"
```

## Frames and time

Poses come from the WebXR `local-floor` reference space: the runtime chooses the origin
and heading, and a recenter or a new session may move them. Positions are in meters.

| Mode | Default `frame_id` | Axes |
| --- | --- | --- |
| Default | `xr_origin` | +X forward, +Y left, +Z up (REP-103) |
| `raw:=true` | `webxr` | +X right, +Y up, −Z forward (WebXR) |

The conversion turns both the reference axes and each device's and joint's local axes:
position `(x, y, z)` becomes `(-z, -x, y)` and the quaternion `(qx, qy, qz, qw)` becomes
`(-qz, -qx, qy, qw)`. To relate `xr_origin` to a robot, publish a TF between them.

`header.stamp` is the ROS time at which the bridge handled the Vuer event; all poses and
buttons from one event share it. Browser time stamps are not used (no clock sync).

### Hand joint order

Both hands keep the order of WebXR's
[XRHandJoint](https://immersive-web.github.io/webxr-hand-input/#enumdef-xrhandjoint):
0 wrist; 1–4 thumb metacarpal, proximal, distal, tip; then for the index (5–9), middle
(10–14), ring (15–19) and pinky (20–24): metacarpal, proximal, intermediate, distal, tip.

## Parameters

Copy [config/bridge.yaml](config/bridge.yaml), edit it and pass `config_file:=/path/to/bridge.yaml`.
The launch arguments in the last column override the file.

| Parameter | Default | Meaning | Launch argument |
| --- | --- | --- | --- |
| `network.mode` | `local` | `local` or `tailscale` | `network` |
| `network.host` | empty | Host in the URL. Empty: the LAN IP, or the MagicDNS name | `host` |
| `network.listen_host` | empty | Bind address. Empty: `0.0.0.0` (local), the tailnet IPv4 (tailscale) | `listen_host` |
| `network.port` | `8012` | HTTPS and WSS port | `port` |
| `cert_file` / `key_file` | empty | PEM certificate (full chain) and key. Empty: `server.*` (local) or `tailscale.*` in `~/.config/webxr_tracking_ros2/` | `cert_file` / `key_file` |
| `qr_code` | `true` | Print the URL as a QR code | |
| `topic_namespace` | `/xr` | Topic prefix | |
| `raw` | `false` | Publish in WebXR axes | `raw` |
| `frame_id` | empty | Empty: `xr_origin`, or `webxr` when raw | |
| `qos_reliability` | `best_effort` | Data topics: `best_effort` or `reliable` | |
| `qos_depth` | `5` | Data topics' Keep Last depth | |
| `stream_fps` | `90` | Target rate of each stream, 1–120 Hz | `stream_fps` |
| `tracking_timeout_sec` | `0.5` | An input without updates for this long is invalid (at least two stream periods) | |
| `input_mode` | `both` | `both`, `hands` or `controllers` | |

Quest 3 delivers hands at 90 Hz; a higher `stream_fps` only repeats the same samples. On a
small computer that falls behind (load, memory), a lower rate such as 60 Hz keeps the latency
down.

## RViz example

```bash
ros2 launch webxr_tracking_ros2 visualize.launch.py
```

Draws the headset as a box, the hands as palm, joints and bones, and the controllers as axes
(`visualization_msgs/MarkerArray` on `/xr/markers`); markers disappear when tracking is lost.
Pass `raw:=true`, `frame_id:=` or `topic_namespace:=` to match the bridge, and `rviz:=false` to
run only the marker node.

## Tests

```bash
cd ~/xr_ws
python "$(command -v colcon)" test --packages-select webxr_tracking_ros2 --python-testing pytest
colcon test-result --verbose

# Without ROS 2: decoders, validity, TLS and WSS against a real Vuer server
cd ~/xr_ws/src/webxr_tracking_ros2
python -m pip install pytest
python -m pytest -q
```

`colcon` from apt runs with the system Python; calling it through the venv's `python` lets the
tests import Vuer. The Tailscale CLI is mocked. With Node.js, the browser script's frames
are tested too.

## Notes

- Tested with Quest 3 hand tracking over Tailscale, on Ubuntu 24.04 amd64 with ROS 2 Jazzy
  and in a ROS 2 Jazzy container on a Jetson (arm64). The controllers, gestures, reconnection
  and the LAN mode were tested in Chromium with the IWER WebXR emulator.
- The bridge is built on Vuer 0.2.0 (pinned in `requirements.txt`). Its event formats were
  checked against that release; check them again before updating Vuer.
- When the Quest hangs from the neck or sits anywhere but the face, `/xr/head/pose` is the
  headset's pose, and the hands must still be in its cameras' view.

## License

[MIT](LICENSE). Third-party notices (Vuer, qrcode, aiohttp) are in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
