"""Start development commands in this checkout's standard-library-only environment."""
import os
from pathlib import Path
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / ".python-version").read_text().strip()
ENV = ROOT / ".local" / "dev-venv"


def main():
    if (sys.implementation.name != "cpython" or sys.version_info.releaselevel != "final"
            or f"{sys.version_info.major}.{sys.version_info.minor}" != VERSION):
        sys.exit(f"Expected stable CPython {VERSION}, got {sys.version}")
    active = os.environ.get("VIRTUAL_ENV")
    if active and active != str(ENV):
        sys.exit("Deactivate the external VIRTUAL_ENV before running ./dev")
    if sys.prefix != sys.base_prefix and Path(sys.prefix) != ENV:
        sys.exit("Use a base interpreter, not another environment on PATH")
    if ENV.parent.is_symlink() or ENV.is_symlink():
        sys.exit(f"Refusing a linked environment at {ENV}")
    marker = ENV / ".clawket-root"
    cfg = ENV / "pyvenv.cfg"
    if not ENV.exists():
        ENV.mkdir(parents=True)
        venv.EnvBuilder(symlinks=True, with_pip=False).create(ENV)
        marker.write_text(f"{ROOT}\n{cfg.read_text()}")

    binary = ENV / "bin" / f"python{VERSION}"
    version = ".".join(map(str, sys.version_info[:3]))
    if (not cfg.is_file() or cfg.is_symlink() or not marker.is_file() or marker.is_symlink()
            or marker.read_text() != f"{ROOT}\n{cfg.read_text()}"
            or f"version = {version}" not in cfg.read_text().splitlines()
            or binary.parent.is_symlink() or not binary.is_file()
            or not binary.samefile(sys.executable)
            or not all((binary.parent / name).is_file() and (binary.parent / name).samefile(binary)
                       for name in ("python", "python3"))):
        sys.exit(f"Invalid environment at {ENV}. Inspect it and move it aside before retrying.")

    os.environ.update(VIRTUAL_ENV=str(ENV), PATH=f"{binary.parent}:{os.environ['PATH']}",
                      PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    for key in ("PYTHONHOME", "PYTHONPATH", "PYTHONUSERBASE", "__PYVENV_LAUNCHER__"):
        os.environ.pop(key, None)
    args = sys.argv[1:] or ["-c", "import sys; print(sys.version, sys.prefix)"]
    os.execv(binary, [str(binary), "-E", "-S", "-B", *args])


if __name__ == "__main__":
    main()
