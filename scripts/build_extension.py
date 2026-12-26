#!/usr/bin/env python3
"""Build the import_3dm extension ZIP for Blender 5.1+.

The extension bundles rhino3dm 9.2.0 cp312-abi3 wheels, which cover Blender
5.1+ (Python 3.13) and newer. Output goes to dist/ by default.

Usage:
    python scripts/build_extension.py
    python scripts/build_extension.py --blender "C:/.../blender.exe"
"""
from __future__ import annotations

import argparse
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIR = REPO_ROOT / "import_3dm"
DEFAULT_OUT_DIR = REPO_ROOT / "dist"

VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)


def find_blender(explicit=None):
    """Locate a Blender executable."""
    candidates = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get("BLENDER"):
        candidates.append(os.environ["BLENDER"])
    which = shutil.which("blender")
    if which:
        candidates.append(which)
    if os.name == "nt":
        candidates.extend(glob.glob(r"C:\Program Files\Blender Foundation\Blender *\blender.exe"))
    elif sys.platform == "darwin":
        candidates.extend(glob.glob("/Applications/Blender*.app/Contents/MacOS/Blender"))
    candidates.extend(glob.glob("/usr/local/blender*/blender"))
    candidates.extend(glob.glob("/opt/blender*/blender"))

    candidates = [c for c in candidates if c and Path(c).is_file()]

    def version_key(path):
        match = re.search(r"Blender[ _-]?(\d+(?:\.\d+)*)", str(path), re.IGNORECASE)
        if not match:
            return ()
        return tuple(int(part) for part in match.group(1).split("."))

    if not candidates:
        raise SystemExit(
            "No Blender executable found. Pass --blender PATH or set the BLENDER environment variable."
        )
    candidates.sort(key=version_key, reverse=True)
    return candidates[0]


def manifest_info():
    text = (SOURCE_DIR / "blender_manifest.toml").read_text(encoding="utf-8")
    version = VERSION_RE.search(text)
    if not version:
        raise SystemExit("Could not read version from manifest")
    return text, version.group(1)


def _run_build(blender, source_dir, output_file, verbose=False):
    cmd = [
        str(blender),
        "--factory-startup",
        "--command", "extension", "build",
        "--source-dir", str(source_dir),
        "--output-filepath", str(output_file),
    ]
    if verbose:
        cmd.append("--verbose")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not output_file.is_file():
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"Extension build failed (exit code {proc.returncode}): {output_file.name}")
    return proc


def build_extension(blender=None, out_dir=DEFAULT_OUT_DIR, verbose=False, logger=print):
    """Build the Blender 5.1+ extension ZIP and return its path."""
    blender = find_blender(blender)
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest_text, version = manifest_info()

    with tempfile.TemporaryDirectory(prefix="import3dm-build-") as temp_dir:
        source_dir = Path(temp_dir) / "import_3dm"
        shutil.copytree(
            SOURCE_DIR, source_dir,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        (source_dir / "blender_manifest.toml").write_text(
            manifest_text, encoding="utf-8", newline="\n")

        output_file = out_dir / f"import_3dm-{version}-blender5.1plus.zip"
        if output_file.exists():
            output_file.unlink()
        _run_build(blender, source_dir, output_file, verbose=verbose)
        logger(f"Built {output_file}")
        return output_file


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--blender", help="Path to the Blender executable (default: auto-detect)")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="Output directory (default: dist)")
    parser.add_argument("--verbose", action="store_true", help="Pass --verbose to Blender")
    args = parser.parse_args(argv)
    build_extension(blender=args.blender, out_dir=args.out_dir, verbose=args.verbose)


if __name__ == "__main__":
    main()
