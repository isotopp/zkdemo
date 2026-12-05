import subprocess
import sys
from pathlib import Path


def test_help_exits_successfully() -> None:
    entry_point = Path(sys.executable).with_name("zktest")
    result = subprocess.run([entry_point, "--help"], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr
    assert "usage: zktest" in result.stdout
