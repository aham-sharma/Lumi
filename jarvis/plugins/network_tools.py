"""
jarvis/plugins/network_tools.py - IP info, ping, port checks, DNS, WiFi, speed test.

All built-in except speedtest (pip install speedtest-cli).
"""
from __future__ import annotations

import logging
import socket
import subprocess
import platform
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.network")

_IS_WIN = platform.system() == "Windows"


class NetworkToolsPlugin(Plugin):
    name = "network_tools"

    def startup(self) -> None:
        logger.info("Network tools ready.")

    def tools(self) -> list[dict]:
        return [
            {
                "name": "get_ip_info",
                "description": "Get local IP address, hostname, and public IP address.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "ping_host",
                "description": "Ping a hostname or IP address and return latency/packet loss.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "host": {"type": "string", "description": "Hostname or IP to ping (e.g. 'google.com', '8.8.8.8')"},
                        "count": {"type": "integer", "description": "Number of ping packets (default: 4)", "default": 4},
                    },
                    "required": ["host"],
                },
            },
            {
                "name": "check_port",
                "description": "Check if a TCP port is open on a host.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "host": {"type": "string", "description": "Hostname or IP"},
                        "port": {"type": "integer", "description": "Port number to check"},
                        "timeout": {"type": "number", "description": "Timeout in seconds (default: 3)", "default": 3},
                    },
                    "required": ["host", "port"],
                },
            },
            {
                "name": "dns_lookup",
                "description": "Resolve a hostname to its IP addresses.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "hostname": {"type": "string", "description": "Domain name to resolve"},
                    },
                    "required": ["hostname"],
                },
            },
            {
                "name": "list_wifi_networks",
                "description": "List nearby WiFi networks (Windows only). Shows SSID and signal strength.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "internet_speed_test",
                "description": (
                    "Run an internet speed test and return download speed, upload speed, and ping. "
                    "Requires: pip install speedtest-cli. Takes about 15-30 seconds."
                ),
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "get_ip_info":
                return self._get_ip_info()
            case "ping_host":
                return self._ping(args["host"], int(args.get("count", 4)))
            case "check_port":
                return self._check_port(args["host"], int(args["port"]), float(args.get("timeout", 3)))
            case "dns_lookup":
                return self._dns_lookup(args["hostname"])
            case "list_wifi_networks":
                return self._list_wifi()
            case "internet_speed_test":
                return self._speed_test()
            case _:
                return f"Unknown network tool: {tool_name}"

    def _get_ip_info(self) -> str:
        try:
            hostname = socket.gethostname()
            local_ip = socket.gethostbyname(hostname)
            # Get public IP via requests
            public_ip = "unavailable"
            try:
                import requests
                r = requests.get("https://api.ipify.org?format=json", timeout=5)
                public_ip = r.json().get("ip", "unavailable")
            except Exception:
                pass
            return f"Hostname: {hostname}\nLocal IP: {local_ip}\nPublic IP: {public_ip}"
        except Exception as e:
            return f"IP info failed: {e}"

    def _ping(self, host: str, count: int) -> str:
        try:
            flag = "-n" if _IS_WIN else "-c"
            result = subprocess.run(
                ["ping", flag, str(count), host],
                capture_output=True, text=True, timeout=20
            )
            output = result.stdout + result.stderr
            if result.returncode == 0:
                # Extract summary line
                lines = [l for l in output.splitlines() if l.strip()]
                summary = lines[-1] if lines else output[:200]
                return f"Ping {host}:\n{summary}"
            return f"Ping failed for {host}:\n{output[:300]}"
        except subprocess.TimeoutExpired:
            return f"Ping timed out for {host}."
        except Exception as e:
            return f"Ping error: {e}"

    def _check_port(self, host: str, port: int, timeout: float) -> str:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return f"Port {port} on {host} is OPEN."
        except (socket.timeout, ConnectionRefusedError):
            return f"Port {port} on {host} is CLOSED or unreachable."
        except Exception as e:
            return f"Port check failed: {e}"

    def _dns_lookup(self, hostname: str) -> str:
        try:
            results = socket.getaddrinfo(hostname, None)
            ips = sorted(set(r[4][0] for r in results))
            return f"DNS for {hostname}:\n" + "\n".join(f"  {ip}" for ip in ips)
        except socket.gaierror:
            return f"Could not resolve: {hostname}"
        except Exception as e:
            return f"DNS lookup failed: {e}"

    def _list_wifi(self) -> str:
        if not _IS_WIN:
            return "WiFi network listing is Windows-only."
        try:
            result = subprocess.run(
                ["netsh", "wlan", "show", "networks", "mode=Bssid"],
                capture_output=True, text=True, timeout=10
            )
            if result.returncode != 0:
                return "Could not list WiFi networks (WiFi may be off)."
            lines = result.stdout.splitlines()
            networks = []
            current = {}
            for line in lines:
                line = line.strip()
                if line.startswith("SSID") and "BSSID" not in line:
                    if current:
                        networks.append(current)
                    current = {"ssid": line.split(":", 1)[-1].strip()}
                elif "Signal" in line:
                    current["signal"] = line.split(":", 1)[-1].strip()
            if current:
                networks.append(current)
            if not networks:
                return "No WiFi networks found."
            result_lines = [f"  {n.get('ssid', '?')} — {n.get('signal', '?')}" for n in networks[:15]]
            return f"Nearby WiFi networks ({len(networks)}):\n" + "\n".join(result_lines)
        except Exception as e:
            return f"WiFi list failed: {e}"

    def _speed_test(self) -> str:
        try:
            import speedtest
            st = speedtest.Speedtest(secure=True)
            st.get_best_server()
            download = st.download() / 1_000_000
            upload = st.upload() / 1_000_000
            ping = st.results.ping
            return (
                f"Speed Test Results:\n"
                f"  Download: {download:.1f} Mbps\n"
                f"  Upload:   {upload:.1f} Mbps\n"
                f"  Ping:     {ping:.0f} ms"
            )
        except ImportError:
            return "speedtest-cli not installed. Run: pip install speedtest-cli"
        except Exception as e:
            return f"Speed test failed: {e}"
