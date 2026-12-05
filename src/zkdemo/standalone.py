"""Manage the repository's standalone ZooKeeper instance."""

import argparse
import fcntl
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from typing import cast

from kazoo.exceptions import KazooException

from zkdemo.configuration import HOSTS, TIMEOUT, load_configuration
from zkdemo.endpoints import parse_endpoint
from zkdemo.zookeeper import CONFIG_PATH, ZooKeeperSetupError, connected_client

SocketAddress = tuple[str, int] | tuple[str, int, int, int]
QUORUM_MAIN = "org.apache.zookeeper.server.quorum.QuorumPeerMain"


def _local_address(hosts: str) -> tuple[socket.AddressFamily, SocketAddress]:
    if "," in hosts:
        raise ValueError("ZKTEST_HOSTS must name a single local endpoint")
    host, port = parse_endpoint(hosts)
    try:
        candidates = socket.getaddrinfo(host.strip("[]"), port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"ZKTEST_HOSTS must name a local endpoint: {hosts}") from exc
    for family, _, _, _, address in sorted(candidates, key=lambda item: item[0]):
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        address = cast(SocketAddress, address)
        ip = ip_address(address[0])
        if ip.is_unspecified:
            continue
        with socket.socket(family) as probe:
            try:
                probe.bind((str(ip), 0, *address[2:]))
            except OSError:
                continue
        return family, address
    raise ValueError(f"ZKTEST_HOSTS must name a local endpoint: {hosts}")


def _server_executable() -> str:
    if home := os.environ.get("ZOOKEEPER_HOME"):
        executable = Path(home) / "bin" / "zkServer.sh"
        if executable.is_file() and os.access(executable, os.X_OK):
            return str(executable)
        raise ValueError("ZOOKEEPER_HOME must contain an executable bin/zkServer.sh")
    if executable := shutil.which("zkServer") or shutil.which("zkServer.sh"):
        return executable
    raise ValueError("ZooKeeper launcher not found; set ZOOKEEPER_HOME or PATH")


def _quorum_ports() -> tuple[int, int]:
    with ExitStack() as stack:
        first, second = (stack.enter_context(socket.socket()) for _ in range(2))
        for probe in (first, second):
            probe.bind(("127.0.0.1", 0))
        return first.getsockname()[1], second.getsockname()[1]


