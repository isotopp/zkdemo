"""Resolve effective command defaults from dotenv, environment, and options."""

import math
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from dotenv.parser import parse_stream

from zkdemo.endpoints import parse_host_list
from zkdemo.paths import path_component
from zkdemo.zookeeper import DEFAULT_HOSTS, DEFAULT_TIMEOUT

SYSTEM_CONFIG = Path("/etc/zktest.ini")
_ASSIGNMENT = re.compile(r"\s*(?:export\s+)?(?:'([^']+)'|([^\s=]+))[^\S\n]*=")


class ConfigurationError(ValueError):
    """The selected configuration or an effective setting cannot be used."""


@dataclass(frozen=True)
class Setting[T]:
    name: str
    option: str
    parse: Callable[[str], T]
    default: T | None = None


@dataclass(frozen=True)
class Configuration:
    path: Path | None
    values: dict[str, str]

    def resolve[T](self, setting: Setting[T], explicit: str | None = None) -> T:
        if explicit is not None:
            raw, source = explicit, setting.option
        elif setting.name in os.environ:
            raw, source = os.environ[setting.name], setting.name
        elif setting.name in self.values:
            raw, source = self.values[setting.name], f"{self.path}: {setting.name}"
        elif setting.default is not None:
            return setting.default
        else:
            raise ConfigurationError(
                f"the following argument is required: {setting.option} "
                f"(or set {setting.name})"
            )
        try:
            return setting.parse(raw)
        except ValueError as exc:
            raise ConfigurationError(f"{source}: {exc}") from exc


def _config_paths() -> Iterator[Path]:
    yield Path.cwd() / ".env"
    if home := os.environ.get("HOME"):
        yield Path(home) / ".zktest.ini"
    yield SYSTEM_CONFIG


def load_configuration() -> Configuration:
    """Parse the first existing dotenv file without modifying the environment."""
    for path in _config_paths():
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ConfigurationError(
                f"{path}: cannot read configuration: {exc}"
            ) from exc
        return _read_configuration(path)
    return Configuration(None, {})


def _read_configuration(path: Path) -> Configuration:
    values: dict[str, str] = {}
    try:
        with path.open(encoding="utf-8") as source:
            for binding in parse_stream(source):
                key, value, original, error = binding
                if error or (key is not None and value is None):
                    if key is None and (match := _ASSIGNMENT.match(original.string)):
                        key = match[1] or match[2]
                    setting = f": {key}" if key is not None else ""
                    leading = len(original.string) - len(original.string.lstrip())
                    line = original.line + original.string.count("\n", 0, leading)
                    raise ConfigurationError(
                        f"{path}{setting}: invalid dotenv syntax on line {line}"
                    )
                if key is not None and value is not None:
                    values[key] = value
    except (OSError, UnicodeError) as exc:
        raise ConfigurationError(f"{path}: cannot read configuration: {exc}") from exc
    return Configuration(path, values)


def _hosts(value: str) -> str:
    return ",".join(parse_host_list(value))


def _non_negative_number(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise ValueError("must be a finite non-negative number") from None
    if not math.isfinite(number) or number < 0:
        raise ValueError("must be a finite non-negative number")
    return number


def _output_file(value: str) -> Path:
    if not value or "\0" in value:
        raise ValueError("must be a non-empty path without NUL characters")
    return Path(value)


HOSTS = Setting("ZKTEST_HOSTS", "--hosts", _hosts, DEFAULT_HOSTS)
TIMEOUT = Setting("ZKTEST_TIMEOUT", "--timeout", _non_negative_number, DEFAULT_TIMEOUT)
CLUSTER = Setting("ZKTEST_CLUSTER", "--cluster", path_component)
NODE_NAME = Setting("ZKTEST_NODE_NAME", "--name", path_component)
OUTPUT_FILE = Setting("ZKTEST_FILE", "--file", _output_file)
DELAY = Setting("ZKTEST_DELAY", "--delay", _non_negative_number, 3.0)
