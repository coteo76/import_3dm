# Import Rhinoceros 3D for Blender (coteo76 fork)

Personal fork of [jesterKing/import_3dm](https://github.com/jesterKing/import_3dm):
a Blender add-on that imports Rhinoceros `.3dm` files using
[rhino3dm](https://github.com/mcneel/rhino3dm).

This fork is maintained by [coteo76](https://github.com/coteo76) and keeps the
original MIT license and credits. It is a personal fork with the same extension
id (`import_3dm`): uninstall the upstream add-on before installing this one.

## What is new in this fork (0.2.1)

- **Curve import fixed for rhino3dm 9**: arcs, NURBS circles and polylines now
  use `ControlPoint.Weight`/`Location` from `rhino3dm 9.2` (with the old
  `ControlPoint.W` path kept for `rhino3dm 8.x`). Regression fixtures cover
  arcs, lines, polylines, NURBS circles and `PolyCurve` objects.
- **Rhino 9 UVs fixed**: textured objects now use the material's mapping-channel
  texture coordinates (via `rhino3dm` cached texture coordinates and the
  texture `UvwTransform`) instead of the generic `Mesh.TextureCoordinates`
  stored by Rhino 9, which did not match the rendered mapping. Non-mapped or
  WCS/OCS projections keep the previous mesh UV fallback.
- **Emissive materials**: Rhino `rdk-emission-material` render materials now
  drive the Principled BSDF **Emission Color** and **Emission Strength** inputs
  (base color black) instead of falling back to the magenta placeholder.
- **Rhino Snapshots + Named Views → Blender timeline**: a Rhino 8/9 script
  exports every snapshot as an animation step (layer/object visibility and
  transforms, no camera data) and every named view as camera data to a JSON v2
  file next to the `.3dm`. The Blender import dialog lets you choose the layers
  to import, enable snapshots (only possible when a valid JSON exists, off by
  default) and set how many frames each snapshot lasts (10 by default). Named
  views become independent static cameras keeping their Rhino names, while
  snapshot states are keyframed at timeline markers without binding a camera.
  Object transforms move smoothly between snapshot frames (Bezier,
  auto-clamped handles); boolean visibility stays stepped. See
  [rhino/README.md](rhino/README.md).
- **Interactive import dialog**: choose the `.3dm`, then enable layers from a
  checklist (all selected by default), decide whether to import snapshots and
  set the frame interval. All previous import options are still available in
  the same dialog. `bpy.ops.import_3dm.some_data(...)` remains non-interactive
  for scripts.
- **Rhino 8 and Rhino 9 files**: bundled `rhino3dm 9.2.0` reads `.3dm` archives
  from Rhino 8 and Rhino 9, with the API changes from `rhino3dm 9` handled.
- **Blender 5 support**: ready-to-install packages for Blender 5.1+ (Python
  3.13, stable ABI / `cp312-abi3` wheels) and for Blender 4.2–5.0 (Python
  3.11, `cp311` wheels). Tested with Blender 5.2.6 LTS on Windows.
- **Blocks as linked duplicates**: new *Linked Duplicates* mode under
  *Blocks*. Block references become linked duplicate objects that share mesh
  data, including nested blocks. The existing *Collection Instances* mode
  remains the default.
- **Layer selection**: filter imported layers by name, full path or wildcard
  (`Walls`, `Floors`, `Building/*`, `*Glass`). Selecting a layer imports its
  sublayers; parent layers are kept as container collections/empties.
- **File-scoped imports**: layers, objects and mesh data are scoped to the
  imported file, so importing another `.3dm` with the same layer names or even
  the same Rhino GUIDs does not merge collections or share objects.
  Re-importing the same file still updates its own data.
- **Duplicate layer names**: sibling or nested layers with the same name
  (for example `Zone A::Walls`, `Zone B::Walls` and a top-level `Walls`) get
  unique Blender names instead of overwriting each other.
- **Placement / origin**: keep Rhino coordinates (default), move the bounding
  box center to the world origin, or center X/Y and place the lowest point on
  Z=0. Collection instances, nested blocks and linked duplicates are measured
  at their real world-space extents.
- **N-gons from coplanar faces**: optionally merge adjacent coplanar triangles
  and quads of imported meshes/render meshes into n-gons, with a configurable
  angle limit. UV seams are not used as a barrier, otherwise Rhino's default
  per-face UV mapping would prevent nearly all merges.
- **Smaller fixes**: layers and views are scoped per import, re-importing
  meshes no longer duplicates UV layers, empty filtered imports and empty
  scenes are handled cleanly, and an annotation that cannot be converted is
  skipped instead of aborting the whole import.
- **Tests and packaging**: reproducible `.3dm` fixtures, an isolated Blender
  test-suite and a build script for the two distribution variants.

## Compatibility

| Component | Supported / tested |
| --- | --- |
| `.3dm` input | Rhino 8 and Rhino 9 archives (generated with `rhino3dm 9.2.0`) |
| Blender | Package for Blender 5.1+; second package for Blender 4.2–5.0 |
| Automated tests | Blender 5.2.6 LTS, Windows x64, Python 3.13.13, `rhino3dm 9.2.0` |
| Platforms | Windows x64, macOS 14+ (arm64/x86_64), Linux x64/arm64 |

### Why two ZIP packages?

`rhino3dm 9.2.0` publishes `cp311` wheels for Python 3.11 and `cp312-abi3`
wheels for Python 3.12+. Blender's extension metadata drops `abi3`
compatibility for a package when specific `cp311` wheels are mixed into it.
The same source is therefore packaged twice:

- `import_3dm-0.2.1-blender5.1plus.zip` — Blender 5.1+ (Python 3.13,
  `cp312-abi3` wheels). This is the package described by the manifest in
  `import_3dm/`.
- `import_3dm-0.2.1-blender4.2-5.0.zip` — Blender 4.2–5.0 (Python 3.11,
  `cp311` wheels, stored in `packaging/wheels-py311/`).

### Known limitations

- In `rhino3dm 9.2.0` the convenience APIs used for several dimension
  annotations (`LinearDimension.Points`, old `GetDisplayLines`/`Points`
  helpers) were removed or changed. Text and leader annotations import; linear,
  radial, angular, ordinate dimensions and center marks are currently skipped
  with a warning instead of aborting the import. Porting those helpers to the
  9.x API is a pending task.
- The material path was migrated from `RenderContent` to `RenderMaterials`.
  Files with simple materials import, but complex RDK materials and embedded
  textures still need validation with real Rhino 8/9 sample files.
- The Blender 4.2–5.0 package builds and validates, but the automated runtime
  suite in this repository was last run with Blender 5.2.6. Run
  `scripts/test_extension.py` with the 4.x/5.0 executable to verify it on that
  version.
- macOS wheels from `rhino3dm 9.2.0` require macOS 14 or newer.

## Installation

1. Download the ZIP matching your Blender version from the
   [fork releases](https://github.com/coteo76/import_3dm/releases) (or build it
   yourself, see below).
   - Blender **5.1 or newer** (including 5.2 LTS):
     `import_3dm-0.2.1-blender5.1plus.zip`
   - Blender **4.2 to 5.0**: `import_3dm-0.2.1-blender4.2-5.0.zip`
2. If the upstream *Import Rhinoceros 3D* add-on is installed, uninstall or
   disable it first: this fork intentionally uses the same extension id.
3. In Blender open **Edit > Preferences > Add-ons** (or **Get Extensions**),
   use the top-right menu and choose **Install from Disk...**, then select the
   downloaded ZIP.
4. Enable **Import Rhinoceros 3D** if it is not enabled automatically.

## Using the importer

Open **File > Import > Rhinoceros 3D (.3dm)**. New options in this fork:

| Option | What it does |
| --- | --- |
| *Layers > Filter Layers* + *Layers* | Import only matching layers. Comma-separated names, full paths (`Walls::Exterior`), or wildcards (`Walls/*`, `*Glass`); case-insensitive. An empty list imports all layers. |
| *Blocks > Linked Duplicates* | Import block references as linked duplicate objects sharing data instead of collection instances. Nested blocks are expanded; *Grid Layout* applies only to collection instances. |
| *Placement > Origin* | *Keep Rhino Coordinates* (default), *Center Bounding Box* (center to world origin), or *Center XY, Ground Z* (center X/Y, lowest point on Z=0). |
| *Meshes & SubD > Merge Coplanar Faces (N-Gons)* | Merge adjacent triangles/quads within *Angle Limit* into n-gons. Default angle is 1°. |
| *Meshes & SubD > Angle Limit* | Maximum angle between adjacent faces for the n-gon merge. Cube faces at 90° stay separate by default. |

Re-importing the same file updates its existing objects, collections and mesh
data rather than duplicating them. Importing a file with a different name keeps
everything separate, even if layer or object GUIDs coincide.

### Snapshots workflow

1. In Rhino 8/9, save the `.3dm`, then run
   `_-RunPythonScript "<repo>\rhino\export_snapshots.py"`.
   This writes `<model>.json` next to the `.3dm` without saving the document.
2. In Blender choose **File > Import > Rhinoceros 3D (.3dm)**, pick the `.3dm`,
   uncheck any layers you do not want, enable **Import Snapshots** (available
   only when a valid JSON is found) and set **Frames per Snapshot** (10 by
   default).
3. Snapshot `i` is placed at frame `1 + i * x` and gets a timeline marker
   without a camera binding. Object transforms interpolate smoothly between
   snapshot frames (Bezier with auto-clamped handles); visibility remains
   stepped. Named views from Rhino become independent static cameras named
   after the Rhino views in the `Named Views` collection, and the first named
   view is set as active camera.

See [rhino/README.md](rhino/README.md) for the exporter details and known
limitations (for example, non-rigid geometry changes cannot be represented by a
transform, and snapshot names containing double quotes are rejected by the
scripted Rhino restore command).

## Build, test and fixtures

The build and test scripts use only Python's standard library on the host and
call Blender through its `--command extension` CLI. Python 3.10+ is required.

```powershell
# Build both release packages into dist/
py -3.14 scripts/build_extension.py --variant both

# Build only one variant
py -3.14 scripts/build_extension.py --variant blender5
py -3.14 scripts/build_extension.py --variant blender4

# Build + install into an isolated Blender profile + run all tests
py -3.14 scripts/test_extension.py

# Explicit Blender executable
py -3.14 scripts/test_extension.py --blender "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
```

`scripts/build_extension.py` looks for Blender via `--blender`, the `BLENDER`
environment variable, `PATH`, or the standard installation folders. It writes:

- `dist/import_3dm-0.2.1-blender5.1plus.zip`
- `dist/import_3dm-0.2.1-blender4.2-5.0.zip`

`scripts/test_extension.py` chooses the variant from the Blender executable's
bundled Python version, installs the ZIP into a temporary
`BLENDER_USER_RESOURCES` directory and runs `test/run_tests.py` there. Your
normal Blender preferences and extensions are not modified.

The test-suite currently contains 49 tests covering:

- reading Rhino 8 and Rhino 9 archives and the original unit fixtures;
- layer filtering, duplicate layer names, same-GUID imports and re-imports;
- block collection instances, linked duplicates, nested blocks and data sharing;
- origin modes with collection instances, linked duplicates and nested blocks;
- n-gon merging, angle limits, UV layers and re-import;
- curve import (arcs, lines, polylines, rational NURBS circles, polycurves)
  and rhino3dm 8/9 control-point compatibility;
- SubD import from a real Rhino 8 fixture (control mesh, UV coordinates and
  SubD/Subsurf modifier) with the rhino3dm 9 `CreateFromSubDControlNet`
  signature;
- annotations and material fixtures, including a real PBR render material
  exported from Rhino (typed `GetParameter` values: `Color4f`, floats, bytes and
  bools), a synthetic PBR handler test, an emission-material test using
  Principled BSDF emission inputs, and a cached mapping-channel UV test;
- snapshot and named-view import from Rhino 8 and Rhino 9 JSON v2 fixtures:
  one static camera per named view keeping Rhino names, snapshot markers without
  camera bindings, smooth transform interpolation with stepped visibility,
  custom frame steps, layer-subset imports, linked duplicates, origin modes,
  re-imports, rejection of JSON v1/camera data inside snapshots, and
  missing/invalid JSON handling;
- the import dialog's layer inventory and snapshot availability helpers plus
  its default invocation path.

The snapshot exporter script was also run inside Rhino 8.33 and Rhino 9.2 on
the committed fixtures to verify that it restores all states and leaves the
snapshot list unchanged afterwards.

### Regenerating the `.3dm` fixtures

The generated fixtures are committed under `test/fixtures/`. To regenerate
them (for example after changing the generator), install `rhino3dm 9.2.0` on
the host Python and run:

```powershell
py -3.14 -m pip install -r requirements-dev.txt
py -3.14 test/fixtures/generate_fixtures.py
```

This rewrites the fixture GUIDs and binary files. The old upstream unit
fixtures in `test/units/` are kept unchanged.

## Repository layout

```text
import_3dm/                  Blender extension source (main package = Blender 5.1+)
  blender_manifest.toml      Manifest for the Blender 5.1+ package
  wheels/                    rhino3dm 9.2.0 cp312-abi3 wheels
  converters/                Importers for meshes, layers, blocks, annotations, ...
  snapshots.py               Snapshot JSON loader, validator and timeline builder
packaging/wheels-py311/      rhino3dm 9.2.0 cp311 wheels for Blender 4.2–5.0
rhino/export_snapshots.py    Rhino 8/9 script: export Snapshots to <model>.json
rhino/build_snapshot_fixture.py  Generates the committed snapshot fixtures
rhino/README.md              Snapshot exporter and import workflow details
scripts/build_extension.py   Builds either or both distribution packages
scripts/test_extension.py    Isolated build + install + Blender test runner
test/run_tests.py            Blender-side unittest entry point
test/test_import_3dm.py      Test-suite
test/fixtures/               Generated .3dm fixtures + generator
test/fixtures/snapshots/     Real Rhino 8 / Rhino 9 snapshot fixtures (.3dm + .json)
test/units/                  Original unit-conversion fixtures
```

## Git remotes and upstream sync

```text
origin    https://github.com/coteo76/import_3dm.git      (your fork)
upstream  https://github.com/jesterKing/import_3dm.git   (original project)
```

Typical update from upstream:

```powershell
git fetch upstream
git switch master
git merge upstream/master        # or cherry-pick/rebase on a topic branch first
py -3.14 scripts/test_extension.py
git push origin master
```

## Credits and license

Original add-on by Nathan "jesterKing" Letwory, Joel Putnam, Tom Svilans,
Lukas Fertig and Bernd Moeller, plus other contributors to
[jesterKing/import_3dm](https://github.com/jesterKing/import_3dm). This fork
keeps the MIT license; see [LICENSE](LICENSE).