@dataclass(frozen=True)
class Instance:
    directory: Path
    endpoint: str

    @property
    def configuration(self) -> Path:
        return self.directory / "zoo.cfg"

    @property
    def pid_file(self) -> Path:
        return self.directory / "zookeeper.pid"

    def initialize(self) -> None:
        if self.configuration.exists():
            return
        data = self.directory / "data"
        data.mkdir(exist_ok=True)
        (data / "myid").write_text("1\n", encoding="utf-8")
        quorum, election = _quorum_ports()
        dynamic = self.directory / "zoo.cfg.dynamic"
        dynamic.write_text(
            f"server.1=127.0.0.1:{quorum}:{election}:participant;{self.endpoint}\n",
            encoding="utf-8",
        )
        pending = self.configuration.with_suffix(".cfg.tmp")
        try:
            pending.write_text(
                "tickTime=1000\ninitLimit=10\nsyncLimit=5\n"
                "standaloneEnabled=false\nadmin.enableServer=false\n"
                f"dataDir={data}\ndynamicConfigFile={dynamic}\n",
                encoding="utf-8",
            )
            pending.replace(self.configuration)
        finally:
            pending.unlink(missing_ok=True)

    def owns_process(self, pid: int) -> bool:
        if sys.platform == "linux":
            try:
                command_line = Path(f"/proc/{pid}/cmdline").read_bytes()
            except FileNotFoundError:
                return False
            arguments = command_line.rstrip(b"\0").split(b"\0")
            return arguments[-2:] == [
                os.fsencode(QUORUM_MAIN),
                os.fsencode(self.configuration),
            ]
        result = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "state=", "-o", "command="],
            check=False,
            capture_output=True,
            text=True,
        )
        state, _, command = result.stdout.strip().partition(" ")
        return (
            result.returncode == 0
            and not state.startswith("Z")
            and command.strip().endswith(f" {QUORUM_MAIN} {self.configuration}")
        )

    def active_pid(self) -> int | None:
        try:
            pid = int(self.pid_file.read_text(encoding="ascii"))
        except FileNotFoundError, ValueError:
            return None
        return pid if pid > 1 and self.owns_process(pid) else None

    def check_ready(self, timeout: float) -> None:
        dynamic = self.directory / "zoo.cfg.dynamic"
        member = dynamic.read_text(encoding="utf-8").partition(";")[0]
        with connected_client(self.endpoint, timeout) as client:
            configuration, _ = client.get(CONFIG_PATH)
            for record in (configuration or b"").decode("utf-8").splitlines():
                node, _, endpoint = record.partition(";")
                if node == member and parse_endpoint(endpoint) == parse_endpoint(
                    self.endpoint
                ):
                    return
            raise ZooKeeperSetupError(
                f"ZooKeeper at {self.endpoint} did not advertise the managed instance"
            )

    def start(
        self, family: socket.AddressFamily, address: SocketAddress, timeout: float
    ) -> None:
        if self.active_pid() is not None:
            self.check_ready(timeout)
            return
        with socket.socket(family) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(address)
            except OSError as exc:
                raise ValueError(
                    f"cannot start ZooKeeper at {self.endpoint}: {exc.strerror}"
                ) from exc
        executable = _server_executable()
        self.initialize()
        log = self.directory / "console.log"
        environment = os.environ | {
            "ZOOCFGDIR": str(self.directory),
            "ZOOCFG": self.configuration.name,
            "ZOO_LOG_DIR": str(self.directory),
            "ZOO_NOEXEC": "",
            "JMXDISABLE": "true",
            "SERVER_JVMFLAGS": (
                "-Dzookeeper.nio.numSelectorThreads=1 "
                "-Dzookeeper.nio.numWorkerThreads=4"
            ),
        }
        with log.open("ab") as output:
            process = subprocess.Popen(
                [executable, "start-foreground"],
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        try:
            self.pid_file.write_text(str(process.pid), encoding="ascii")
            self.check_ready(timeout)
            if process.poll() is not None or not self.owns_process(process.pid):
                raise ZooKeeperSetupError("the managed ZooKeeper process exited")
        except BaseException:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            self.pid_file.unlink(missing_ok=True)
            print(f"ZooKeeper log available at {log}", file=sys.stderr)
            raise

    def stop(self) -> None:
        if (pid := self.active_pid()) is not None:
            with suppress(ProcessLookupError):
                os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic() + 10
            while self.owns_process(pid):
                if time.monotonic() >= deadline:
                    raise ValueError(
                        f"managed ZooKeeper at {self.endpoint} did not stop"
                    )
                time.sleep(0.05)
        self.pid_file.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop"))
    args = parser.parse_args()
    try:
        configuration = load_configuration()
        hosts = configuration.resolve(HOSTS)
        family, address = _local_address(hosts)
        ip = ip_address(address[0])
        port = address[1]
        host = f"[{ip}]" if ip.version == 6 else str(ip)
        endpoint = f"{host}:{port}"
        root = Path(os.environ["ZKDEMO_RUNTIME_DIR"]).resolve()
        instance = Instance(
            root / f"{ip.compressed.replace(':', '_')}-{port}", endpoint
        )
        if args.action == "stop" and not instance.directory.exists():
            return
        instance.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (instance.directory / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.action == "start":
                instance.start(family, address, configuration.resolve(TIMEOUT))
            else:
                instance.stop()
    except (OSError, ValueError, ZooKeeperSetupError, KazooException) as exc:
        detail = str(exc) or type(exc).__name__
        print(f"{args.action}-zookeeper: {detail}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
