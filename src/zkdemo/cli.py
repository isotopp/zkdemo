"""Command-line entry point for inspecting ZooKeeper."""

import argparse
import os
import sys
from pathlib import Path

from kazoo.client import KazooClient
from kazoo.exceptions import KazooException, NoNodeError

from zkdemo.children import absolute_path, list_children
from zkdemo.client import DEFAULT_DELAY, parse_delay, run_client
from zkdemo.listing import list_recursive
from zkdemo.server import configure_server_parser
from zkdemo.zookeeper import (
    DEFAULT_HOSTS,
    DEFAULT_TIMEOUT,
    ZooKeeperSetupError,
    connected_client,
)


def list_tree(client: KazooClient, args: argparse.Namespace) -> None:
    list_recursive(client, args.format)


def read_data(client: KazooClient, args: argparse.Namespace) -> None:
    try:
        data, _ = client.get(args.path)
    except NoNodeError as exc:
        raise ValueError(f"znode does not exist: {args.path}") from exc
    sys.stdout.buffer.write(data)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="zktest", description="Inspect ZooKeeper and manage service endpoints."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    configure_server_parser(commands.add_parser("server", help="register a server"))
    lslr = commands.add_parser("lslr", help="list the ZooKeeper tree")
    lslr.add_argument("--format", choices=("text", "json"), default="text")
    lslr.set_defaults(run=list_tree)
    lr = commands.add_parser("lr", help="list a znode's children")
    lr.add_argument("path", type=absolute_path)
    lr.add_argument("--format", choices=("text", "json"), default="text")
    lr.set_defaults(run=list_children)
    endpoint_client = commands.add_parser(
        "client", help="publish a cluster endpoint file"
    )
    endpoint_client.add_argument("--cluster", required=True)
    endpoint_client.add_argument("--file", required=True, type=Path)
    endpoint_client.add_argument("--delay", type=parse_delay, default=DEFAULT_DELAY)
    endpoint_client.set_defaults(run=run_client)
    cat = commands.add_parser("cat", help="read raw znode data")
    cat.add_argument("path", type=absolute_path)
    cat.set_defaults(run=read_data)
    args = parser.parse_args()

    try:
        with connected_client(
            os.environ.get("ZKTEST_HOSTS", DEFAULT_HOSTS), DEFAULT_TIMEOUT
        ) as client:
            args.run(client, args)
    except (ValueError, ZooKeeperSetupError, KazooException) as exc:
        print(f"zktest: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
