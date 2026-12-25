"""Blender-side entry point for the import_3dm test-suite.

Not meant to be run directly. Use scripts/test_extension.py, which builds the
extension, installs it into an isolated Blender user directory and launches:

    blender --background --factory-startup --python test/run_tests.py
"""
import os
import sys
import unittest


def _write_status(status):
    path = os.environ.get("IMPORT_3DM_TEST_RESULT")
    if path:
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(status)
        except OSError:
            pass


def main():
    import bpy
    import addon_utils

    available = [m.__name__ for m in addon_utils.modules() if m.__name__.split(".")[-1] == "import_3dm"]
    if not available:
        print("import_3dm extension is not installed in this Blender user directory.")
        _write_status("ERROR: extension not installed")
        return 1

    module_name = available[0]
    addon_utils.enable(module_name, default_set=True, persistent=True)
    if not hasattr(bpy.ops.import_3dm, "some_data"):
        print(f"Could not enable import_3dm ({module_name}).")
        _write_status("ERROR: extension could not be enabled")
        return 1

    import rhino3dm
    print(f"Blender {bpy.app.version_string}, Python {sys.version.split()[0]}")
    print(f"Add-on module: {module_name}")
    print(f"rhino3dm: {getattr(rhino3dm, '__version__', 'unknown')}")

    test_dir = os.path.dirname(os.path.abspath(__file__))
    if test_dir not in sys.path:
        sys.path.insert(0, test_dir)

    suite = unittest.defaultTestLoader.discover(test_dir, pattern="test_*.py", top_level_dir=test_dir)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        _write_status(f"OK ({result.testsRun} tests)")
        return 0
    _write_status(
        f"FAILED (tests={result.testsRun}, failures={len(result.failures)}, errors={len(result.errors)})"
    )
    return 1


if __name__ == "__main__":
    code = main()
    # Make Blender exit with the test status.
    sys.exit(code)
