"""Publish a server's endpoint for the lifetime of its ZooKeeper session."""

import argparse
import os
import signal
from threading import Event
from types import FrameType

from kazoo.client import KazooClient
from kazoo.exceptions import NodeExistsError

from zkdemo.paths import path_component


def _path_argument(value: str) -> str:
    try:
        return path_component(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _endpoint_argument(value: str) -> bytes:
    data = os.fsencode(value)
    if b"\n" in data or b"\0" in data:
        raise argparse.ArgumentTypeError("endpoint data must not contain LF or NUL")
    return data


def configure_server_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cluster", required=True, type=_path_argument, help="cluster name"
    )
    parser.add_argument(
        "--name", required=True, type=_path_argument, help="member name"
    )
    parser.add_argument(
        "--endpoint",
        required=True,
        type=_endpoint_argument,
        help="opaque endpoint data",
    )
    parser.set_defaults(run=serve)


def _interrupt(_signum: int, _frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def serve(client: KazooClient, args: argparse.Namespace) -> None:
    cluster = f"/{args.cluster}"
    member = f"{cluster}/{args.name}"
    previous = signal.signal(signal.SIGTERM, _interrupt)
    try:
        try:
            client.create(cluster)
        except NodeExistsError as exc:
            parent = client.exists(cluster)
            if parent is None or parent.ephemeralOwner != 0:
                raise ValueError(
                    f"cluster {cluster} must be a persistent znode"
                ) from exc
        try:
            client.create(member, args.endpoint, ephemeral=True)
        except NodeExistsError as exc:
            raise ValueError(f"server member {member} already exists") from exc
        Event().wait()
    except KeyboardInterrupt:
        return
    finally:
        signal.signal(signal.SIGTERM, previous)
