# Changelog

## 0.1.0 (2026-12-25)

Personal fork of `jesterKing/import_3dm` based on upstream `0.0.18`.

### Added

- Support for Rhino 8 and Rhino 9 `.3dm` files via bundled `rhino3dm 9.2.0`.
- Blender 5.1+ package using `cp312-abi3` wheels, alongside a Blender 4.2–5.0
  package using `cp311` wheels.
- Block import mode *Linked Duplicates* (nested blocks, shared mesh data).
- Layer filtering by name, full path and wildcards, including sublayers.
- Placement options: keep coordinates, center bounding box, center XY/ground Z.
- Option to merge coplanar faces of imported meshes into n-gons with an angle
  limit.
- Per-file scoping of layers, objects and mesh data, so files with identical
  layer names or GUIDs stay separate; re-importing the same file updates it.
- Isolated Blender test-suite with 27 tests and reproducible `.3dm` fixtures.
- Build script for both distribution packages.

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
  The Blender 4.2–5.0 package builds and validates but is not covered by the
  last test run.
