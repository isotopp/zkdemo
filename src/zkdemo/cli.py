"""Command-line entry point for inspecting ZooKeeper."""

import argparse
import json
import os
import sys
from pathlib import Path

from kazoo.client import KazooClient
from kazoo.exceptions import KazooException

from zkdemo.children import absolute_path, list_children
from zkdemo.client import run_client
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
    lr = commands.add_parser("lr", help="list a znode's children")
    lr.add_argument("path", type=absolute_path)
    lr.add_argument("--format", choices=("text", "json"), default="text")
    lr.set_defaults(run=list_children)
    endpoint_client = commands.add_parser(
        "client", help="publish a cluster endpoint file"
    )
    endpoint_client.add_argument("--cluster", required=True)
    endpoint_client.add_argument("--file", required=True, type=Path)
    endpoint_client.set_defaults(run=run_client)
    args = parser.parse_args()

    try:
        with connected_client(
            os.environ.get("ZKTEST_HOSTS", DEFAULT_HOSTS), DEFAULT_TIMEOUT
        ) as client:
            args.run(client, args)
    except (ValueError, ZooKeeperSetupError, KazooException) as exc:
        print(f"zktest: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
