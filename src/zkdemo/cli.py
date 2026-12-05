"""Command-line entry point for inspecting ZooKeeper."""

import argparse
import sys

from kazoo.client import KazooClient
from kazoo.exceptions import KazooException, NoNodeError

from zkdemo.children import absolute_path, list_children
from zkdemo.client import run_client
from zkdemo.configuration import (
    CLUSTER,
    DELAY,
    HOSTS,
    NODE_NAME,
    OUTPUT_FILE,
    TIMEOUT,
    ConfigurationError,
    load_configuration,
)
from zkdemo.listing import list_recursive
from zkdemo.server import configure_server_parser
from zkdemo.zookeeper import (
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
    sys.stdout.buffer.write(data or b"")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="zktest", description="Inspect ZooKeeper and manage service endpoints."
    )
    parser.add_argument("--hosts", help="ZooKeeper bootstrap endpoints")
    parser.add_argument("--timeout", help="ZooKeeper connection timeout in seconds")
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
    endpoint_client.add_argument("--cluster", help="cluster name")
    endpoint_client.add_argument("--file", help="endpoint output file")
    endpoint_client.add_argument("--delay", help="maximum update delay in seconds")
    endpoint_client.set_defaults(run=run_client)
    cat = commands.add_parser("cat", help="read raw znode data")
    cat.add_argument("path", type=absolute_path)
    cat.set_defaults(run=read_data)
    args = parser.parse_args()

    try:
        config = load_configuration()
        hosts = config.resolve(HOSTS, args.hosts)
        timeout = config.resolve(TIMEOUT, args.timeout)
        if args.command in {"server", "client"}:
            args.cluster = config.resolve(CLUSTER, args.cluster)
        if args.command == "server":
            args.name = config.resolve(NODE_NAME, args.name)
        if args.command == "client":
            args.file = config.resolve(OUTPUT_FILE, args.file)
            args.delay = config.resolve(DELAY, args.delay)
    except ConfigurationError as exc:
        parser.error(str(exc))

    try:
        with connected_client(
            hosts, timeout, follow_config=args.command in {"server", "client"}
        ) as client:
            args.run(client, args)
    except (ValueError, ZooKeeperSetupError, KazooException) as exc:
        print(f"zktest: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
