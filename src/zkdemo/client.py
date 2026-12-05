"""Publish a cluster membership snapshot to a local endpoint file."""

import argparse
import math
import os
import random
from collections.abc import Callable
from pathlib import Path
from threading import TIMEOUT_MAX, Event

from kazoo.client import KazooClient
from kazoo.exceptions import ConnectionLoss, NoNodeError, SessionExpiredError
from kazoo.protocol.states import WatchedEvent

DEFAULT_DELAY = 3.0


def parse_delay(raw: str) -> float:
    try:
        delay = float(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "must be a finite non-negative number"
        ) from None
    if not math.isfinite(delay) or delay < 0:
        raise argparse.ArgumentTypeError("must be a finite non-negative number")
    return delay


def cluster_snapshot(
    client: KazooClient, cluster: str, watch: Callable[[WatchedEvent], None]
) -> bytes | None:
    try:
        children = client.get_children(cluster, watch=watch)
    except NoNodeError:
        raise ValueError(f"cluster {cluster!r} does not exist") from None

    lines = []
    for name in sorted(children):
        member = f"{cluster}/{name}"
        try:
            endpoint, _ = client.get(member, watch=watch)
        except NoNodeError:
            # The membership changed after the child list was read.
            return None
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


def watch_cluster(
    client: KazooClient, cluster: str, target: Path, delay: float
) -> None:
    changed = Event()

    def notify(_event: WatchedEvent) -> None:
        changed.set()

    def on_state(_state: str) -> None:
        changed.set()

    client.add_listener(on_state)
    initial = True
    try:
        while True:
            changed.clear()
            if not client.connected:
                changed.wait()
                continue
            try:
                snapshot = cluster_snapshot(client, cluster, notify)
            except ConnectionLoss, SessionExpiredError:
                continue
            if snapshot is None or changed.is_set():
                continue
            if not initial and changed.wait(min(random.uniform(0, delay), TIMEOUT_MAX)):
                continue
            publish_snapshot(target, snapshot)
            initial = False
            changed.wait()
    finally:
        client.remove_listener(on_state)


def run_client(client: KazooClient, args: argparse.Namespace) -> None:
    if args.cluster in {"", ".", ".."} or any(
        character in args.cluster for character in "/\r\n\0"
    ):
        raise ValueError("--cluster must be a valid single ZooKeeper path component")
    target: Path = args.file
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        watch_cluster(client, f"/{args.cluster}", target, args.delay)
    except KeyboardInterrupt:
        return
    except OSError as exc:
        raise ValueError(f"could not publish endpoint file {target}: {exc}") from exc
