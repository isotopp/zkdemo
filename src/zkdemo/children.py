"""List the immediate children of an absolute znode path."""

import argparse
import json

from kazoo.client import KazooClient
from kazoo.exceptions import NoNodeError
from rich.console import Console
from rich.table import Table
from rich.text import Text


def absolute_path(path: str) -> str:
    if not path.startswith("/"):
        raise argparse.ArgumentTypeError("znode path must be absolute")
    if path != "/" and any(part in {"", ".", ".."} for part in path[1:].split("/")):
        raise argparse.ArgumentTypeError("znode path must be canonical")
    return path


def list_children(client: KazooClient, args: argparse.Namespace) -> None:
    try:
        children = sorted(client.get_children(args.path))
    except NoNodeError as exc:
        raise ValueError(f"znode does not exist: {args.path}") from exc
    if args.format == "json":
        print(json.dumps({"path": args.path, "children": children}))
        return

    table = Table()
    table.add_column("Child")
    for child in children:
        table.add_row(Text(child))
    console = Console(color_system=None)
    console.print(Text(args.path), soft_wrap=True)
    console.print(table)
