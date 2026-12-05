"""Publish a cluster membership snapshot to a local endpoint file."""

import argparse
import os
import random
from collections.abc import Callable
from pathlib import Path
from threading import TIMEOUT_MAX, Event

from kazoo.client import KazooClient
from kazoo.exceptions import ConnectionLoss, NoNodeError, SessionExpiredError
from kazoo.protocol.states import WatchedEvent


def cluster_snapshot(
    client: KazooClient,
    cluster: str,
    watch: Callable[[WatchedEvent], None],
    cluster_czxid: int | None,
) -> tuple[int, bytes] | None:
    try:
        children, stat = client.get_children(cluster, watch=watch, include_data=True)
    except NoNodeError:
        raise ValueError(f"cluster {cluster!r} does not exist") from None

    if cluster_czxid is not None and stat.czxid != cluster_czxid:
        raise ValueError(f"cluster {cluster!r} was deleted and replaced")

    lines = []
    for name in sorted(children):
        member = f"{cluster}/{name}"
        try:
            endpoint, _ = client.get(member, watch=watch)
        except NoNodeError:
            # The membership changed after the child list was read.
            return None
        endpoint = endpoint or b""
        if b"\n" in endpoint or b"\0" in endpoint:
            raise ValueError(f"member {member!r} contains LF or NUL in its endpoint")
        lines.append(endpoint + b" # " + name.encode("utf-8") + b"\n")
    return stat.czxid, b"".join(lines)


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
    cluster_czxid = None
    try:
        while True:
            changed.clear()
            if not client.connected:
                changed.wait()
                continue
            try:
                snapshot = cluster_snapshot(client, cluster, notify, cluster_czxid)
                if snapshot is None or changed.is_set():
                    continue
                if cluster_czxid is not None and changed.wait(
                    min(random.uniform(0, delay), TIMEOUT_MAX)
                ):
                    continue
                parent = client.exists(cluster)
            except ConnectionLoss, SessionExpiredError:
                continue
            if parent is None:
                raise ValueError(f"cluster {cluster!r} does not exist")
            snapshot_czxid, output = snapshot
            if parent.czxid != snapshot_czxid:
                raise ValueError(f"cluster {cluster!r} was deleted and replaced")
            if changed.is_set():
                continue
            publish_snapshot(target, output)
            cluster_czxid = snapshot_czxid
            changed.wait()
    finally:
        client.remove_listener(on_state)


def run_client(client: KazooClient, args: argparse.Namespace) -> None:
    target: Path = args.file
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        watch_cluster(client, f"/{args.cluster}", target, args.delay)
    except KeyboardInterrupt:
        return
    except OSError as exc:
        raise ValueError(f"could not publish endpoint file {target}: {exc}") from exc
