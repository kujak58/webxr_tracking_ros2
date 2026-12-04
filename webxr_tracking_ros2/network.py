"""Resolve LAN or Tailnet endpoints and prepare the TLS listener."""

import fcntl
import ipaddress
import json
import re
import socket
import ssl
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

CONFIG_DIRECTORY = Path("~/.config/webxr_tracking_ros2")
TAILNET_RANGE = ipaddress.IPv4Network("100.64.0.0/10")
SIOCGIFADDR = 0x8915  # Linux IPv4 interface address ioctl.


@dataclass(frozen=True)
class Network:
    mode: str
    listen_host: str
    host: str
    port: int

    @property
    def authority(self):
        return self.host if self.port == 443 else f"{self.host}:{self.port}"

    @property
    def origin(self):
        return f"https://{self.authority}"

    @property
    def websocket(self):
        return f"wss://{self.authority}/"

    @property
    def url(self):
        return f"{self.origin}/?{urlencode({'ws': self.websocket})}"


def local_ipv4():
    candidates = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        for _, interface in socket.if_nameindex():
            if interface.startswith(("lo", "tailscale", "docker", "veth", "br-", "virbr")):
                continue
            try:
                result = fcntl.ioctl(probe.fileno(), SIOCGIFADDR, struct.pack("256s", interface.encode()))
            except OSError:
                continue
            address = ipaddress.IPv4Address(result[20:24])
            if not (address.is_loopback or address.is_unspecified or address in TAILNET_RANGE):
                candidates.add(str(address))

        # Selecting a UDP route does not transmit a packet.
        try:
            probe.connect(("192.0.2.1", 443))
            preferred = probe.getsockname()[0]
        except OSError:
            preferred = None

    if preferred in candidates:
        return preferred
    if len(candidates) == 1:
        return candidates.pop()
    interfaces = ", ".join(sorted(candidates)) or "none"
    raise ValueError(f"Could not select a Local IPv4 address ({interfaces}). Set network.host explicitly.")


def tailscale_command(*args):
    command = ["tailscale", *args]
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=5, check=True).stdout
    except FileNotFoundError as error:
        raise ValueError("Tailscale mode requires the tailscale CLI. Install Tailscale and sign in first.") from error
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"{' '.join(command)} timed out. Check that tailscaled is running.") from error
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or "").strip().splitlines()
        reason = detail[0][:250] if detail else f"exit code {error.returncode}"
        raise ValueError(
            f"{' '.join(command)} failed ({reason}). Check tailscaled and your Tailnet login."
        ) from error


def tailscale_addresses():
    try:
        status = json.loads(tailscale_command("status", "--json"))
    except json.JSONDecodeError as error:
        raise ValueError("tailscale status --json returned invalid JSON.") from error
    if not isinstance(status, dict):
        raise ValueError("tailscale status --json returned an unexpected status object.")
    state = status.get("BackendState")
    peer = status.get("Self")
    if state != "Running" or not isinstance(peer, dict):
        raise ValueError(f"Tailscale is not connected (BackendState={state!r}). Start Tailscale and sign in.")
    output = tailscale_command("ip", "-4").strip()
    try:
        address = ipaddress.IPv4Address(output)
    except ValueError as error:
        raise ValueError("tailscale ip -4 did not return a Tailnet IPv4 address.") from error
    dns_name = peer.get("DNSName")
    return str(address), dns_name.rstrip(".") if isinstance(dns_name, str) else ""


def advertised_host(host):
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", host):
            raise ValueError("network.host must be an IP address or DNS name.")
        return host.lower()
    if address.is_unspecified or "%" in str(address):
        raise ValueError("network.host must be a reachable IP address or DNS name.")
    return f"[{address}]" if address.version == 6 else str(address)


def resolve_network(mode, host, port, listen_host):
    if not 1 <= port <= 65535:
        raise ValueError("network.port must be between 1 and 65535.")
    host, listen_host = host.strip(), listen_host.strip()
    if mode == "local":
        host = host or local_ipv4()
        listen_host = listen_host or "0.0.0.0"
    elif mode == "tailscale":
        address, dns_name = tailscale_addresses()
        host = host or dns_name or address
        listen_host = listen_host or address
    else:
        raise ValueError("network.mode must be local or tailscale.")
    return Network(mode, listen_host, advertised_host(host), port)


def tls_context(mode, cert_file, key_file):
    default_name = "tailscale" if mode == "tailscale" else "server"
    cert = Path(cert_file or CONFIG_DIRECTORY / f"{default_name}.crt").expanduser()
    key = Path(key_file or CONFIG_DIRECTORY / f"{default_name}.key").expanduser()
    for path in (cert, key):
        if not path.is_file():
            raise ValueError(f"TLS file not found: {path}. See the README for {mode} certificate setup.")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context
