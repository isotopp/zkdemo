"""Command-line entry point for inspecting ZooKeeper."""

import argparse
import os
import sys

from kazoo.client import KazooClient
from kazoo.exceptions import KazooException

from zkdemo.listing import list_recursive
from zkdemo.zookeeper import (
    DEFAULT_HOSTS,
    DEFAULT_TIMEOUT,
    ZooKeeperSetupError,
    connected_client,
)


def list_tree(client: KazooClient, args: argparse.Namespace) -> None:
    list_recursive(client, args.format)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="zktest", description="Inspect ZooKeeper and manage service endpoints."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    lslr = commands.add_parser("lslr", help="list the ZooKeeper tree")
    lslr.add_argument("--format", choices=("text", "json"), default="text")
    lslr.set_defaults(run=list_tree)
    args = parser.parse_args()

    try:
        with connected_client(
            os.environ.get("ZKTEST_HOSTS", DEFAULT_HOSTS), DEFAULT_TIMEOUT
        ) as client:
            args.run(client, args)
    except (ValueError, ZooKeeperSetupError, KazooException) as exc:
        print(f"zktest: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
