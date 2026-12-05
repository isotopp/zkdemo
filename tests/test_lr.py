import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from kazoo.client import KazooClient


@pytest.fixture
def tree(zookeeper_hosts: str) -> Iterator[str]:
    client = KazooClient(hosts=zookeeper_hosts)
    client.start(timeout=5)
    try:
        for path in ("/lr/z", "/lr/a/nested", "/lr-unrelated"):
            client.ensure_path(path)
        yield zookeeper_hosts
    finally:
        client.delete("/lr", recursive=True)
        client.delete("/lr-unrelated", recursive=True)
        client.stop()
        client.close()


def list_children(hosts: str, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [Path(sys.executable).with_name("zktest"), "lr", *args],
        env=os.environ | {"ZKTEST_HOSTS": hosts},
        capture_output=True,
        timeout=15,
    )


def test_lists_only_sorted_immediate_children(tree: str) -> None:
    result = list_children(tree, "/lr", "--format", "json")
    assert result.returncode == 0, result.stderr
    assert result.stderr == b""
    assert json.loads(result.stdout) == {"path": "/lr", "children": ["a", "z"]}

    result = list_children(tree, "/lr/z", "--format", "json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"path": "/lr/z", "children": []}


def test_color_free_table_identifies_empty_parent(tree: str) -> None:
    result = list_children(tree, "/lr/z")
    assert result.returncode == 0, result.stderr
    assert result.stderr == b""
    assert b"\x1b" not in result.stdout
    assert b"Child" in result.stdout
    assert b"/lr/z" in result.stdout

    result = list_children(tree, "/lr")
    assert result.returncode == 0, result.stderr
    rows = result.stdout.decode().splitlines()
    assert any("Child" in row for row in rows)
    assert [row.strip("│ ") for row in rows if row.startswith("│")] == ["a", "z"]


@pytest.mark.parametrize(
    ("path", "diagnostic"),
    [("lr", b"absolute"), ("/lr/missing", b"znode does not exist")],
)
def test_invalid_or_missing_path_has_a_distinct_diagnostic(
    tree: str, path: str, diagnostic: bytes
) -> None:
    result = list_children(tree, path)
    assert result.returncode != 0
    assert diagnostic in result.stderr
    assert result.stdout == b""


def test_text_preserves_the_full_path_to_a_childless_parent(
    zookeeper_hosts: str,
) -> None:
    client = KazooClient(hosts=zookeeper_hosts)
    client.start(timeout=5)
    try:
        path = client.create("/long-parent-" + "segment-" * 12 + "end", ephemeral=True)
        result = list_children(zookeeper_hosts, path)
        assert result.returncode == 0, result.stderr
        assert path.encode() in result.stdout.splitlines()
        assert b"Child" in result.stdout
    finally:
        client.stop()
        client.close()
