"""Validate ZooKeeper host and port syntax without resolving DNS."""

import re
from ipaddress import ip_address

HOST = r"\[[^\[\]\s]+\]|[A-Za-z0-9.-]+"
DNS_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def parse_port(value: str) -> int:
    if re.fullmatch(r"[0-9]+", value):
        port = int(value)
        if 1 <= port <= 65535:
            return port
    raise ValueError(f"invalid port {value!r} (expected 1–65535)")


def parse_host(value: str) -> str:
    if value.startswith("[") and value.endswith("]"):
        address = ip_address(value[1:-1])
        return f"[{address}]" if address.version == 6 else str(address)
    name = value.removesuffix(".")
    if (
        not name
        or len(name) > 253
        or not all(DNS_LABEL.fullmatch(label) for label in name.split("."))
    ):
        raise ValueError(f"invalid hostname {value!r}")
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", value):
        ip_address(value)
    return value


def parse_endpoint(value: str) -> tuple[str, int]:
    match = re.fullmatch(rf"({HOST}):([^:]+)", value)
    if match is None:
        raise ValueError(f"expected host:port, got {value!r}")
    return parse_host(match[1]), parse_port(match[2])


def parse_host_list(value: str) -> list[str]:
    endpoints = []
    for entry in value.split(","):
        host, port = parse_endpoint(entry.strip())
        endpoints.append(f"{host}:{port}")
    return endpoints
