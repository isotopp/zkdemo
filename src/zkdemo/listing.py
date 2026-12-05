"""Read and render ZooKeeper znode listings."""

import json
from collections.abc import Iterator
from typing import TypedDict

from kazoo.client import KazooClient
from kazoo.exceptions import NoNodeError
from kazoo.protocol.states import ZnodeStat
from rich.cells import cell_len
from rich.console import Console
from rich.table import Table
from rich.text import Text


class TreeNode(TypedDict):
    path: str
    stat: dict[str, int]


def _tree(client: KazooClient) -> Iterator[TreeNode]:
    pending = ["/"]
    while pending:
        path = pending.pop()
        try:
            children, stat = client.get_children(path, include_data=True)
        except NoNodeError:
            continue
        yield {"path": path, "stat": stat._asdict()}
        pending.extend(
            f"{path.rstrip('/')}/{name}" for name in sorted(children, reverse=True)
        )


def list_recursive(client: KazooClient, output_format: str) -> None:
    nodes = list(_tree(client))
    if output_format == "json":
        print(json.dumps(nodes))
        return

    headings = ["Path", *ZnodeStat._fields]
    table = Table(*headings)
    widths = [cell_len(heading) for heading in headings]
    for node in nodes:
        row = [node["path"], *(str(node["stat"][key]) for key in ZnodeStat._fields)]
        table.add_row(*(Text(value, no_wrap=True) for value in row))
        widths = [
            max(width, cell_len(value))
            for width, value in zip(widths, row, strict=True)
        ]
    # Rich's default box uses two padding cells and one separator per column.
    width = sum(widths) + 3 * len(headings) + 1
    Console(color_system=None, width=width).print(table)
