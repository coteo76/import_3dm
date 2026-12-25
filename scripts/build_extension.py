#!/usr/bin/env python3
"""Build the import_3dm extension ZIP for a Blender Python variant.

Variants
--------
blender5 (default)
    Blender 5.1+ (bundled Python 3.13, stable ABI wheels cp312-abi3).
blender4
    Blender 4.2-5.0 (bundled Python 3.11, cp311 wheels).

Blender's extension metadata drops abi3 compatibility when cp311 wheels and
abi3 wheels are mixed in one package, so both variants are built from the
same source with a staged manifest. Output goes to dist/ by default.

Usage:
    python scripts/build_extension.py
    python scripts/build_extension.py --variant both
    python scripts/build_extension.py --variant blender4 --blender "C:/.../blender.exe"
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
LEGACY_WHEELS_DIR = REPO_ROOT / "packaging" / "wheels-py311"
DEFAULT_OUT_DIR = REPO_ROOT / "dist"

VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"', re.MULTILINE)
MIN_VERSION_RE = re.compile(r'^blender_version_min\s*=\s*"([^"]+)"', re.MULTILINE)

VARIANTS = ("blender5", "blender4")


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
    min_version = MIN_VERSION_RE.search(text)
    if not version or not min_version:
        raise SystemExit("Could not read version/blender_version_min from manifest")
    return text, version.group(1), min_version.group(1)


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


def build_variant(variant, blender=None, out_dir=DEFAULT_OUT_DIR, verbose=False, logger=print):
    """Build one variant and return the path to the resulting ZIP."""
    if variant not in VARIANTS:
        raise ValueError(f"Unknown variant: {variant}")
    blender = find_blender(blender)
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest_text, version, min_version = manifest_info()

    with tempfile.TemporaryDirectory(prefix=f"import3dm-{variant}-") as temp_dir:
        # Always stage: Blender packs every file in wheels/ even when it is
        # not listed in the manifest, so each variant gets only its wheels.
        source_dir = Path(temp_dir) / "import_3dm"
        shutil.copytree(
            SOURCE_DIR, source_dir,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

        if variant == "blender5":
            staged_manifest = manifest_text
            output_name = f"import_3dm-{version}-blender5.1plus.zip"
        else:
            # Build the Python 3.11 variant (Blender 4.2-5.0).
            if min_version != "5.1.0":
                raise SystemExit(f"Unexpected manifest blender_version_min {min_version!r}; expected 5.1.0")
            staged_manifest = manifest_text.replace(
                'blender_version_min = "5.1.0"', 'blender_version_min = "4.2.0"', 1
            ).replace("-cp312-abi3-", "-cp311-cp311-")
            if "-cp312-abi3-" in staged_manifest or 'blender_version_min = "4.2.0"' not in staged_manifest:
                raise SystemExit("Could not derive the Python 3.11 manifest from the source manifest")
            wheel_dir = source_dir / "wheels"
            for wheel in wheel_dir.glob("*.whl"):
                wheel.unlink()
            legacy_wheels = sorted(LEGACY_WHEELS_DIR.glob("*.whl"))
            if len(legacy_wheels) != 4:
                raise SystemExit(
                    f"Expected 4 cp311 wheels in {LEGACY_WHEELS_DIR}, found {len(legacy_wheels)}"
                )
            for wheel in legacy_wheels:
                shutil.copy2(wheel, wheel_dir / wheel.name)
            output_name = f"import_3dm-{version}-blender4.2-5.0.zip"

        (source_dir / "blender_manifest.toml").write_text(
            staged_manifest, encoding="utf-8", newline="\n")

        output_file = out_dir / output_name
        if output_file.exists():
            output_file.unlink()
        _run_build(blender, source_dir, output_file, verbose=verbose)
        logger(f"Built {output_file}")
        return output_file


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--variant", choices=("blender5", "blender4", "both"), default="blender5",
                        help="Package variant to build (default: blender5)")
    parser.add_argument("--blender", help="Path to the Blender executable (default: auto-detect)")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="Output directory (default: dist)")
    parser.add_argument("--verbose", action="store_true", help="Pass --verbose to Blender")
    args = parser.parse_args(argv)

    variants = VARIANTS if args.variant == "both" else (args.variant,)
    for variant in variants:
        build_variant(variant, blender=args.blender, out_dir=args.out_dir, verbose=args.verbose)


if __name__ == "__main__":
    main()
