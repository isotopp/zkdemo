"""Configuration behavior through installed zktest commands."""

import os
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import free_ports
from kazoo.client import KazooClient
from test_client import await_output, boundary_hook
from test_server import wait_for_member


@dataclass(frozen=True)
class Workspace:
    cwd: Path
    home: Path

    @property
    def dotenv(self) -> Path:
        return self.cwd / ".env"

    @property
    def home_config(self) -> Path:
        return self.home / ".zktest.ini"

    def command(self, *args: str) -> list[str]:
        return [str(Path(sys.executable).with_name("zktest")), *args]

    def environment(self, overrides: dict[str, str] | None = None) -> dict[str, str]:
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("ZKTEST_")
        }
        return environment | {"HOME": str(self.home)} | (overrides or {})

    def run(
        self, *args: str, overrides: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            self.command(*args),
            env=self.environment(overrides),
            cwd=self.cwd,
            capture_output=True,
            timeout=10,
        )

    @contextmanager
    def foreground(
        self, *args: str, overrides: dict[str, str] | None = None
    ) -> Generator[subprocess.Popen[bytes]]:
        with subprocess.Popen(
            self.command(*args),
            env=self.environment(overrides),
            cwd=self.cwd,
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


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    home = tmp_path / "home"
    cwd = tmp_path / "cwd"
    home.mkdir()
    cwd.mkdir()
    return Workspace(cwd, home)


def test_uses_cwd_dotenv_before_home_defaults(
    workspace: Workspace, zookeeper_hosts: str
) -> None:
    workspace.dotenv.write_text(
        f"# Local override\n\nZKTEST_HOSTS='{zookeeper_hosts}' # quoted address\n",
        encoding="utf-8",
    )
    workspace.home_config.write_text(
        '# Home defaults\n\nZKTEST_HOSTS="host-without-port"\n', encoding="utf-8"
    )
    client = KazooClient(hosts=zookeeper_hosts)
    try:
        client.start(timeout=5)
        client.create("/dotenv-source", b"working directory", ephemeral=True)
        result = workspace.run(
            "cat", "/dotenv-source", overrides={"ZKTEST_TIMEOUT": "1"}
        )
    finally:
        client.stop()
        client.close()

    assert result.returncode == 0, result.stderr
    assert result.stdout == b"working directory"


def test_global_options_override_environment_and_dotenv(
    workspace: Workspace, zookeeper_hosts: str
) -> None:
    workspace.dotenv.write_text(
        'ZKTEST_HOSTS="missing-port"\nZKTEST_TIMEOUT=nan\n', encoding="utf-8"
    )
    environment = {"ZKTEST_HOSTS": "127.0.0.1:0", "ZKTEST_TIMEOUT": "-1"}
    result = workspace.run(
        "--hosts",
        zookeeper_hosts,
        "--timeout",
        "2",
        "lslr",
        "--format",
        "json",
        overrides=environment,
    )
    assert result.returncode == 0, result.stderr
    assert b'"path": "/"' in result.stdout


def test_falls_back_to_home_and_never_fills_an_incomplete_first_file(
    workspace: Workspace, zookeeper_hosts: str
) -> None:
    directory = workspace.cwd
    workspace.home_config.write_text(
        f'# Home defaults\n\nZKTEST_HOSTS = "{zookeeper_hosts}"\n'
        "ZKTEST_CLUSTER = 'from-home' # use home cluster\nZKTEST_FILE=home.endpoints\n",
        encoding="utf-8",
    )
    workspace.dotenv.write_text(
        f"ZKTEST_HOSTS={zookeeper_hosts}\nZKTEST_CLUSTER=from-home\n", encoding="utf-8"
    )
    result = workspace.run("client")
    assert result.returncode != 0
    assert b"--file" in result.stderr
    assert not (directory / "home.endpoints").exists()

    workspace.dotenv.unlink()
    client = KazooClient(hosts=zookeeper_hosts)
    try:
        client.start(timeout=5)
        client.create("/from-home")
        client.create("/from-home/fixture", b"home value", ephemeral=True)
        with workspace.foreground("client") as process:
            await_output(
                process, directory / "home.endpoints", b"home value # fixture\n"
            )
    finally:
        client.stop()
        client.close()


def _dotenv_value(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    escaped = escaped.replace("\n", "\\n").replace("\r", "\\r")
    return f'"{escaped}"'


def write_settings(path: Path, settings: dict[str, str]) -> None:
    content = "\n".join(
        f"{key}={_dotenv_value(value)}" for key, value in settings.items()
    )
    path.write_text(f"# Isolated test defaults\n\n{content}\n", encoding="utf-8")


@pytest.mark.parametrize("source", ["file", "environment", "option"])
def test_server_and_client_consume_the_effective_settings(
    workspace: Workspace, zookeeper_hosts: str, source: str
) -> None:
    trace = workspace.cwd / "timeout"
    jitter = workspace.cwd / "jitter"
    boundary = boundary_hook(
        workspace.cwd,
        """
import random
from pathlib import Path

from kazoo.client import KazooClient


start = KazooClient.start


def record_timeout(self, timeout=15):
    with open(TIMEOUT_TRACE, 'a', encoding='utf-8') as output:
        output.write(f'{timeout}\\n')
    return start(self, timeout=timeout)


def record_delay(low, high):
    Path(JITTER_TRACE).write_text(f'{low}:{high}', encoding='utf-8')
    return 0


KazooClient.start = record_timeout
random.uniform = record_delay
""",
        TIMEOUT_TRACE=str(trace),
        JITTER_TRACE=str(jitter),
    )
    timeout, delay = {
        "file": ("2.5", "1.25"),
        "environment": ("2.0", "0.5"),
        "option": ("1.5", "0.0"),
    }[source]
    cluster = f"scope-{source}"
    name = f"member-{source}"
    target = workspace.cwd / f"{source} endpoints"
    settings = {
        "ZKTEST_HOSTS": zookeeper_hosts,
        "ZKTEST_TIMEOUT": timeout,
        "ZKTEST_CLUSTER": cluster,
        "ZKTEST_NODE_NAME": name,
        "ZKTEST_FILE": target.name,
        "ZKTEST_DELAY": delay,
    }
    invalid = {
        "ZKTEST_HOSTS": "missing-port",
        "ZKTEST_TIMEOUT": "nan",
        "ZKTEST_CLUSTER": "bad/cluster",
        "ZKTEST_NODE_NAME": "..",
        "ZKTEST_FILE": "",
        "ZKTEST_DELAY": "-1",
    }
    write_settings(workspace.dotenv, settings if source == "file" else invalid)
    server_args = ("server", "--endpoint", "initial")
    client_args = ("client",)
    env = boundary
    if source == "environment":
        env = boundary | settings
    if source == "option":
        env = boundary | invalid
        global_args = ("--hosts", zookeeper_hosts, "--timeout", timeout)
        server_args = (*global_args, *server_args, "--cluster", cluster, "--name", name)
        client_args = (
            *global_args,
            "client",
            "--cluster",
            cluster,
            "--file",
            target.name,
            "--delay",
            delay,
        )

    observer = KazooClient(hosts=zookeeper_hosts)
    try:
        observer.start(timeout=5)
        with workspace.foreground(*server_args, overrides=env) as server:
            member = f"/{cluster}/{name}"
            wait_for_member(observer, server, member)
            with workspace.foreground(*client_args, overrides=env) as client:
                await_output(client, target, f"initial # {name}\n".encode())
                observer.set(member, b"changed")
                await_output(client, target, f"changed # {name}\n".encode())
                assert jitter.read_text(encoding="utf-8") == f"0:{delay}"
    finally:
        observer.stop()
        observer.close()
    assert trace.read_text(encoding="utf-8").splitlines() == [timeout, timeout]


@pytest.mark.parametrize(
    ("setting", "option", "value", "message"),
    [
        ("HOSTS", "hosts", "", b"host:port"),
        ("HOSTS", "hosts", "localhost:2181,", b"host:port"),
        ("HOSTS", "hosts", "missing-port", b"host:port"),
        ("HOSTS", "hosts", "localhost:garbage", b"invalid port"),
        ("HOSTS", "hosts", "localhost:0", b"invalid port"),
        ("HOSTS", "hosts", "localhost:65536", b"invalid port"),
        ("HOSTS", "hosts", "[not-ip]:2181", b"address"),
        ("HOSTS", "hosts", "-bad.example:2181", b"hostname"),
        ("TIMEOUT", "timeout", "oops", b"non-negative"),
        ("TIMEOUT", "timeout", "nan", b"non-negative"),
        ("TIMEOUT", "timeout", "inf", b"non-negative"),
        ("TIMEOUT", "timeout", "-1", b"non-negative"),
        ("DELAY", "delay", "oops", b"non-negative"),
        ("DELAY", "delay", "nan", b"non-negative"),
        ("DELAY", "delay", "inf", b"non-negative"),
        ("DELAY", "delay", "-1", b"non-negative"),
        ("CLUSTER", "cluster", "..", b"ZooKeeper path component"),
        ("CLUSTER", "cluster", "bad/name", b"ZooKeeper path component"),
        ("CLUSTER", "cluster", "bad\rname", b"ZooKeeper path component"),
        ("NODE_NAME", "name", "bad\nname", b"ZooKeeper path component"),
        ("NODE_NAME", "name", "", b"ZooKeeper path component"),
        ("FILE", "file", "", b"non-empty path"),
    ],
)
@pytest.mark.parametrize("source", ["file", "environment", "option"])
def test_validates_effective_setting_the_same_way_from_every_source(
    workspace: Workspace,
    setting: str,
    option: str,
    value: str,
    message: bytes,
    source: str,
) -> None:
    key = f"ZKTEST_{setting}"
    if setting in {"HOSTS", "TIMEOUT"}:
        before, command = (), ("lslr",)
    elif setting == "NODE_NAME":
        before, command = ("server", "--endpoint", "value", "--cluster", "valid"), ()
    else:
        others = []
        if setting != "CLUSTER":
            others.extend(("--cluster", "valid"))
        if setting != "FILE":
            others.extend(("--file", "endpoints"))
        before, command = ("client", *others), ()

    env = None
    arguments = (*before, *command)
    if source == "file":
        write_settings(workspace.dotenv, {key: value})
    elif source == "environment":
        env = {key: value}
    else:
        arguments = (*before, f"--{option}={value}", *command)

    result = workspace.run(*arguments, overrides=env)
    assert result.returncode == 2, result.stderr
    assert result.stdout == b""
    assert message in result.stderr
    if source == "file":
        assert os.fsencode(workspace.dotenv) in result.stderr
    identifier = f"--{option}" if source == "option" else key
    assert identifier.encode() in result.stderr


def test_ignores_invalid_values_for_inactive_commands(
    workspace: Workspace, zookeeper_hosts: str
) -> None:
    write_settings(
        workspace.dotenv,
        {
            "ZKTEST_CLUSTER": "bad/cluster",
            "ZKTEST_NODE_NAME": "..",
            "ZKTEST_DELAY": "nan",
            "ZKTEST_FILE": "",
        },
    )
    result = workspace.run(
        "lslr", "--format", "json", overrides={"ZKTEST_HOSTS": zookeeper_hosts}
    )
    assert result.returncode == 0, result.stderr
    assert b'"path": "/"' in result.stdout


@pytest.mark.parametrize(
    ("text", "setting"),
    [
        ('# Heading\n\nZKTEST_HOSTS="missing quote\n', b"ZKTEST_HOSTS"),
        ("OTHER_SETTING\n", b"OTHER_SETTING"),
        ("[invalid-section]\n", b"invalid-section"),
    ],
)
def test_rejects_malformed_selected_file_even_with_explicit_options(
    workspace: Workspace, text: str, setting: bytes
) -> None:
    workspace.dotenv.write_text(text, encoding="utf-8")
    result = workspace.run("--hosts", "127.0.0.1:2181", "lslr")
    assert result.returncode == 2
    assert result.stdout == b""
    assert b"invalid dotenv syntax" in result.stderr
    assert os.fsencode(workspace.dotenv) in result.stderr
    assert setting in result.stderr


def test_reports_unreadable_selected_file_without_falling_back(
    workspace: Workspace,
) -> None:
    workspace.dotenv.mkdir()
    write_settings(workspace.home_config, {"ZKTEST_HOSTS": "127.0.0.1:2181"})
    result = workspace.run("lslr")
    assert result.returncode == 2
    assert result.stdout == b""
    assert b"cannot read configuration" in result.stderr
    assert os.fsencode(workspace.dotenv) in result.stderr


@pytest.mark.parametrize(
    ("args", "required"),
    [
        (("server", "--endpoint", "data"), b"--cluster"),
        (("server", "--endpoint", "data", "--cluster", "active"), b"--name"),
        (("server", "--cluster", "active", "--name", "member"), b"--endpoint"),
        (("client",), b"--cluster"),
        (("client", "--cluster", "active"), b"--file"),
    ],
)
def test_requires_unconfigured_command_options(
    workspace: Workspace, args: tuple[str, ...], required: bytes
) -> None:
    result = workspace.run(*args, overrides={"ZKTEST_ENDPOINT": "still mandatory"})
    assert result.returncode == 2
    assert b"required" in result.stderr
    assert required in result.stderr


def test_accepts_hostname_bracketed_ip_and_port_bounds(
    workspace: Workspace, zookeeper_hosts: str
) -> None:
    _, port = zookeeper_hosts.split(":")
    hosts = f"127.0.0.1:1,[::1]:65535,localhost:{port},[127.0.0.1]:{port}"
    result = workspace.run(
        "--hosts", hosts, "--timeout", "3", "lslr", "--format", "json"
    )
    assert result.returncode == 0, result.stderr
    assert b'"path": "/"' in result.stdout


def test_uses_zero_timeout_as_a_valid_effective_number(workspace: Workspace) -> None:
    port = free_ports(0)[0]
    result = workspace.run("--hosts", f"127.0.0.1:{port}", "--timeout", "0", "lslr")
    assert result.returncode == 1
    assert b"could not connect to ZooKeeper" in result.stderr


@pytest.mark.skipif(
    os.environ.get("ZKDEMO_TEST_SYSTEM_CONFIG") != "1"
    or not (Path("/run/.containerenv").exists() or Path("/.dockerenv").exists()),
    reason="requires opt-in isolated container with disposable /etc",
)
def test_config_falls_through_to_real_system_path(
    workspace: Workspace, zookeeper_hosts: str
) -> None:
    system = Path("/etc/zktest.ini")
    try:
        stream = system.open("x", encoding="utf-8")
    except FileExistsError:
        pytest.skip(f"preserving an existing system configuration at {system}")
    try:
        with stream:
            stream.write(
                f'# System defaults\n\nZKTEST_HOSTS = "{zookeeper_hosts}"\n'
                "ZKTEST_CLUSTER = 'system-lookup-system' # system cluster\n"
                "ZKTEST_FILE = 'system endpoints'\n"
            )
        for path, source in (
            (workspace.dotenv, "cwd"),
            (workspace.home_config, "home"),
        ):
            write_settings(
                path,
                {
                    "ZKTEST_HOSTS": zookeeper_hosts,
                    "ZKTEST_CLUSTER": f"system-lookup-{source}",
                    "ZKTEST_FILE": f"{source} endpoints",
                },
            )
        client = KazooClient(hosts=zookeeper_hosts)
        try:
            client.start(timeout=5)
            sources = (
                (workspace.dotenv, "cwd"),
                (workspace.home_config, "home"),
                (system, "system"),
            )
            for path, source in sources:
                root = f"/system-lookup-{source}"
                client.create(root)
                client.create(f"{root}/one", source.encode(), ephemeral=True)
                target = workspace.cwd / f"{source} endpoints"
                with workspace.foreground("client") as process:
                    await_output(process, target, f"{source} # one\n".encode())
                path.unlink()
        finally:
            client.stop()
            client.close()
    finally:
        system.unlink(missing_ok=True)
