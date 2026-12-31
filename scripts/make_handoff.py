"""Zip the project for a phase handoff and print the archive's size and SHA-256.

Never sends anything and never packs secrets.
"""

from __future__ import annotations

import argparse
import hashlib
import zipfile
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRS = {
    ".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".hypothesis", "handoff",
}
EXCLUDED_NAMES = ("*key*", "*secret*", "*token*", "*.pem", ".env", "*.pyc", ".coverage")
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ZIP_BYTES = 20 * 1024 * 1024


def is_included(path: Path, root: Path) -> bool:
    """Say whether `path` may go in the archive, judged by its folders, name and size."""
    relative = path.relative_to(root)
    if path.is_symlink() or any(part in EXCLUDED_DIRS for part in relative.parts[:-1]):
        return False
    if any(fnmatch(part.lower(), pattern) for part in relative.parts for pattern in EXCLUDED_NAMES):
        return False
    return path.stat().st_size <= MAX_FILE_BYTES


def collect(root: Path) -> list[Path]:
    """List every file to archive, sorted so that the archive order is stable."""
    return sorted(p for p in root.rglob("*") if p.is_file() and is_included(p, root))


def build(root: Path, target: Path) -> str:
    """Write the archive to `target` and return its SHA-256."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in collect(root):
            archive.write(path, path.relative_to(root))
    return hashlib.sha256(target.read_bytes()).hexdigest()


def main() -> int:
    """Build handoff/phase_N/phase_N_YYYYMMDD.zip."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase")
    phase = parser.parse_args().phase
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    target = ROOT / "handoff" / f"phase_{phase}" / f"phase_{phase}_{stamp}.zip"
    digest = build(ROOT, target)
    size = target.stat().st_size
    print(f"{target.relative_to(ROOT)}\nsize_bytes={size}\nsha256={digest}")
    if size > MAX_ZIP_BYTES:
        print("Archive exceeds 20 MB: split it or use a git bundle.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
