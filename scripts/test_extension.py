#!/usr/bin/env python3
"""Build the matching extension variant and run its Blender test-suite.

The tests run in an isolated temporary Blender user directory, so the normal
Blender preferences and installed extensions are never touched.

Usage:
    python scripts/test_extension.py
    python scripts/test_extension.py --blender "C:/Program Files/Blender Foundation/Blender 5.2/blender.exe"
    python scripts/test_extension.py --keep-temp
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from build_extension import REPO_ROOT, build_variant, find_blender


def _run(cmd, env=None):
    return subprocess.run(
        [str(part) for part in cmd],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def blender_python_version(blender):
    expr = "import sys; print('__IMPORT3DM_PY__=%d.%d' % sys.version_info[:2])"
    proc = _run([blender, "--background", "--factory-startup", "--python-expr", expr])
    match = re.search(r"__IMPORT3DM_PY__=(\d+)\.(\d+)", proc.stdout + proc.stderr)
    if not match:
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit("Could not determine Blender's bundled Python version")
    return int(match.group(1)), int(match.group(2))


def variant_for_python(py_version):
    if py_version == (3, 11):
        return "blender4"
    if py_version >= (3, 12):
        return "blender5"
    raise SystemExit(f"Unsupported Blender Python version: {py_version[0]}.{py_version[1]}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--blender", help="Path to the Blender executable (default: auto-detect)")
    parser.add_argument("--variant", choices=("auto", "blender4", "blender5"), default="auto",
                        help="Extension variant to test (default: auto from Blender's Python)")
    parser.add_argument("--keep-temp", action="store_true", help="Keep the temporary test directory")
    parser.add_argument("--verbose", action="store_true", help="Pass --verbose to the extension build")
    args = parser.parse_args(argv)

    blender = find_blender(args.blender)
    py_version = blender_python_version(blender)
    variant = variant_for_python(py_version) if args.variant == "auto" else args.variant

    print(f"Blender: {blender}")
    print(f"Bundled Python: {py_version[0]}.{py_version[1]} -> variant {variant}")

    temp_root = Path(tempfile.mkdtemp(prefix="import3dm-test-"))
    try:
        dist_dir = temp_root / "dist"
        user_dir = temp_root / "user"
        user_dir.mkdir(parents=True, exist_ok=True)
        zip_path = build_variant(variant, blender=blender, out_dir=dist_dir, verbose=args.verbose)

        env = os.environ.copy()
        env["BLENDER_USER_RESOURCES"] = str(user_dir)

        install = _run([
            blender, "--factory-startup", "--command", "extension", "install-file",
            "-r", "user_default", "-e", zip_path,
        ], env=env)
        if install.returncode != 0:
            sys.stdout.write(install.stdout)
            sys.stderr.write(install.stderr)
            print("Extension installation failed", file=sys.stderr)
            return 1

        result_file = temp_root / "result.txt"
        env["IMPORT_3DM_TEST_RESULT"] = str(result_file)
        test_proc = _run([
            blender, "--background", "--factory-startup",
            "--python", REPO_ROOT / "test" / "run_tests.py",
        ], env=env)
        sys.stdout.write(test_proc.stdout)
        sys.stderr.write(test_proc.stderr)

        status = result_file.read_text(encoding="utf-8").strip() if result_file.exists() else ""
        if test_proc.returncode != 0 or not status.startswith("OK"):
            print(f"Tests FAILED (exit code {test_proc.returncode}, status {status or 'missing'})", file=sys.stderr)
            if args.keep_temp:
                print(f"Temporary files kept at: {temp_root}")
            return 1

        print(f"Tests PASSED ({status})")
        return 0
    finally:
        if args.keep_temp:
            # Only reached with success; failures returned above after printing.
            pass
        else:
            shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
