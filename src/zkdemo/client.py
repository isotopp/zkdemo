"""Publish a cluster membership snapshot to a local endpoint file."""

import argparse
import os
from pathlib import Path
from threading import Event

from kazoo.client import KazooClient
from kazoo.exceptions import NoNodeError


def cluster_snapshot(client: KazooClient, cluster: str) -> bytes:
    try:
        children = client.get_children(cluster)
    except NoNodeError:
        raise ValueError(f"cluster {cluster!r} does not exist") from None

    lines = []
    for name in sorted(children):
        member = f"{cluster}/{name}"
        endpoint, _ = client.get(member)
        if b"\n" in endpoint or b"\0" in endpoint:
            raise ValueError(f"member {member!r} contains LF or NUL in its endpoint")
        lines.append(endpoint + b" # " + name.encode("utf-8") + b"\n")
    return b"".join(lines)


def publish_snapshot(target: Path, snapshot: bytes) -> None:
    temporary = target.with_name(f"{target.name}.{os.getpid()}")
    output = temporary.open("xb")
    try:
        with output:
            output.write(snapshot)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def run_client(client: KazooClient, args: argparse.Namespace) -> None:
    if args.cluster in {"", ".", ".."} or any(
        character in args.cluster for character in "/\r\n\0"
    ):
        raise ValueError("--cluster must be a valid single ZooKeeper path component")
    target: Path = args.file
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        publish_snapshot(target, cluster_snapshot(client, f"/{args.cluster}"))
    except OSError as exc:
        raise ValueError(f"could not publish endpoint file {target}: {exc}") from exc
    try:
        Event().wait()
    except KeyboardInterrupt:
        return
