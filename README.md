# webxr_tracking_ros2

Lightweight WebXR tracking for ROS 2, powered by Vuer.

Meta Quest 3 のブラウザから届く WebXR の HMD、手、コントローラを、標準 ROS 2 メッセージで配信するセンサードライバです。サーバーには Vuer の Python パッケージと同梱クライアントを使用します。ROS 2 パッケージは `ament_python` の1個です。

## ネイティブインストール

初期ターゲットは Ubuntu 24.04 上の ROS 2 Jazzy とシステム Python 3.12 です。Jazzy の Ubuntu 24.04 deb は amd64 と arm64 向けに公開されています。Jetson では Ubuntu 24.04 ベースの JetPack 7.2 系に対応する Thor / Orin が候補です。Ubuntu 22.04 ベースの JetPack 6 では、OS に対応する ROS 2 Humble が候補ですが、この組み合わせは未検証です。Vuer 0.2.0 の wheel は `py3-none-any` で、Python 3.12 / Linux aarch64 向けに基本依存のバイナリ wheel を解決できることを確認しました。CUDA、Docker、Unity はインストール手順に含まれません。 [ROS REP-2000](https://www.ros.org/reps/rep-2000.html) · [JetPack 7.2](https://developer.nvidia.com/embedded/jetpack/downloads/archive-7.2) · [JetPack 6.2](https://developer.nvidia.com/embedded/jetpack-sdk-62) · [Vuer 0.2.0](https://pypi.org/project/vuer/0.2.0/)

[ROS 2 Jazzy の公式手順](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html)で apt リポジトリを設定し、`ros-jazzy-ros-base` をインストールします。RViz を同じマシンで使用する場合は `ros-jazzy-rviz2` もインストールします。

```bash
sudo apt install python3-venv python3-colcon-common-extensions python3-rosdep openssl
source /opt/ros/jazzy/setup.bash
mkdir -p ~/xr_ws/src
cd ~/xr_ws
git clone https://github.com/Partmaton/webxr_tracking_ros2.git src/webxr_tracking_ros2
# rosdep を初めて使う場合は先に sudo rosdep init を1回実行
rosdep update
rosdep install --from-paths src --ignore-src -r -y --rosdistro jazzy
/usr/bin/python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -r src/webxr_tracking_ros2/requirements.txt
colcon build --packages-select webxr_tracking_ros2
source install/setup.bash
```

すでに `uv` がある環境では、`venv` の作成から Python 依存のインストールまでを次のコマンドに置き換えられます。システム Python の `ensurepip` が利用できない場合にも使えます。

```bash
uv venv --allow-existing --system-site-packages --seed --python /usr/bin/python3 .venv
source .venv/bin/activate
uv pip install -r src/webxr_tracking_ros2/requirements.txt
```

別のターミナルで起動するときも、`/opt/ros/jazzy/setup.bash`、`~/xr_ws/.venv/bin/activate`、`~/xr_ws/install/setup.bash` の順に読み込みます。起動スクリプトの `python3` は有効化した仮想環境から解決されます。

## 起動と接続

```bash
# LAN（既定）
ros2 launch webxr_tracking_ros2 tracking.launch.py

# Tailnet
ros2 launch webxr_tracking_ros2 tracking.launch.py network:=tailscale
```

起動前に、選択した方式の証明書を以下の手順で用意します。モードは YAML の `network.mode` または Launch 引数 `network` で選びます。サーバーが待ち受けを開始すると、プロジェクト名、モード、**Quest WebXR URL**、デバイス接続状態と QR コードが表示されます。URL と QR コードには同じ HTTPS ページと明示的な WSS 接続先が入っています。SSH 端末でも表示できます。

1. Quest Browser で **Quest WebXR URL** を開きます。QR を読み取れる機器を使う場合も、同じ URL を Quest Browser で開きます。
2. ページは **ブラウザ表示** で開きます。**パススルー** を選ぶと `immersive-ar` が始まり、Quest がカメラ映像をヘッドセット内で合成します。手やコントローラを配信するにはパススルーを開始します。ブラウザ表示中はネットワーク接続を保ちます。
3. パススルーから戻るには、オーバーレイに表示される **ブラウザ表示** を選びます。オーバーレイが利用できない場合は、Quest のシステム操作で WebXR セッションを終了します。
4. 手指を使う場合は Quest のハンドトラッキングを有効にします。使用可能な入力は XR セッションが提供する入力ソースに従います。切り分けには `input_mode` を `hands` または `controllers` に設定できます。

首掛けなどで本体を顔以外の位置に装着した場合、`/xr/head/pose` が表すのは本体の姿勢です。手の追跡には、本体のカメラから作業位置の両手が見え、WebXR セッションが継続している必要があります。実際の作業姿勢で左右の `hand_valid` と関節の位置飛びを確認してください。 [Meta の手の追跡範囲](https://developers.meta.com/vr/design/hands-limitations-mitigations/)

ブリッジは1クライアントを受理します。別のタブが接続中ならそのタブを閉じます。無応答の WSS 接続は ping/pong で解放します。Vuer クライアントの再試行が終わった場合はページを再読み込みします。Vuer のブラウザ実装は入力機器の表示モデルを jsDelivr の WebXR Input Profiles から取得することがあります。

### Local · LAN の開発用証明書

Quest とサーバーを同じ LAN に置きます。既定の待ち受け先は `0.0.0.0:8012` です。表示用 IP は LAN インターフェースから自動取得し、候補が複数あるときは既定ルートの送信元を優先します。Wi-Fi と有線 LAN の両方を使う場合などは、Quest から到達できる IP を `network.host` に指定します。待ち受けも特定の NIC に制限する場合は `network.listen_host` を指定します。接続先を信頼済みの LAN に限定してください。

以下はサーバーの LAN IP が `192.168.1.50` の例です。接続 URL の IP と証明書の SAN を揃えます。

```bash
LAN_IP=192.168.1.50
CERT_DIR="$HOME/.config/webxr_tracking_ros2"
umask 077
mkdir -p "$CERT_DIR"
openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 365 \
  -keyout "$CERT_DIR/server.key" -out "$CERT_DIR/server.crt" \
  -subj "/CN=${LAN_IP}" \
  -addext "subjectAltName=IP:${LAN_IP},IP:127.0.0.1,DNS:localhost"
ros2 launch webxr_tracking_ros2 tracking.launch.py host:="$LAN_IP"
```

Quest Browser では自己署名証明書を信頼するか、ブラウザが許可する場合は証明書の警告画面から続行します。WSS が証明書エラーになる環境では、Quest が信頼する CA の証明書を使用します。PC で HTTPS と SAN を確認するには `curl --cacert "$CERT_DIR/server.crt" -L "https://$LAN_IP:8012/"` を実行します。 [Meta の WebXR 開発手順](https://developers.meta.com/vr/documentation/web/webxr-first-steps/) · [Vuer の TLS ガイド](https://vuer-py.readthedocs.io/en/latest/tutorials/basics/ssl_proxy_webxr.html)

管理している DNS 名を LAN 内で解決させ、公開 CA の証明書を使用することもできます。例として ACME の DNS-01 チャレンジを利用できます。実行ユーザーが読み取れる PEM のフルチェーンと秘密鍵を指定します。 [Let's Encrypt の DNS-01 手順](https://letsencrypt.org/docs/challenge-types/#dns-01-challenge)

```bash
ros2 launch webxr_tracking_ros2 tracking.launch.py \
  host:=xr.example.com cert_file:=/path/to/fullchain.pem key_file:=/path/to/privkey.pem
```

### Tailscale · Tailnet の HTTPS 証明書

サーバーを Tailnet に参加させ、MagicDNS と HTTPS Certificates を利用できるようにします。Quest 側のネットワークにも、サーバーの Tailnet IPv4 への経路と MagicDNS 名の名前解決が必要です。Tailnet のアクセスポリシーでポート `8012/tcp` を許可します。Tailscale の導入、ログイン、経路、DNS、アクセスポリシーは利用者が管理します。 [Tailscale の HTTPS 設定](https://tailscale.com/docs/how-to/set-up-https-certificates) · [MagicDNS](https://tailscale.com/docs/features/magicdns)

ブリッジは `tailscale status --json` と `tailscale ip -4` で情報を読み取ります。既定では Tailnet IPv4 に待ち受け、URL には `Self.DNSName` の FQDN を使います。FQDN がない場合は Tailnet IPv4 が接続先になり、その IP を SAN に含む信頼済み証明書が必要です。HTTPS/WSS はブリッジが直接終端します。

```bash
CERT_DIR="$HOME/.config/webxr_tracking_ros2"
mkdir -p "$CERT_DIR"
TAILNET_NAME=$(tailscale status --json | python3 -c \
  'import json, sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
# Tailscale の権限に応じて、証明書発行コマンドに sudo を付けます。
tailscale cert --cert-file="$CERT_DIR/tailscale.crt" \
  --key-file="$CERT_DIR/tailscale.key" "$TAILNET_NAME"
ros2 launch webxr_tracking_ros2 tracking.launch.py network:=tailscale
```

鍵ファイルはブリッジを実行するユーザーが読み取れるようにし、他のユーザーには公開しません。証明書の更新後はブリッジを再起動します。証明書の発行で FQDN が Certificate Transparency に登録されます。Vuer の HTTPS/WSS ポートへのアクセスは Tailnet の経路とアクセスポリシーに従います。Serve と Funnel の設定操作はブリッジに含まれません。 [Tailscale の証明書発行と公開ログ](https://tailscale.com/docs/how-to/set-up-https-certificates) · [Tailscale CLI](https://tailscale.com/docs/reference/tailscale-cli)

### パラメータ

[config/bridge.yaml](config/bridge.yaml) をコピーして編集し、`config_file:=/path/to/bridge.yaml` を渡します。`network` 配下の項目と TLS ファイルは Launch 引数でも上書きできます。値は起動時に読み込まれます。

| パラメータ | 既定値 | 用途 | Launch 引数 |
| --- | --- | --- | --- |
| `network.mode` | `local` | `local` または `tailscale` | `network` |
| `network.host` | 空 | URL に表示するホスト。空の場合は LAN IP または MagicDNS 名を自動取得 | `host` |
| `network.listen_host` | 空 | 待ち受け先。空の場合は Local で `0.0.0.0`、Tailscale で Tailnet IPv4 | `listen_host` |
| `network.port` | `8012` | HTTPS と WSS の共通ポート | `port` |
| `cert_file` | 空 | PEM 証明書。空の場合は `~/.config/webxr_tracking_ros2/` の `server.crt` または `tailscale.crt` | `cert_file` |
| `key_file` | 空 | PEM 秘密鍵。空の場合は同じディレクトリの `server.key` または `tailscale.key` | `key_file` |
| `qr_code` | `true` | `false` で端末の QR コード表示を無効化 | |
| `topic_namespace` | `/xr` | Topic の接頭辞 | |
| `raw` | `false` | `true` で従来の WebXR 座標を出力 | `raw` |
| `frame_id` | 空 | 空の場合は通常モードの `xr_origin`、raw の `webxr` を使用 | |
| `qos_reliability` | `best_effort` | データ Topic は `best_effort` または `reliable` | |
| `qos_depth` | `5` | データ Topic の Keep Last 深さ | |
| `stream_fps` | `30` | Vuer 各コンポーネントの目標送信頻度 (1–120 Hz) | `stream_fps` |
| `tracking_timeout_sec` | `0.5` | WebXR 通知のタイムアウト。サンプルのタイムアウトには配信周期2回分を下限として適用 | |
| `input_mode` | `both` | `both`、`hands`、`controllers` | |

## ROS 2 インターフェース

既定の接頭辞は `/xr` です。`{side}` は `left` または `right` です。

| Topic | 型 | 内容 |
| --- | --- | --- |
| `/xr/head/pose` | `geometry_msgs/msg/PoseStamped` | HMD の中心姿勢 |
| `/xr/{side}/hand_joints` | `geometry_msgs/msg/PoseArray` | 手の25関節姿勢 |
| `/xr/{side}/controller_pose` | `geometry_msgs/msg/PoseStamped` | コントローラの `targetRaySpace` 姿勢 |
| `/xr/{side}/joy` | `sensor_msgs/msg/Joy` | コントローラの入力 |
| `/xr/{side}/hand_gestures` | `sensor_msgs/msg/Joy` | 手の Pinch / Squeeze |
| `/xr/head/tracking_valid` | `std_msgs/msg/Bool` | HMD 姿勢が有効 |
| `/xr/{side}/hand_valid` | `std_msgs/msg/Bool` | 同側の25関節がすべて有効 |
| `/xr/{side}/controller_valid` | `std_msgs/msg/Bool` | 同側のコントローラ姿勢が有効 |
| `/xr/{side}/joy_valid` | `std_msgs/msg/Bool` | 同側のコントローラ入力が有効 |
| `/xr/{side}/hand_gestures_valid` | `std_msgs/msg/Bool` | 同側の手のジェスチャー入力が有効 |
| `/xr/{side}/tracking_valid` | `std_msgs/msg/Bool` | 同側の手またはコントローラ姿勢が有効 |
| `/xr/connected` | `std_msgs/msg/Bool` | 受理済みの Vuer セッションが接続中 |

`Joy` の要素は固定順序です。

| Topic 末尾 | `axes` | `buttons` |
| --- | --- | --- |
| `joy` | trigger, squeeze, touchpad X/Y, thumbstick X/Y | trigger, squeeze, touchpad press, thumbstick press, A/X, B/Y, touchpad contact |
| `hand_gestures` | pinch 距離 [m], squeeze 距離 [m] | pinch, squeeze |

A/X と B/Y は Vuer の `aButton` と `bButton` です。touchpad contact は Vuer の `touched` または `pressed` を表します。Pinch の距離は親指先端と人差し指先端の間、手の Squeeze の距離は中指先端と中指の基節の間です。ボタン判定は Vuer の値を使います。コントローラの Squeeze はコントローラのアナログ入力です。 [Vuer のコントローラ仕様](https://github.com/vuer-ai/vuer/blob/main/docs/examples/vr_xr/motion_controllers.md) · [Vuer 配布版](https://pypi.org/project/vuer/0.2.0/)

Quest でコントローラを使いながら入力を確認するには `ros2 topic echo /xr/right/joy --qos-reliability best_effort` を実行します。実際の配信レートは端末とブラウザに依存し、`ros2 topic hz /xr/right/joy` などで測れます。ブリッジを 60 Hz の設定で起動する例は以下です。

```bash
ros2 launch webxr_tracking_ros2 tracking.launch.py network:=tailscale stream_fps:=60
```

データは Volatile / Keep Last で配信します。状態は Reliable / Transient Local / Keep Last 1 で、起動時の `false` と状態が変わるたびに配信します。入力が消失した場合は該当する有効性を下げ、データの配信を止めます。WebXR の有効性通知とデータはどちらも鮮度を監視します。WebXR が姿勢を返す場合は、ランタイムが推定した位置も配信されます。ブラウザがページを開いた段階で `connected` は真になり、XR モード開始後に各入力の有効性が上がります。別 Topic 間の到着順序は保証されないため、購読側では有効性とデータの時刻を併用します。

```bash
ros2 topic echo /xr/connected --qos-durability transient_local
ros2 topic echo /xr/head/pose --qos-reliability best_effort
ros2 topic echo /xr/left/hand_valid --qos-durability transient_local
ros2 topic hz /xr/left/hand_joints
```

### 座標系と時刻

HMD、両手の全関節、コントローラの姿勢は WebXR の床基準 `local-floor` から取得します。原点や方位は XR ランタイムが決め、リセンターや XR セッションの再開始で変わり得ます。どちらのモードも右手系で、位置はメートル単位です。 [WebXR の座標系](https://www.w3.org/TR/webxr/#coordinate-system) · [ローカル床基準空間](https://www.w3.org/TR/webxr/#local-floor-reference-space)

| モード | 既定の `frame_id` | 軸の向き |
| --- | --- | --- |
| 通常 | `xr_origin` | +X が前、+Y が左、+Z が上（ROS REP-103） |
| raw | `webxr` | +X が右、+Y が上、−Z が前（従来の WebXR 座標） |

Vuer の4×4行列は column-major で、平行移動は添字12〜14です。回転は左上3×3から単位クォータニオン（XYZW）に変換します。通常モードでは位置を `(-z, -x, y)`、クォータニオンを `(-qz, -qx, qy, qw)` に変換します。姿勢は基準座標系と入力機器・関節のローカル軸の両方を同じ規約にそろえます。Joy の軸とボタンの値はコントローラの入力規約を維持します。実機の `base_link` と結び付ける場合は、設置位置と方位を TF で与えます。 [ROS REP-103](https://github.com/ros-infrastructure/rep/blob/master/rep-0103.rst#axis-orientation)

```bash
# 従来の WebXR 座標を使う場合
ros2 launch webxr_tracking_ros2 tracking.launch.py raw:=true
ros2 run webxr_tracking_ros2 bridge --raw
```

`header.stamp` は Vuer イベントをブリッジが処理した時点の ROS クロックです。1イベント内の左右・関節・ボタンには同じ値を使います。Vuer 0.2.0 のクライアント時刻は HMD がミリ秒、手とコントローラは秒で、ROS との時計同期もないためサンプル時刻には使いません。無効判定の経過時間はホストの単調クロックで測ります。

### PoseArray の関節順序

WebXR の標準順序を左右とも維持します。 [WebXR Hand Input の XRHandJoint](https://immersive-web.github.io/webxr-hand-input/#enumdef-xrhandjoint)

| Index | 関節 | Index | 関節 |
| ---: | --- | ---: | --- |
| 0 | wrist | 13 | middle-finger-phalanx-distal |
| 1 | thumb-metacarpal | 14 | middle-finger-tip |
| 2 | thumb-phalanx-proximal | 15 | ring-finger-metacarpal |
| 3 | thumb-phalanx-distal | 16 | ring-finger-phalanx-proximal |
| 4 | thumb-tip | 17 | ring-finger-phalanx-intermediate |
| 5 | index-finger-metacarpal | 18 | ring-finger-phalanx-distal |
| 6 | index-finger-phalanx-proximal | 19 | ring-finger-tip |
| 7 | index-finger-phalanx-intermediate | 20 | pinky-finger-metacarpal |
| 8 | index-finger-phalanx-distal | 21 | pinky-finger-phalanx-proximal |
| 9 | index-finger-tip | 22 | pinky-finger-phalanx-intermediate |
| 10 | middle-finger-metacarpal | 23 | pinky-finger-phalanx-distal |
| 11 | middle-finger-phalanx-proximal | 24 | pinky-finger-tip |
| 12 | middle-finger-phalanx-intermediate | | |

## RViz サンプル

```bash
ros2 launch webxr_tracking_ros2 visualize.launch.py
```

ブリッジと同じ ROS ドメインで起動します。HMD を箱、両手を掌の面・関節・骨格、コントローラを軸で表示します。マーカーノードは `/xr/markers` に標準の `visualization_msgs/msg/MarkerArray` を送り、HMD や手の追跡が無効になれば該当のマーカーを消します。既定の Fixed Frame は `xr_origin` です。ブリッジを raw で起動した場合は `visualize.launch.py raw:=true` を使います。ブリッジの `frame_id` を指定した場合は、可視化にも同じ値を渡します。

ヘッドレス環境では `rviz:=false` を付けるとマーカーノードだけが起動します。ブリッジの Topic 接頭辞を変更した場合は `topic_namespace:=/your_namespace` を渡し、RViz の Topic も合わせます。RViz 自体の描画レートは **Global Options → Frame Rate** で設定します。

## Vuer 調査結果

| コンポーネント | イベント | 0.2.0 の配信形式 |
| --- | --- | --- |
| `Head(stream=True)` | `HEAD_MOVE` | `value.matrix` が `getViewerPose` 由来の16要素 |
| `Hands(stream=True)` | `HAND_MOVE` | `value.left/right` が各400要素、`leftState/rightState` に距離と判定 |
| `MotionControllers(stream=True)` | `CONTROLLER_MOVE` | `value.left/right` が各16要素、`leftState/rightState` にボタンと軸。クライアントが採用するのは6ボタン以上の XR gamepad |

手とコントローラの形式は Vuer の公式例、既存の TeleVuer、および 0.2.0 wheel のブラウザ実装を照合しました。TeleVuer が頭部に使う `CAMERA_MOVE` はカメラ操作にも使われるため、このブリッジは 0.2.0 の XR 専用 `Head` を使用します。同梱クライアントが直前の頭部・コントローラ行列を再送する条件を考慮し、同じ WSS に有効性を送る小さなブラウザスクリプトを読み込ませています。Vuer 配布物の更新時はイベントと挙動の再確認が必要です。 [Vuer ハンドトラッキング](https://github.com/vuer-ai/vuer/blob/main/docs/examples/vr_xr/hand_tracking.md) · [Vuer コントローラ](https://github.com/vuer-ai/vuer/blob/main/docs/examples/vr_xr/motion_controllers.md) · [TeleVuer](https://github.com/unitreerobotics/televuer/blob/main/src/televuer/televuer.py) · [Vuer 0.2.0](https://pypi.org/project/vuer/0.2.0/)

## 検証

```bash
cd ~/xr_ws
python "$(command -v colcon)" test --packages-select webxr_tracking_ros2 --python-testing pytest
colcon test-result --verbose

# ROS 2 を使わずにデコーダ、状態遷移、Vuer の TLS / WSS をテスト
cd ~/xr_ws/src/webxr_tracking_ros2
python -m pip install pytest
python -m pytest -q
```

自動テストには行列の変換と拒否、25関節の順序、Joy の対応、有効性・期限切れ・再接続、証明書を検証する HTTPS と実際の Vuer への WSS 接続を含みます。Tailscale の CLI はテストで模擬し、ログイン状態、コマンドエラー、FQDN と IPv4 の選択を確認します。Node.js が利用できる場合は、ブラウザ用スクリプトが Vuer の WSS に渡す状態フレームも検証します。

apt がインストールする `colcon` の実行スクリプトはシステム Python を指定しています。上記のテストコマンドでは、仮想環境の Python を使って Vuer も読み込めるようにしています。

Ubuntu 24.04 amd64 の Jazzy でビルド、Launch、DDS 購読を確認しました。Chromium と IWER の組み合わせでは、Vuer からの HMD、両手、コントローラ、Joy、ジェスチャーの配信、モード切り替え、可視状態の消失と復帰、再接続を確認しました。エミュレーションの `immersive-ar` は AR セッションの接続確認です。

Tailscale モードでは実際の CLI を使い、取得した Tailnet IPv4 へのバインドと、同じホストから MagicDNS の FQDN に接続する HTTPS/WSS を確認しました。この試験では一時的な自己署名証明書を信頼するクライアントを使用しました。別の Tailnet 端末や、Tailscale が発行した証明書での確認は下記の実機項目です。

### Quest 3 と Jetson の実機検証項目

- Local で同じ LAN に接続し、SSH 端末の QR コードを読み取ります。Quest Browser で HTTPS の信頼状態と、WSS 接続後の `/xr/connected` を確認します。
- Tailscale で Tailnet の別ネットワークから MagicDNS 名を解決し、QR の URL で HTTPS/WSS を確立します。Tailnet の経路を切断・復帰し、`connected` と有効性の通知を確認します。
- 実際のパススルー表示とブラウザ表示への復帰、左右の手と Touch Plus の切り替え、ボタン・スティック・Pinch/Squeeze、遮蔽・スリープ・リセンター時の挙動を確認します。
- Jetson ARM64 での起動・負荷と、RViz サンプルの画面表示を確認します。

## ライセンス

[MIT](LICENSE)。Vuer、qrcode などの表示は [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) を参照してください。
