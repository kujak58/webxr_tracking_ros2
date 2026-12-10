# webxr_tracking_ros2

[Vuer](https://github.com/vuer-ai/vuer) を使った、ROS 2 向けの軽量な WebXR トラッキングです。

[English](README.md)（英語版を正とします）

Meta Quest 3 のブラウザで URL を開くと、ヘッドセット、両手（各 25 関節）、コントローラが標準の
ROS 2 メッセージとして届きます。Quest には何もインストールしません。ブリッジが WebXR のページを
HTTPS で配り、トラッキングを WebSocket（WSS）で受け取ります。

- `ament_python` のパッケージ 1 つです。メッセージは `geometry_msgs`、`sensor_msgs`、`std_msgs` だけを使います。
- 姿勢は ROS の軸（REP-103、`xr_origin` フレーム）です。`raw:=true` で WebXR の元の軸になります。
- 入力ごとの有効フラグがあるので、手が視界から外れたことやトラッキングが止まったことがわかります。
- 手のジェスチャー（ピンチ、握り）とコントローラのボタン・軸を `sensor_msgs/Joy` で出します。
- ROS から送った短い文（`/xr/message`）を、XR の中で利用者の正面に表示します。
- 自分の証明書で LAN 内、または Tailscale の HTTPS 証明書でネットワークをまたいで使えます。
- 頭・手・コントローラを描く RViz の例があります。

## 必要なもの

- Meta Quest 3 と Quest Browser（手を使うときはハンドトラッキングを有効に）。
- Ubuntu 24.04 と [ROS 2 Jazzy](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html)
  （`ros-jazzy-ros-base`。RViz の例には `ros-jazzy-rviz2`）、システムの Python 3.12。amd64 と arm64 のどちらでも動きます。
- Quest が信頼する TLS 証明書（WebXR には HTTPS が必要です）。[証明書](#証明書) を参照してください。
- Quest のインターネット接続（ページがフォントとコントローラのモデルを jsDelivr から読み込みます）。

## インストール

```bash
sudo apt install python3-venv python3-colcon-common-extensions python3-rosdep openssl
source /opt/ros/jazzy/setup.bash
mkdir -p ~/xr_ws/src && cd ~/xr_ws
git clone https://github.com/Partmaton/webxr_tracking_ros2.git src/webxr_tracking_ros2
rosdep update   # rosdep を初めて使うときは、先に sudo rosdep init を 1 回
rosdep install --from-paths src --ignore-src -r -y --rosdistro jazzy
/usr/bin/python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -r src/webxr_tracking_ros2/requirements.txt
colcon build --packages-select webxr_tracking_ros2
source install/setup.bash
```

[uv](https://docs.astral.sh/uv/) を使う場合は、`venv` と `pip` の行を次に置き換えます（システムの Python に `ensurepip` がない場合もこれで動きます）。

```bash
uv venv --allow-existing --system-site-packages --seed --python /usr/bin/python3 .venv
source .venv/bin/activate
uv pip install -r src/webxr_tracking_ros2/requirements.txt
```

新しい端末では、`/opt/ros/jazzy/setup.bash`、`~/xr_ws/.venv/bin/activate`、`~/xr_ws/install/setup.bash` をこの順に読み込みます。

## 使い方

1. 証明書を作ってから（下記）、ブリッジを起動します。

   ```bash
   ros2 launch webxr_tracking_ros2 tracking.launch.py                      # LAN
   ros2 launch webxr_tracking_ros2 tracking.launch.py network:=tailscale   # Tailscale
   ```

   端末に **Quest WebXR URL** と、同じ URL の QR コードが出ます（SSH 越しでも出ます）。

2. Quest Browser で URL を開き、**Start** を押します。パススルー（`immersive-ar`）が始まり、手とコントローラが配信されます。
3. 終えるときは、Quest のシステム操作で WebXR セッションを終了します。ページに戻ると、**Start** でもう一度始められます。

データが届いているかの確認:

```bash
ros2 topic echo /xr/connected --qos-durability transient_local
ros2 topic echo /xr/left/hand_valid --qos-durability transient_local
ros2 topic hz /xr/left/hand_joints
```

ブリッジが受け付けるブラウザは同時に 1 つです。別のタブで開いていたら先に閉じます。ブリッジを再起動すると、ページはブリッジが応答するようになった時点で自動的に再読み込みします（もう一度 **Start** を押します）。

## 証明書

ブリッジは HTTPS と WSS を 1 つのポート（既定 `8012`）で受け、TLS も自分で終端します。秘密鍵はブリッジを動かすユーザーだけが読めるようにし、証明書を更新したらブリッジを再起動します。既定のファイルは `~/.config/webxr_tracking_ros2/` から探します。

### LAN（`network:=local`、既定）

Quest と PC を同じ LAN につなぎます。ブリッジは `0.0.0.0` で待ち受け、見つけた LAN の IP を表示します（複数あれば既定ルートの送信元）。Quest から届く IP は `host:=`、待ち受けを 1 つのインターフェースに限るときは `listen_host:=` で指定します。信頼できる LAN で使ってください。

IP `192.168.1.50` 用の自己署名証明書:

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

Quest Browser が許せば、証明書の警告から先に進みます。それでも WebSocket がつながらないときは、Quest が信頼する CA の証明書を使います。たとえば、自分の管理する DNS 名を LAN 内で解決させ、ACME の [DNS-01 チャレンジ](https://letsencrypt.org/docs/challenge-types/#dns-01-challenge) で公開証明書を発行します。

```bash
ros2 launch webxr_tracking_ros2 tracking.launch.py \
  host:=xr.example.com cert_file:=/path/to/fullchain.pem key_file:=/path/to/privkey.pem
```

### Tailscale（`network:=tailscale`）

PC と Quest を同じ tailnet に入れ、[MagicDNS と HTTPS 証明書](https://tailscale.com/docs/how-to/set-up-https-certificates) を有効にし、アクセスポリシーで `8012/tcp` を許可します。ブリッジは `tailscale status --json` と `tailscale ip -4` を読み、tailnet の IPv4 で待ち受けて、MagicDNS 名を URL に使います。

```bash
CERT_DIR="$HOME/.config/webxr_tracking_ros2"
mkdir -p "$CERT_DIR"
TAILNET_NAME=$(tailscale status --json | python3 -c \
  'import json, sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
# Tailscale の設定によっては sudo を付けます
tailscale cert --cert-file="$CERT_DIR/tailscale.crt" \
  --key-file="$CERT_DIR/tailscale.key" "$TAILNET_NAME"
ros2 launch webxr_tracking_ros2 tracking.launch.py network:=tailscale
```

証明書を発行すると、その名前は公開の Certificate Transparency ログに載ります。Tailscale の Serve や Funnel は設定しません。

## Topic

接頭辞は `/xr`（`topic_namespace`）、`{side}` は `left` か `right` です。

| Topic | 型 | 内容 |
| --- | --- | --- |
| `/xr/head/pose` | `geometry_msgs/PoseStamped` | ヘッドセットの姿勢 |
| `/xr/{side}/hand_joints` | `geometry_msgs/PoseArray` | 手の 25 関節（[WebXR の順](#手の関節の順序)） |
| `/xr/{side}/hand_gestures` | `sensor_msgs/Joy` | ピンチと握り |
| `/xr/{side}/controller_pose` | `geometry_msgs/PoseStamped` | コントローラの姿勢（`targetRaySpace`） |
| `/xr/{side}/joy` | `sensor_msgs/Joy` | コントローラのボタンと軸 |
| `/xr/head/tracking_valid` | `std_msgs/Bool` | ヘッドセットの姿勢が有効 |
| `/xr/{side}/hand_valid` | `std_msgs/Bool` | その手の 25 関節がすべて有効 |
| `/xr/{side}/hand_gestures_valid` | `std_msgs/Bool` | その手のジェスチャーが有効 |
| `/xr/{side}/controller_valid` | `std_msgs/Bool` | コントローラの姿勢が有効 |
| `/xr/{side}/joy_valid` | `std_msgs/Bool` | コントローラの入力が有効 |
| `/xr/{side}/tracking_valid` | `std_msgs/Bool` | 手かコントローラの姿勢が有効 |
| `/xr/connected` | `std_msgs/Bool` | ブラウザが接続中 |

データの Topic は Best Effort（`qos_reliability`）、Volatile、Keep Last 5（`qos_depth`）です。`*_valid` と `connected` は Reliable、Transient Local、Keep Last 1 で、起動時の `false` と、変化のたびに配信します。入力が失われると、その有効フラグが下がり、データの配信が止まります。Quest Browser は視界から外れた手を全関節が 1 点に重なった形で送ってくるので、それも失われたものとして扱います。Topic どうしの到着順は保証されないので、有効フラグと時刻を合わせて見てください。

`Joy` の並び:

| Topic | `axes` | `buttons` |
| --- | --- | --- |
| `joy` | trigger, squeeze, touchpad X, Y, thumbstick X, Y | trigger, squeeze, touchpad press, thumbstick press, A/X, B/Y, touchpad touch |
| `hand_gestures` | ピンチの距離 (m), 握りの距離 (m) | pinch, squeeze |

ピンチは親指の先と人差し指の先、握り（squeeze）は中指の先と中指の基節のあいだの距離です（グーで true）。ボタンの判定は Vuer のしきい値を使います。

### XR に文を出す

| Topic | 型 | 内容 |
| --- | --- | --- |
| `/xr/message` | `std_msgs/String` | 利用者の 1 m 正面に出す短い文（200 文字まで）。空文字列で消えます |

購読は Reliable、Transient Local なので、ブリッジより先に送った文も表示されます。頭を大きく回すと、文は正面へ移ります。

```bash
ros2 topic pub --once --qos-durability transient_local /xr/message std_msgs/msg/String "{data: 'トルクが入っていません'}"
ros2 topic pub --once --qos-durability transient_local /xr/message std_msgs/msg/String "{data: ''}"
```

## 座標系と時刻

姿勢は WebXR の `local-floor` 基準空間から取ります。原点と向きはランタイムが決め、リセンターや新しいセッションで変わることがあります。位置の単位はメートルです。

| モード | 既定の `frame_id` | 軸 |
| --- | --- | --- |
| 既定 | `xr_origin` | +X 前、+Y 左、+Z 上（REP-103） |
| `raw:=true` | `webxr` | +X 右、+Y 上、−Z 前（WebXR） |

変換は基準の軸と、機器・関節それぞれのローカル軸の両方に掛かります。位置 `(x, y, z)` は `(-z, -x, y)`、クォータニオン `(qx, qy, qz, qw)` は `(-qz, -qx, qy, qw)` になります。ロボットと結び付けるときは、`xr_origin` とのあいだの TF を出します。

`header.stamp` は、ブリッジが Vuer のイベントを処理した時点の ROS の時刻です。1 つのイベントに含まれる姿勢とボタンは同じ時刻になります。ブラウザ側の時刻は使いません（時計が同期していないため）。

### 手の関節の順序

左右とも WebXR の [XRHandJoint](https://immersive-web.github.io/webxr-hand-input/#enumdef-xrhandjoint) の順です。0 が手首、1〜4 が親指の metacarpal、proximal、distal、tip、続いて人差し指（5〜9）、中指（10〜14）、薬指（15〜19）、小指（20〜24）がそれぞれ metacarpal、proximal、intermediate、distal、tip です。

## パラメータ

[config/bridge.yaml](config/bridge.yaml) をコピーして編集し、`config_file:=/path/to/bridge.yaml` で渡します。右端の列の launch 引数で上書きもできます。

| パラメータ | 既定値 | 意味 | launch 引数 |
| --- | --- | --- | --- |
| `network.mode` | `local` | `local` か `tailscale` | `network` |
| `network.host` | 空 | URL のホスト。空なら LAN の IP、または MagicDNS 名 | `host` |
| `network.listen_host` | 空 | 待ち受けのアドレス。空なら `0.0.0.0`（local）、tailnet の IPv4（tailscale） | `listen_host` |
| `network.port` | `8012` | HTTPS と WSS のポート | `port` |
| `cert_file` / `key_file` | 空 | PEM の証明書（フルチェーン）と鍵。空なら `~/.config/webxr_tracking_ros2/` の `server.*`（local）か `tailscale.*` | `cert_file` / `key_file` |
| `qr_code` | `true` | URL を QR コードでも表示 | |
| `topic_namespace` | `/xr` | Topic の接頭辞 | |
| `raw` | `false` | WebXR の軸で配信 | `raw` |
| `frame_id` | 空 | 空なら `xr_origin`（raw では `webxr`） | |
| `qos_reliability` | `best_effort` | データの Topic: `best_effort` か `reliable` | |
| `qos_depth` | `5` | データの Topic の Keep Last の深さ | |
| `stream_fps` | `90` | 各ストリームの目標レート、1〜120 Hz | `stream_fps` |
| `tracking_timeout_sec` | `0.5` | この時間更新のない入力は無効（配信周期 2 回分が下限） | |
| `input_mode` | `both` | `both`、`hands`、`controllers` | |

Quest 3 の手は 90 Hz で届きます。`stream_fps` をそれより上げても、同じサンプルが重ねて届くだけです。処理が追いつかない小さな計算機（負荷やメモリ）では、60 Hz などに下げると遅れが小さくなります。

## RViz の例

```bash
ros2 launch webxr_tracking_ros2 visualize.launch.py
```

ヘッドセットを箱、手を掌・関節・骨、コントローラを軸で描きます（`/xr/markers` の `visualization_msgs/MarkerArray`）。トラッキングが失われたマーカーは消えます。ブリッジに合わせて `raw:=true`、`frame_id:=`、`topic_namespace:=` を渡し、`rviz:=false` でマーカーのノードだけを動かせます。

## テスト

```bash
cd ~/xr_ws
python "$(command -v colcon)" test --packages-select webxr_tracking_ros2 --python-testing pytest
colcon test-result --verbose

# ROS 2 なしで: デコーダ、有効フラグ、本物の Vuer サーバー相手の TLS と WSS
cd ~/xr_ws/src/webxr_tracking_ros2
python -m pip install pytest
python -m pytest -q
```

apt の `colcon` はシステムの Python で動くので、venv の `python` 経由で呼ぶと、テストから Vuer を読み込めます。Tailscale の CLI は模擬します。Node.js があれば、ブラウザ用スクリプトが送るフレームもテストします。

## 補足

- Quest 3 のハンドトラッキングを Tailscale 経由で、Ubuntu 24.04 amd64 の ROS 2 Jazzy と、Jetson（arm64）上の ROS 2 Jazzy コンテナで確かめています。コントローラ、ジェスチャー、再接続、LAN モードは、Chromium と WebXR エミュレーター IWER で確かめています。
- Vuer 0.2.0（`requirements.txt` で固定）を前提にしています。イベントの形式はこの版で確認したもので、Vuer を更新するときは確認し直してください。
- Quest を首から下げるなど顔以外に着けたときも、`/xr/head/pose` はヘッドセットの姿勢です。手はヘッドセットのカメラに映っている必要があります。

## ライセンス

[MIT](LICENSE)。サードパーティ（Vuer、qrcode、aiohttp）の表示は [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) にあります。
