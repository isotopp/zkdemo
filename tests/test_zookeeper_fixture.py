from pathlib import Path

from conftest import running_zookeeper
from kazoo.client import KazooClient


def test_isolated_zookeeper_advertises_its_endpoint_and_cleans_up(
    tmp_path: Path,
) -> None:
    runtime = tmp_path / "zookeeper"

    with running_zookeeper(runtime) as instance:
        assert instance.process.poll() is None
        probe = KazooClient(hosts=instance.hosts)
        try:
            probe.start(timeout=5)
            configuration, _ = probe.get("/zookeeper/config")
        finally:
            probe.stop()
            probe.close()
        assert f";{instance.hosts}".encode() in configuration
        assert runtime.is_dir()

    assert instance.process.poll() is not None
    assert not runtime.exists()
