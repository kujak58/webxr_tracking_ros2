import json
import socket
import subprocess
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from webxr_tracking_ros2 import network


@pytest.mark.parametrize("preferred", ["192.168.2.5", None])
def test_local_autodetection_with_multiple_interfaces(monkeypatch, preferred):
    class Probe:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def fileno(self):
            return 1

        def connect(self, target):
            if preferred is None:
                raise OSError("no default route")

        def getsockname(self):
            return preferred, 0

    def interface_address(fd, request, name):
        ip = {b"eth0": "192.168.1.5", b"wlan0": "192.168.2.5"}[name.rstrip(b"\x00")]
        return bytes(20) + socket.inet_aton(ip)

    monkeypatch.setattr(network.socket, "socket", lambda *args: Probe())
    monkeypatch.setattr(network.socket, "if_nameindex", lambda: [
        (1, "lo"), (2, "eth0"), (3, "wlan0"), (4, "tailscale0"),
    ])
    monkeypatch.setattr(network.fcntl, "ioctl", interface_address)
    if preferred is not None:
        assert network.local_ipv4() == preferred
    else:
        with pytest.raises(ValueError, match="Set network.host explicitly"):
            network.local_ipv4()


def test_local_selects_lan_ipv4_and_never_calls_tailscale(monkeypatch):
    monkeypatch.setattr(network, "local_ipv4", lambda: "192.168.1.20")
    result = network.resolve_network("local", "", 8012, "")
    assert (result.host, result.listen_host) == ("192.168.1.20", "0.0.0.0")
    assert result.url.startswith("https://192.168.1.20:8012/")
    assert parse_qs(urlsplit(result.url).query) == {"ws": ["wss://192.168.1.20:8012/"]}


def test_manual_address_and_listen_are_independent():
    result = network.resolve_network("local", "2001:db8::1", 8080, "::")
    assert result.origin == "https://[2001:db8::1]:8080"
    assert result.listen_host == "::"
    assert parse_qs(urlsplit(result.url).query) == {"ws": ["wss://[2001:db8::1]:8080/"]}
    assert network.resolve_network("local", "XR.LAN", 443, "").origin == "https://xr.lan"


@pytest.mark.parametrize("dns,host_override,expected", [
    ("node.example.ts.net.", "", "node.example.ts.net"),
    ("node.example.ts.net.", "xr.example.net", "xr.example.net"),
    ("", "", "100.64.2.3"),
])
def test_tailscale_reads_status_and_ip_and_prefers_magicdns(monkeypatch, dns, host_override, expected):
    calls = []
    responses = {
        ("tailscale", "status", "--json"): json.dumps({
            "BackendState": "Running", "Self": {"DNSName": dns},
        }),
        ("tailscale", "ip", "-4"): "100.64.2.3\n",
    }

    def command(args, *, capture_output, text, timeout, check):
        assert capture_output and text and check and timeout == 5
        calls.append(tuple(args))
        return SimpleNamespace(stdout=responses[tuple(args)])

    monkeypatch.setattr(subprocess, "run", command)
    result = network.resolve_network("tailscale", host_override, 8012, "")
    assert calls == list(responses)
    assert result.host == expected
    assert result.listen_host == "100.64.2.3"
    assert result.origin == f"https://{expected}:8012"


@pytest.mark.parametrize("failure,pattern", [
    (FileNotFoundError(), "requires the tailscale CLI"),
    (subprocess.TimeoutExpired(["tailscale", "status", "--json"], 5), "timed out"),
    (subprocess.CalledProcessError(1, ["tailscale", "status"], stderr="cannot connect to tailscaled"), "cannot connect"),
])
def test_tailscale_reports_cli_failures(monkeypatch, failure, pattern):
    def command(*args, **kwargs):
        raise failure

    monkeypatch.setattr(subprocess, "run", command)
    with pytest.raises(ValueError, match=pattern):
        network.resolve_network("tailscale", "", 8012, "")


@pytest.mark.parametrize("status,pattern", [
    ("{", "invalid JSON"), ("[]", "unexpected status"),
    ('{"BackendState":"NeedsLogin","Self":null}', "NeedsLogin"),
])
def test_tailscale_reports_invalid_or_logged_out_status(monkeypatch, status, pattern):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=status))
    with pytest.raises(ValueError, match=pattern):
        network.resolve_network("tailscale", "", 8012, "")


def test_terminal_output_can_disable_the_qr_and_prints_complete_url(capsys):
    pytest.importorskip("vuer")
    from webxr_tracking_ros2.server import print_connection

    result = network.resolve_network("local", "127.0.0.1", 8012, "127.0.0.1")
    print_connection(result, qr_code=False)
    report = capsys.readouterr().out
    assert f"Quest WebXR URL: {result.url}" in report
    assert "webxr_tracking_ros2" in report
    assert "XR device: disconnected" in report
    assert "██" not in report
