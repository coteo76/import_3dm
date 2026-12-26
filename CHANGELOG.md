# Changelog

## 0.2.2 (2026-12-26)

### Fixed

- Material metallic workflow: only `rdk-metal-material` sets Metallic = 1.
  `rcm-basic-material` no longer maps its reflectivity to Principled Metallic;
  reflectivity now drives Specular IOR Level (and Specular Tint when Fresnel is
  enabled), PBR `pbr-metallic` is treated as specular instead of metallic, and
  other non-metal handlers explicitly set Metallic = 0. Also fixed
  `transparency-color` being overwritten by `reflectivity-color` and default
  IOR values for basic/glass/PBR materials.
- Emissive materials: material node trees are cleared before running a handler
  so re-importing replaces stale placeholder `Diffuse BSDF`/output nodes with a
  single connected `Principled BSDF`; `rdk-emission-material` and non-black
  `rcm-basic-material` emission parameters use Principled **Emission Color** and
  **Emission Strength** (51 tests total).
- Rhino 9 UV mapping: textured objects now use the material texture's
  mapping-channel coordinates computed with `rhino3dm` cached texture
  coordinates (`SetCachedTextureCoordinatesFromMaterial` /
  `GetCachedTextureCoordinates`) and apply the texture `UvwTransform`, instead
  of the generic `Mesh.TextureCoordinates` stored in Rhino 9 files. WCS/OCS
  projections and unmapped meshes fall back to the previous texture
  coordinates. Covered by a synthetic unit test (49 tests total).
- Emissive materials: added an `rdk-emission-material` handler that uses the
  Principled BSDF **Emission Color** and **Emission Strength** inputs (from the
  Rhino `color`/`intensity` parameters, with alternative parameter names as
  fallback) instead of the magenta `not_yet_implemented` placeholder.
- SubD import with `rhino3dm 9.2`: `Mesh.CreateFromSubDControlNet` no longer
  takes a texture-coordinate boolean. The importer now uses
  `CreateFromSubDControlNet(subd)` and
  `CreateFromSubDControlNetWithTextureCoordinates(subd)` on 9.x (keeping the
  old two-argument call as fallback for 8.x). Added a real SubD fixture and
  regression test (46 tests total).
- Material import with `rhino3dm 9.2`: `RenderMaterial.GetParameter()` now
  returns typed values (`Color4f`, floats, bools, bytes, tuples, etc.) instead
  of strings. Material hashing no longer fails with `TypeError: encoding
  without a string argument`; colour, float and bool helpers accept both the
  legacy string format and typed values, texture children support both
  `FileName`/`Filename`, and a real PBR material fixture from Rhino is covered
  by Blender tests (45 tests total).
- Rhino snapshot exporter and fixture builder now run on both IronPython 2.7
  (`-RunPythonScript`) and Python 3 (`-ScriptEditor _R`); removed Python
  2-only `unicode()` calls via a shared text helper.
- Curve import with `rhino3dm 9.2`: `ControlPoint` no longer exposes `.W`.
  Control points now read the Euclidean `Location` and `Weight` (and retain a
  compatibility path dividing homogeneous `X/Y/Z` by `W` for `rhino3dm 8.x`).
  This fixes `AttributeError: 'ControlPoint' object has no attribute 'W'`
  when importing arcs, NURBS circles and other NURBS curves.
- Added a `curves.3dm` fixture with arc, line, polyline, rational NURBS circle
  and polycurve objects plus regression tests (43 tests total).

### Changed

- Dropped all pre-Blender-5 support: removed version branches in the
  importer/material/render-mesh code, the legacy Action API fallback and the
  second package variant with its alternate wheels directory. The extension
  now builds a single Blender 5.1+ ZIP (`cp312-abi3` wheels) and targets Rhino
  8 and Rhino 9 only.
- Snapshot export JSON is now version 2 (no backwards compatibility with
  version 1). Snapshots are pure animation steps with layer/object visibility
  and transforms and no camera data. Rhino named views are exported separately
  under `views` with their Rhino names and camera data, and Blender creates one
  independent static camera per named view in the `Named Views` collection.
  Timeline markers keep snapshot names but no longer bind a camera. When
  snapshot import is enabled with valid JSON, named views are no longer
  imported twice from the `.3dm`. Fixtures and tests were updated to JSON v2
  (47 tests total).
