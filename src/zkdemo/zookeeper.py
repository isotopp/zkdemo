"""Connect to ZooKeeper and discover its advertised client endpoints."""

import logging
import re
from collections.abc import Callable, Generator
from contextlib import contextmanager
from ipaddress import ip_address
from threading import TIMEOUT_MAX, Event, Thread

from kazoo.client import KazooClient
from kazoo.exceptions import KazooException
from kazoo.handlers.threading import KazooTimeoutError
from kazoo.protocol.states import KazooState, WatchedEvent

from zkdemo.endpoints import (
    HOST,
    parse_endpoint,
    parse_host,
    parse_host_list,
    parse_port,
)

DEFAULT_HOSTS = "127.0.0.1:2181"
DEFAULT_TIMEOUT = 10.0
CONFIG_PATH = "/zookeeper/config"
logger = logging.getLogger(__name__)


class ZooKeeperSetupError(Exception):
    """The connection or initial discovery failed before a command could run."""


def _server_endpoint(server: str) -> str:
    quorum, separator, advertised = server.partition(";")
    plain, _, secure = advertised.partition(";")
    if not separator or not plain:
        raise ValueError("missing plaintext client endpoint")
    if secure and ":" in secure:
        parse_endpoint(secure)
    elif secure:
        parse_port(secure)

    quorum_hosts = []
    roles = set()
    for address in quorum.split("|"):
        part = re.fullmatch(rf"({HOST}):([0-9]+):([0-9]+)(?::([^:]+))?", address)
        if part is None:
            raise ValueError(f"invalid quorum address {address!r}")
        quorum_hosts.append(parse_host(part[1]))
        if parse_port(part[2]) == parse_port(part[3]):
            raise ValueError("quorum and election ports must differ")
        if part[4] is not None:
            roles.add(part[4].lower())
    if len(roles) > 1 or roles.difference({"participant", "observer"}):
        raise ValueError(f"invalid quorum roles {sorted(roles)!r}")

    if ":" in plain:
        host, port = parse_endpoint(plain)
        if not _is_wildcard(host):
            return f"{host}:{port}"
    else:
        port = parse_port(plain)
    for host in quorum_hosts:
        if not _is_wildcard(host):
            return f"{host}:{port}"
    raise ValueError("missing usable client hostname")


def _is_wildcard(host: str) -> bool:
    try:
        return ip_address(host.strip("[]")).is_unspecified
    except ValueError:
        return False


def _advertised_hosts(data: bytes | None) -> list[str]:
    if not data:
        raise ValueError("no advertised client endpoints")
    endpoints: dict[int, str] = {}
    group_members: set[int] = set()
    weighted_servers: set[int] = set()
    for line in data.decode("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if key == "version" and re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]+", value):
            continue
        if re.fullmatch(r"group\.[0-9]+", key) and re.fullmatch(
            r"[0-9]+(?::[0-9]+)*", value
        ):
            group_members.update(map(int, value.split(":")))
            continue
        weight = re.fullmatch(r"weight\.([0-9]+)", key)
        if weight is not None and re.fullmatch(r"[0-9]+", value):
            weighted_servers.add(int(weight[1]))
            continue
        match = re.fullmatch(r"server\.([0-9]+)", key)
        if match is None:
            raise ValueError(f"invalid ensemble configuration line {line!r}")
        member = int(match[1])
        if member in endpoints:
            raise ValueError(f"duplicate server ID in {key}")
        try:
            endpoints[member] = _server_endpoint(value)
        except ValueError as exc:
            raise ValueError(f"{key}: {exc}") from exc
    if not endpoints:
        raise ValueError("no advertised client endpoints")
    for field, referenced in (("group", group_members), ("weight", weighted_servers)):
        if missing := referenced.difference(endpoints):
            ids = ", ".join(map(str, sorted(missing)))
            raise ValueError(f"{field} references missing server IDs: {ids}")
    return list(endpoints.values())


def discover_ensemble(
    client: KazooClient, *, watch: Callable[[WatchedEvent], None] | None = None
) -> None:
    client.sync(CONFIG_PATH)
    data, _ = client.get(CONFIG_PATH, watch=watch)
    client.set_hosts(",".join(_advertised_hosts(data)))


def _refresh_ensemble(
    client: KazooClient,
    watch: Callable[[WatchedEvent], None],
    changed: Event,
    stopped: Event,
) -> None:
    retry_delay = 0.0
    while True:
        changed.wait()
        changed.clear()
        if stopped.is_set():
            return
        if not client.connected:
            continue
        try:
            discover_ensemble(client, watch=watch)
        except (KazooException, KazooTimeoutError, ValueError) as exc:
            if stopped.is_set():
                return
            if not client.connected:
                # The next CONNECTED notification triggers a synchronized read.
                continue
            # A malformed reply already installed the watch. A read failure
            # may have consumed the old watch without registering its replacement.
            needs_retry = not isinstance(exc, ValueError)
            if not retry_delay or not needs_retry:
                logger.warning(
                    "ZooKeeper configuration refresh at %s failed: %s",
                    CONFIG_PATH,
                    str(exc) or type(exc).__name__,
                )
            if needs_retry:
                retry_delay = min(max(0.25, 2 * retry_delay), 5.0)
                if stopped.wait(retry_delay):
                    return
                changed.set()
                continue
        retry_delay = 0.0


@contextmanager
def connected_client(
    hosts: str, timeout: float, *, follow_config: bool = False
) -> Generator[KazooClient]:
    bootstrap = ",".join(parse_host_list(hosts))
    client = KazooClient(hosts=bootstrap)
    changed = Event()
    stopped = Event()
    worker = None

    def on_config_change(_event: WatchedEvent) -> None:
        changed.set()

    def on_session_state(state: str) -> None:
        if state == KazooState.CONNECTED:
            changed.set()

    if follow_config:
        client.add_listener(on_session_state)
    try:
        try:
            client.start(timeout=min(timeout, TIMEOUT_MAX))
        except (KazooException, KazooTimeoutError) as exc:
            raise ZooKeeperSetupError(
                f"could not connect to ZooKeeper at {hosts}"
            ) from exc
        try:
            changed.clear()
            discover_ensemble(client, watch=on_config_change if follow_config else None)
        except (KazooException, KazooTimeoutError, ValueError) as exc:
            detail = str(exc) or type(exc).__name__
            raise ZooKeeperSetupError(
                f"ZooKeeper configuration at {CONFIG_PATH} could not be discovered "
                f"(requires ZooKeeper 3.5+ with advertised client endpoints): {detail}"
            ) from exc
        if follow_config:
            worker = Thread(
                target=_refresh_ensemble,
                args=(client, on_config_change, changed, stopped),
                name="zookeeper-configuration",
            )
            worker.start()
        yield client
    finally:
        if follow_config:
            client.remove_listener(on_session_state)
            stopped.set()
            changed.set()
        try:
            client.stop()
        finally:
            if worker is not None:
                worker.join()
            client.close()
