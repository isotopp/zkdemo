"""Command-line entry point for inspecting ZooKeeper."""

import argparse
import json
import os
import sys

from kazoo.client import KazooClient
from kazoo.exceptions import KazooException

from zkdemo.server import configure_server_parser
from zkdemo.zookeeper import (
    DEFAULT_HOSTS,
    DEFAULT_TIMEOUT,
    ZooKeeperSetupError,
    connected_client,
)


def list_root(client: KazooClient, _args: argparse.Namespace) -> None:
    if client.exists("/") is not None:
        print(json.dumps([{"path": "/"}]))


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="zktest", description="Inspect ZooKeeper and manage service endpoints."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    configure_server_parser(commands.add_parser("server", help="register a server"))
    lslr = commands.add_parser("lslr", help="list the ZooKeeper tree")
    lslr.add_argument("--format", choices=("json",), default="json")
    lslr.set_defaults(run=list_root)
    args = parser.parse_args()

    try:
        with connected_client(
            os.environ.get("ZKTEST_HOSTS", DEFAULT_HOSTS), DEFAULT_TIMEOUT
        ) as client:
            args.run(client, args)
    except (ValueError, ZooKeeperSetupError, KazooException) as exc:
        print(f"zktest: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