- Transform animation between snapshots is smooth: location, rotation
  (quaternion sign continuity) and scale use Bezier interpolation with
  auto-clamped handles. Boolean visibility channels remain stepped (`CONSTANT`).
- Import dialog reorganized into a compact horizontal layout: layers checklist
  on the left, snapshots and all remaining options on the right, with no
  collapsible sections and no Rhino tessellation-quality controls (meshing
  stays in Rhino). The layer column is narrower, fills the dialog height with
  a fixed 18-row scrollable list, and has **All** / **None** bulk-selection
  buttons.

## 0.2.0 (2026-12-25)

### Added

- Rhino 8/9 script `rhino/export_snapshots.py` that exports Snapshots to
  `<model>.json` next to the `.3dm`: camera, layer/object visibility, block
  instance matrices, and fitted transforms for regular geometry.
- Interactive two-step import: file selection followed by a dialog with a
  checklist of layers containing objects (all selected by default).
- Snapshots option in the import dialog: disabled when no valid `<model>.json`
  is found, enabled otherwise, off by default; frames-per-snapshot field
  directly below with default 10.
- Snapshot timeline builder: one independent camera object per snapshot, one
  timeline marker per snapshot bound to its camera, constant keyframes for
  object visibility and transform at frames `1 + i * frames_per_snapshot`,
  scene range update, origin-offset awareness and cleanup on re-import.
- Explicit layer selection by GUID (`import_selected_layers`) used by the
  dialog checklist; legacy wildcard layer filter remains available.
- Real snapshot fixtures generated with Rhino 8.33 and Rhino 9.2, plus end-to-end
  Blender tests (41 tests total).

### Changed

- Re-importing collection-instance blocks reuses the existing instance empty.
- Re-importing linked-duplicate blocks replaces the generated copies before
  templates are created, avoiding duplicated copies and `.001` name suffixes.
- `bpy.ops.import_3dm.some_data` now supports `import_snapshots`,
  `snapshot_frame_step` and explicit selected layers without opening the dialog.

### Known limitations

- Non-rigid geometry changes between snapshots cannot be represented by a
  transform; the Rhino exporter falls back to translation and warns.
- Snapshot names containing double quotes or line breaks cannot be restored by
  the scripted Rhino command and are rejected with a clear message.
- Restoring snapshots changes Rhino's document state; the exporter restores a
  temporary safety snapshot and deletes it, but never saves the `.3dm`.

## 0.1.0 (2026-12-25)

Personal fork of `jesterKing/import_3dm` based on upstream `0.0.18`.

### Added

- Support for Rhino 8 and Rhino 9 `.3dm` files via bundled `rhino3dm 9.2.0`.
- Blender 5.1+ package using `cp312-abi3` wheels.
- Block import mode *Linked Duplicates* (nested blocks, shared mesh data).
- Layer filtering by name, full path and wildcards, including sublayers.
- Placement options: keep coordinates, center bounding box, center XY/ground Z.
- Option to merge coplanar faces of imported meshes into n-gons with an angle
  limit.
- Per-file scoping of layers, objects and mesh data, so files with identical
  layer names or GUIDs stay separate; re-importing the same file updates it.
- Isolated Blender test-suite with 27 tests and reproducible `.3dm` fixtures.
- Build script for the Blender distribution package.

### Changed

- Adapted the code to `rhino3dm 9` API changes:
  - `ObjectAttributes.ObjectId` (was `.Id`)
  - `Layer.IsVisible` (was `.Visible`)
  - unit conversion table (removed `UnitSystem.UnitScale`)
  - annotation enums, plane helpers, leader points and line construction
  - `RenderMaterials` (replaces `RenderContent`) and material helpers
- Layers and views containers are now created inside each import instead of
  being looked up globally by collection name.
- Re-importing a mesh clears old UV layers and the `RhinoColor` attribute before
  rebuilding it.
- Skip annotations that cannot be converted instead of aborting the import.

### Known limitations

- Dimension annotations that depended on the removed rhino3dm 8 convenience
  helpers are skipped on rhino3dm 9.2; text and leader annotations work.
- Complex RDK materials and embedded textures still need validation with real
  Rhino 8/9 sample files.
- Automated tests have been run with Blender 5.2.6 LTS (Windows x64).
