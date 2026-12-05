import os
import subprocess
import sys
import time
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import free_ports
from ensemble_fixture import ADMIN_AUTH, CONFIG_PATH, Ensemble, Peer, running_ensemble
from kazoo.security import make_digest_acl
from relay_fixture import Relay, routed_environment, running_relay
from test_client import await_output
from test_server import wait_for_member


@contextmanager
def command(
    mode: str, directory: Path, environment: dict[str, str]
) -> Generator[subprocess.Popen[bytes]]:
    args = [Path(sys.executable).with_name("zktest"), mode]
    if mode == "server":
        args += ["--endpoint", "127.0.0.1:3306"]
    clean = {
        key: value for key, value in os.environ.items() if not key.startswith("ZKTEST_")
    }
    with subprocess.Popen(
        args,
        cwd=directory,
        env=clean | environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()


def observe_pools(directory: Path) -> Path:
    trace = directory / "endpoint-pools"
    with (directory / "sitecustomize.py").open("a", encoding="utf-8") as hook:
        hook.write(
            "\nfrom kazoo.client import KazooClient\n"
            "_set_hosts = KazooClient.set_hosts\n"
            "def record_hosts(client, hosts, *args, **kwargs):\n"
            "    _set_hosts(client, hosts, *args, **kwargs)\n"
            f"    with open({str(trace)!r}, 'a', encoding='utf-8') as output:\n"
            "        output.write(hosts + '\\n')\n"
            "KazooClient.set_hosts = record_hosts\n"
        )
    return trace


def wait_for(
    predicate: Callable[[], bool], description: str, seconds: float = 6
) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    pytest.fail(description)


def expect_pool(trace: Path, peers: tuple[Peer, Peer]) -> None:
    expected = {peer.hosts for peer in peers}
    wait_for(
        lambda: (
            trace.is_file()
            and any(
                set(line.split(",")) == expected
                for line in trace.read_text().splitlines()
            )
        ),
        f"did not apply the complete advertised pool {expected}",
    )


def reconfigure(ensemble: Ensemble, peers: tuple[Peer, Peer]) -> None:
    membership = ",".join(f"server.{peer.member_spec}" for peer in peers)
    data, _ = ensemble.admin.reconfig(None, None, membership)
    assert all(f";{peer.hosts}".encode() in data for peer in peers)
    ensemble.admin.set_hosts(",".join(peer.hosts for peer in peers))


@pytest.mark.parametrize("mode", ["client", "server"])
def test_foreground_command_follows_successive_reconfigurations(
    tmp_path: Path, mode: str
) -> None:
    with running_ensemble(tmp_path / "ensemble") as ensemble, ExitStack() as stack:
        first = (ensemble.participant, ensemble.observer)
        new_ports = iter(free_ports(0, 0, 0, 0))
        second = (
            replace(first[0], client_port=next(new_ports)),
            replace(first[1], client_port=next(new_ports)),
        )
        third = (
            replace(first[0], client_port=next(new_ports)),
            replace(first[1], client_port=next(new_ports)),
        )
        relays: dict[int, Relay] = {
            peer.client_port: stack.enter_context(running_relay(peer.client_port))
            for peer in (*first, *second, *third)
        }

        def relay(peer: Peer) -> Relay:
            return relays[peer.client_port]

        cli = tmp_path / "cli"
        cli.mkdir()
        environment = routed_environment(cli, relays)
        trace = observe_pools(cli)
        target = cli / "endpoints"
        dotenv = cli / ".env"
        config = (
            f"ZKTEST_HOSTS='{first[0].hosts}'\n"
            "ZKTEST_CLUSTER=members\nZKTEST_NODE_NAME=sample\n"
            f"ZKTEST_FILE='{target}'\nZKTEST_DELAY=0\n"
        ).encode()
        dotenv.write_bytes(config)
        zk = ensemble.admin
        member = "/members/sample"
        if mode == "client":
            zk.create(member, b"initial", makepath=True)

        with command(mode, cli, environment) as process:
            if mode == "client":
                await_output(process, target, b"initial # sample\n")
            else:
                wait_for_member(zk, process, member)
            expect_pool(trace, first)
            owner = zk.get(member)[1].ephemeralOwner

            relay(first[0]).disconnect()
            assert relay(first[1]).connected.wait(6), (
                "did not use the initial alternate"
            )
            if mode == "client":
                zk.set(member, b"alternate")
                await_output(process, target, b"alternate # sample\n")

            for generation, (previous, current) in enumerate(
                ((first, second), (second, third)),
                start=1,
            ):
                relay(current[0]).disconnect()
                expire = mode == "server" and generation == 2
                if expire:
                    relay(current[1]).disconnect()
                reconfigure(ensemble, current)
                expect_pool(trace, current)
                relay(previous[1]).disconnect()

                if expire:
                    wait_for(
                        lambda: zk.exists(member) is None,
                        "the disconnected session did not expire",
                        18,
                    )
                    relay(current[1]).resume()
                assert relay(current[1]).connected.wait(20), (
                    "did not use newly advertised port"
                )
                if mode == "client":
                    endpoint = f"updated-{generation}".encode()
                    zk.set(member, endpoint)
                    await_output(process, target, endpoint + b" # sample\n")
                else:
                    wait_for_member(zk, process, member)
                    value, stat = zk.get(member)
                    assert value == b"127.0.0.1:3306"
                    assert stat.ephemeralOwner != 0
                    assert (stat.ephemeralOwner != owner) is expire
                assert process.poll() is None
                assert dotenv.read_bytes() == config


def test_failed_refresh_retries_without_reconnecting(tmp_path: Path) -> None:
    trace = observe_pools(tmp_path)
    failures = tmp_path / "failed-reads"
    states = tmp_path / "session-states"
    refresh_started = tmp_path / "refresh-started"
    refresh_allowed = tmp_path / "refresh-allowed"
    with (tmp_path / "sitecustomize.py").open("a", encoding="utf-8") as hook:
        hook.write(
            f"\nCONFIG_NODE = {CONFIG_PATH!r}\nFAILURES = {str(failures)!r}\n"
            f"STATES = {str(states)!r}\n"
            f"REFRESH_STARTED = {str(refresh_started)!r}\n"
            f"REFRESH_ALLOWED = {str(refresh_allowed)!r}\n"
            """
from pathlib import Path
from time import monotonic, sleep

from kazoo.exceptions import NoAuthError


def append(path, value):
    with open(path, 'a', encoding='utf-8') as output:
        output.write(str(value) + '\\n')


real_get = KazooClient.get
config_reads = 0


def observe_get(self, path, *args, **kwargs):
    global config_reads
    if path == CONFIG_NODE:
        config_reads += 1
        if config_reads == 2:
            Path(REFRESH_STARTED).touch()
            deadline = monotonic() + 10
            while not Path(REFRESH_ALLOWED).exists():
                if monotonic() >= deadline:
                    raise RuntimeError('test did not release configuration read')
                sleep(0.01)
    try:
        return real_get(self, path, *args, **kwargs)
    except NoAuthError:
        if path == CONFIG_NODE:
            append(FAILURES, monotonic())
        raise


real_start = KazooClient.start


def observe_start(self, *args, **kwargs):
    self.add_listener(lambda state: append(STATES, state))
    return real_start(self, *args, **kwargs)


KazooClient.get = observe_get
KazooClient.start = observe_start
"""
        )
    with running_ensemble(tmp_path / "ensemble") as ensemble:
        participant, observer = ensemble.participant, ensemble.observer
        updated = replace(observer, client_port=free_ports(0)[0])
        environment = {
            "PYTHONPATH": str(tmp_path),
            "ZKTEST_HOSTS": participant.hosts,
            "ZKTEST_CLUSTER": "refresh-retry",
            "ZKTEST_NODE_NAME": "member",
        }
        admin = ensemble.admin
        member = "/refresh-retry/member"
        with command("server", tmp_path, environment) as process:
            wait_for_member(admin, process, member)
            expect_pool(trace, (participant, observer))
            original_owner = admin.get(member)[1].ephemeralOwner
            original_pools = trace.read_text().splitlines()
            acl, _ = admin.get_acls(CONFIG_PATH)
            user, password = ADMIN_AUTH[1].split(":")
            reconfigure(ensemble, (participant, updated))
            wait_for(refresh_started.exists, "the config watch did not fire")
            # Revoke access after delivery of the original one-shot watch.
            admin.set_acls(CONFIG_PATH, [make_digest_acl(user, password, all=True)])
            refresh_allowed.touch()
            try:
                wait_for(
                    lambda: (
                        failures.exists()
                        and len(failures.read_text().splitlines()) >= 3
                    ),
                    "configuration refresh did not retry the denied read",
                )
                first, second, third, *_ = map(float, failures.read_text().splitlines())
                assert min(second - first, third - second) >= 0.05
                assert trace.read_text().splitlines() == original_pools
            finally:
                admin.set_acls(CONFIG_PATH, acl)

            expect_pool(trace, (participant, updated))
            assert states.read_text().splitlines() == ["CONNECTED"]
            assert admin.get(member)[1].ephemeralOwner == original_owner
            process.terminate()
            _, stderr = process.communicate(timeout=5)
            assert stderr.count(b"configuration refresh") == 1
