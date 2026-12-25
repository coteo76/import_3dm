"""Blender-side tests for the import_3dm fork.

Run with scripts/test_extension.py. Tests use only the standard library
(unittest) plus Blender's bpy/bmesh and the bundled rhino3dm.
"""
import math
import os
import unittest

import bpy
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")
UNITS = os.path.join(HERE, "units")

GEOMETRY_TYPES = {"MESH", "CURVE", "SURFACE", "FONT", "CURVES", "POINTCLOUD", "META"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def clear_scene():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for col in list(bpy.data.collections):
        bpy.data.collections.remove(col)
    for mat in list(bpy.data.materials):
        try:
            bpy.data.materials.remove(mat)
        except Exception:
            pass
    for datablocks in (bpy.data.meshes, bpy.data.curves, bpy.data.cameras, bpy.data.lights):
        for block in list(datablocks):
            try:
                datablocks.remove(block)
            except Exception:
                pass
    bpy.context.scene.unit_settings.scale_length = 1.0
    bpy.context.view_layer.update()


def import_file(filename, base=FIXTURES, **options):
    result = bpy.ops.import_3dm.some_data(filepath=os.path.join(base, filename), **options)
    if result != {'FINISHED'}:
        raise AssertionError(f"Import of {filename} returned {result}")
    return result


def mesh_names():
    return {obj.name for obj in bpy.data.objects if obj.type == 'MESH'}


def _hidden_collection_names():
    hidden = set()

    def walk(collection, parent_hidden):
        is_hidden = parent_hidden or collection.hide_viewport
        if is_hidden:
            hidden.add(collection.name)
        for child in collection.children:
            walk(child, is_hidden)

    for top in bpy.context.scene.collection.children:
        walk(top, False)
    return hidden


def world_bounds():
    """World-space bounds of visible evaluated geometry, including instances."""
    bpy.context.view_layer.update()
    hidden = _hidden_collection_names()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mn = [math.inf] * 3
    mx = [-math.inf] * 3
    found = False
    for inst in depsgraph.object_instances:
        obj = inst.object
        if obj.type not in GEOMETRY_TYPES:
            continue
        original = obj.original
        if not inst.is_instance:
            collections = [c.name for c in original.users_collection]
            if collections and all(name in hidden for name in collections):
                continue
        for corner in obj.bound_box:
            p = inst.matrix_world @ Vector(corner)
            for axis in range(3):
                mn[axis] = min(mn[axis], p[axis])
                mx[axis] = max(mx[axis], p[axis])
            found = True
    if not found:
        raise AssertionError("No visible geometry to measure")
    return Vector(mn), Vector(mx)


def world_pos(obj):
    return tuple(round(v, 3) for v in obj.matrix_world.translation)


class Import3dmTestCase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        clear_scene()

    def assertVec(self, actual, expected, places=3):
        self.assertEqual(len(actual), 3)
        for a, e in zip(actual, expected):
            self.assertAlmostEqual(a, e, places=places)

    def assertBounds(self, expected_min, expected_max, places=3):
        mn, mx = world_bounds()
        self.assertVec(tuple(mn), expected_min, places=places)
        self.assertVec(tuple(mx), expected_max, places=places)


# ---------------------------------------------------------------------------
# Rhino 8/9 and rhino3dm 9
# ---------------------------------------------------------------------------

class TestRhinoVersions(Import3dmTestCase):
    def test_rhino_8_and_9_files(self):
        import rhino3dm
        version = tuple(int(part) for part in rhino3dm.__version__.split(".")[:2])
        self.assertGreaterEqual(version, (9, 2), "The extension must bundle rhino3dm 9.2+")

        for filename in ("rhino8_probe.3dm", "rhino9_probe.3dm"):
            with self.subTest(file=filename):
                clear_scene()
                import_file(filename)
                meshes = [obj for obj in bpy.data.objects if obj.type == 'MESH']
                self.assertEqual(len(meshes), 1)
                probe = meshes[0]
                self.assertEqual(probe.name, "VersionProbe")
                self.assertEqual(len(probe.data.vertices), 8)
                self.assertEqual(len(probe.data.polygons), 6)
                self.assertVec(tuple(probe.dimensions), (1.0, 1.0, 1.0))

    def test_existing_unit_fixtures(self):
        for filename in (
            "boxes_in_cm.3dm", "boxes_in_ft.3dm", "boxes_in_in.3dm",
            "boxes_in_m.3dm", "boxes_in_mm.3dm",
        ):
            with self.subTest(file=filename):
                clear_scene()
                import_file(filename, base=UNITS)
                meshes = [obj for obj in bpy.data.objects if obj.type == 'MESH']
                self.assertGreater(len(meshes), 0, f"No meshes imported from {filename}")

    def test_materials_fixture_imports(self):
        import_file("materials.3dm")
        obj = bpy.data.objects.get("PaintedMesh")
        self.assertIsNotNone(obj)
        self.assertEqual(obj.type, 'MESH')
        self.assertEqual(len(obj.data.polygons), 6)
        self.assertGreaterEqual(len(obj.material_slots), 1)


# ---------------------------------------------------------------------------
# Layers: filtering, duplicates and per-file isolation
# ---------------------------------------------------------------------------

class TestLayers(Import3dmTestCase):
    ALL_MESHES = {
        "WallMesh", "ExteriorMesh", "FloorMesh", "TableMesh",
        "HiddenLayerMesh", "HiddenOnWalls",
    }

    @staticmethod
    def _all_descendant_collections(collection):
        result = []
        for child in collection.children:
            result.append(child)
            result.extend(TestLayers._all_descendant_collections(child))
        return result

    def _layer_container(self, top):
        containers = [c for c in top.children if c.get("rh_kind") == "layer_container"]
        self.assertEqual(len(containers), 1)
        return containers[0]

    def test_layers_as_collections(self):
        import_file("layers_v8.3dm", import_layers_as_empties=False)
        top = bpy.data.collections["layers_v8"]
        layers_col = self._layer_container(top)
        layer_cols = self._all_descendant_collections(layers_col)
        self.assertEqual(
            {c.name for c in layer_cols},
            {"Walls", "Exterior", "Floors", "Furniture", "Hidden"},
        )
        self.assertEqual(mesh_names(), self.ALL_MESHES)
        owners = {
            name: [c.name for c in bpy.data.objects[name].users_collection]
            for name in ("WallMesh", "ExteriorMesh", "FloorMesh", "TableMesh", "HiddenLayerMesh")
        }
        self.assertEqual(owners["WallMesh"], ["Walls"])
        self.assertEqual(owners["ExteriorMesh"], ["Exterior"])
        self.assertEqual(owners["FloorMesh"], ["Floors"])
        self.assertEqual(owners["TableMesh"], ["Furniture"])
        self.assertEqual(owners["HiddenLayerMesh"], ["Hidden"])
        walls_col = next(c for c in layer_cols if c.name == "Walls")
        self.assertIn("Exterior", {c.name for c in walls_col.children})
        exterior_col = next(c for c in layer_cols if c.name == "Exterior")
        # Exterior is nested under Walls, not a direct child of the Layers container.
        self.assertEqual([c.name for c in layers_col.children if c.name == "Exterior"], [])

    def test_layer_filter_matches_names_paths_and_wildcards(self):
        cases = [
            ("Walls", {"WallMesh", "ExteriorMesh"}),
            ("Floors", {"FloorMesh"}),
            ("Walls, Floors", {"WallMesh", "ExteriorMesh", "FloorMesh"}),
            ("walls", {"WallMesh", "ExteriorMesh"}),  # case-insensitive
            ("Exterior", {"ExteriorMesh"}),
            ("Walls::Exterior", {"ExteriorMesh"}),
            ("Walls/*", {"ExteriorMesh"}),
            ("*Floor*", {"FloorMesh"}),
        ]
        for pattern, expected in cases:
            with self.subTest(pattern=pattern):
                clear_scene()
                import_file(
                    "layers_v8.3dm",
                    import_layers_filter=True,
                    import_layer_names=pattern,
                    import_hidden_objects=False,
                )
                self.assertEqual(mesh_names(), expected)

    def test_layer_filter_preserves_parent_hierarchy(self):
        import_file(
            "layers_v8.3dm",
            import_layers_filter=True,
            import_layer_names="Walls::Exterior",
            import_hidden_objects=False,
        )
        self.assertEqual(mesh_names(), {"ExteriorMesh"})
        exterior_mesh = bpy.data.objects["ExteriorMesh"]
        exterior = bpy.data.objects["Exterior"]
        walls = bpy.data.objects["Walls"]
        self.assertEqual(exterior_mesh.parent, exterior)
        self.assertEqual(exterior.parent, walls)
        self.assertIsNone(walls.parent)
        # The parent layer exists as a container but has no direct objects.
        self.assertEqual({o.name for o in bpy.data.objects if o.parent == walls}, {"Exterior"})

    def test_layer_filter_edge_cases(self):
        # No match: nothing imported, no error.
        import_file(
            "layers_v8.3dm",
            import_layers_filter=True,
            import_layer_names="DoesNotExist",
            import_hidden_objects=False,
        )
        self.assertEqual(mesh_names(), set())
        self.assertEqual(len(bpy.data.objects), 0)

        # Filter enabled with an empty list means "all layers".
        clear_scene()
        import_file("layers_v8.3dm", import_layers_filter=True, import_layer_names="")
        self.assertEqual(mesh_names(), self.ALL_MESHES)

        # Filter disabled ignores the text field.
        clear_scene()
        import_file("layers_v8.3dm", import_layers_filter=False, import_layer_names="Floors")
        self.assertEqual(mesh_names(), self.ALL_MESHES)

    def test_hidden_layer_and_object_options(self):
        import_file("layers_v8.3dm", import_hidden_layers=False)
        self.assertEqual(mesh_names(), self.ALL_MESHES - {"HiddenLayerMesh"})

        clear_scene()
        import_file("layers_v8.3dm", import_hidden_objects=False)
        self.assertEqual(mesh_names(), self.ALL_MESHES - {"HiddenOnWalls"})

    def test_duplicate_layer_names_in_one_file_as_empties(self):
        import_file("duplicate_layers.3dm")
        self.assertEqual(mesh_names(), {"Wall_ZoneA", "Wall_ZoneB", "Wall_Root"})
        zone_a = bpy.data.objects["Wall_ZoneA"].parent
        zone_b = bpy.data.objects["Wall_ZoneB"].parent
        root = bpy.data.objects["Wall_Root"].parent
        self.assertEqual(len({zone_a.name, zone_b.name, root.name}), 3)
        self.assertEqual({zone_a.name, zone_b.name, root.name}, {"Walls", "Walls.001", "Walls.002"})
        self.assertEqual(zone_a.parent.name, "Zone A")
        self.assertEqual(zone_b.parent.name, "Zone B")
        self.assertIsNone(root.parent)

    def test_duplicate_layer_names_in_one_file_as_collections(self):
        import_file("duplicate_layers.3dm", import_layers_as_empties=False)
        top = bpy.data.collections["duplicate_layers"]
        layers_col = self._layer_container(top)
        layer_cols = self._all_descendant_collections(layers_col)
        walls_cols = [c for c in layer_cols if c.name.startswith("Walls")]
        self.assertEqual(len(walls_cols), 3)
        self.assertEqual(len({c.name for c in walls_cols}), 3)
        owners = {
            name: bpy.data.objects[name].users_collection[0].name
            for name in ("Wall_ZoneA", "Wall_ZoneB", "Wall_Root")
        }
        self.assertEqual(len(set(owners.values())), 3)
        zone_a = next(c for c in layer_cols if c.name == "Zone A")
        self.assertIn(owners["Wall_ZoneA"], {c.name for c in zone_a.children})
        zone_b = next(c for c in layer_cols if c.name == "Zone B")
        self.assertIn(owners["Wall_ZoneB"], {c.name for c in zone_b.children})
        self.assertIn(owners["Wall_Root"], {c.name for c in layers_col.children})

    def test_same_guids_in_two_files_stay_separate(self):
        import_file("layers_v8.3dm")
        import_file("layers_v9.3dm")

        top8 = bpy.data.collections["layers_v8"]
        top9 = bpy.data.collections["layers_v9"]
        scene_children = {c.name for c in bpy.context.scene.collection.children}
        self.assertIn("layers_v8", scene_children)
        self.assertIn("layers_v9", scene_children)

        objs8 = set(top8.all_objects)
        objs9 = set(top9.all_objects)
        self.assertTrue(objs8.isdisjoint(objs9), "Objects are shared between two imports")
        self.assertEqual(len(objs8), 11)  # 6 meshes + 5 layer empties
        self.assertEqual(len(objs9), 11)

        meshes8 = [o for o in objs8 if o.type == 'MESH']
        meshes9 = [o for o in objs9 if o.type == 'MESH']
        self.assertEqual(len(meshes8), 6)
        self.assertEqual(len(meshes9), 6)
        self.assertTrue({o.name for o in meshes8}.isdisjoint({o.name for o in meshes9}))
        self.assertTrue({o.data for o in meshes8}.isdisjoint({o.data for o in meshes9}))
        self.assertEqual(len(bpy.data.meshes), 12)

        for top in (top8, top9):
            layer_containers = [c for c in top.children if c.get("rh_kind") == "layer_container"]
            self.assertEqual(len(layer_containers), 1)
            self.assertEqual(len([o for o in top.all_objects if o.type == 'EMPTY']), 5)

    def test_reimport_same_file_updates_instead_of_duplicating(self):
        import_file("layers_v8.3dm")
        import_file("layers_v9.3dm")
        before = {
            "objects": set(bpy.data.objects.keys()),
            "collections": set(bpy.data.collections.keys()),
            "meshes": set(bpy.data.meshes.keys()),
        }

        import_file("layers_v8.3dm")

        self.assertEqual(set(bpy.data.objects.keys()), before["objects"])
        self.assertEqual(set(bpy.data.collections.keys()), before["collections"])
        self.assertEqual(set(bpy.data.meshes.keys()), before["meshes"])
        self.assertEqual(len(bpy.data.collections["layers_v8"].all_objects), 11)


# ---------------------------------------------------------------------------
# Blocks
# ---------------------------------------------------------------------------

class TestBlocks(Import3dmTestCase):
    LINKED_POSITIONS = {
        "LeafMesh": (5.0, 0.0, 0.0),
        "LeafMesh.001": (-3.0, 4.0, 0.0),
        "LeafMesh.002": (0.0, 10.0, 2.0),
        "NestedMesh": (0.0, 10.0, 0.0),
    }

    def test_collection_instances_default(self):
        import_file("blocks.3dm")
        top = bpy.data.collections["blocks"]
        inst_defs = [c for c in top.children if c.name == "Instance Definitions"]
        self.assertEqual(len(inst_defs), 1)
        self.assertTrue(inst_defs[0].hide_viewport)
        self.assertTrue(inst_defs[0].hide_render)
        self.assertEqual(
            {c.name for c in inst_defs[0].children},
            {"LeafBlock", "NestedBlock", "UnusedBlock"},
        )

        top_level = [
            obj for obj in bpy.data.objects
            if obj.instance_collection is not None and obj.parent and obj.parent.name == "Blocks"
        ]
        self.assertEqual(len(top_level), 3)
        self.assertEqual({o.instance_collection.name for o in top_level}, {"LeafBlock", "NestedBlock"})
        self.assertEqual(
            sorted(world_pos(o) for o in top_level),
            sorted([(5.0, 0.0, 0.0), (-3.0, 4.0, 0.0), (0.0, 10.0, 0.0)]),
        )

        # Definition geometry lives inside the hidden definition collections.
        leaf = bpy.data.objects["LeafMesh"]
        self.assertEqual([c.name for c in leaf.users_collection], ["LeafBlock"])
        nested = bpy.data.objects["NestedMesh"]
        self.assertEqual([c.name for c in nested.users_collection], ["NestedBlock"])

    def test_linked_duplicates(self):
        import_file("blocks.3dm", import_instances_as_linked_duplicates=True)

        self.assertNotIn("Instance Definitions", bpy.data.collections)
        self.assertNotIn("UnusedBlock", bpy.data.collections)
        self.assertNotIn("UnusedMesh", bpy.data.objects)
        self.assertFalse(any(
            obj.type == 'EMPTY' and obj.instance_collection is not None
            for obj in bpy.data.objects
        ))

        meshes = {obj.name: obj for obj in bpy.data.objects if obj.type == 'MESH'}
        self.assertEqual(set(meshes), set(self.LINKED_POSITIONS))
        for name, expected_pos in self.LINKED_POSITIONS.items():
            obj = meshes[name]
            self.assertVec(world_pos(obj), expected_pos)
            self.assertEqual(obj.parent.name, "Blocks")
            self.assertEqual(len(obj.data.polygons), 6)

        leaf_copies = [meshes[name] for name in ("LeafMesh", "LeafMesh.001", "LeafMesh.002")]
        self.assertEqual(len({obj.data for obj in leaf_copies}), 1, "Leaf copies do not share mesh data")
        self.assertNotEqual(meshes["NestedMesh"].data, meshes["LeafMesh"].data)
        self.assertEqual(len(bpy.data.meshes), 2)

        # Editing the shared mesh is visible on every linked duplicate.
        target = leaf_copies[0].data
        original_x = target.vertices[0].co.x
        target.vertices[0].co.x = original_x + 1.0
        self.assertTrue(all(obj.data == target for obj in leaf_copies))
        self.assertTrue(all(obj.data.vertices[0].co.x == original_x + 1.0 for obj in leaf_copies))

        # Templates are gone; only the 4 copies and the Blocks layer empty remain.
        self.assertEqual(len(bpy.data.objects), 5)

    def test_origin_with_nested_blocks(self):
        for linked in (False, True):
            with self.subTest(linked_duplicates=linked):
                clear_scene()
                import_file(
                    "blocks.3dm",
                    import_instances_as_linked_duplicates=linked,
                    import_origin_mode="CENTER",
                )
                self.assertBounds((-4.5, -5.5, -1.5), (4.5, 5.5, 1.5))
                if linked:
                    meshes = {obj.name: obj for obj in bpy.data.objects if obj.type == 'MESH'}
                    self.assertVec(world_pos(meshes["LeafMesh"]), (3.5, -5.5, -1.5))
                    self.assertVec(world_pos(meshes["NestedMesh"]), (-1.5, 4.5, -1.5))
                    self.assertVec(world_pos(meshes["LeafMesh.002"]), (-1.5, 4.5, 0.5))


# ---------------------------------------------------------------------------
# Placement / origin
# ---------------------------------------------------------------------------

class TestOriginModes(Import3dmTestCase):
    def _top_instance_empty(self):
        empties = [
            obj for obj in bpy.data.objects
            if obj.type == 'EMPTY' and obj.instance_collection is not None and obj.parent
            and obj.parent.name == "Site"
        ]
        self.assertEqual(len(empties), 1)
        return empties[0]

    def test_keep_rhino_coordinates(self):
        import_file("placement.3dm")
        self.assertBounds((100.0, 200.0, 0.0), (112.0, 222.0, 13.0))
        self.assertVec(world_pos(bpy.data.objects["MainMass"]), (0.0, 0.0, 0.0))
        self.assertVec(world_pos(self._top_instance_empty()), (110.0, 220.0, 0.0))

    def test_center_bounding_box_collection_instances(self):
        import_file("placement.3dm", import_origin_mode="CENTER")
        self.assertBounds((-6.0, -11.0, -6.5), (6.0, 11.0, 6.5))
        self.assertVec(world_pos(bpy.data.objects["MainMass"]), (-106.0, -211.0, -6.5))
        self.assertVec(world_pos(self._top_instance_empty()), (4.0, 9.0, -6.5))

    def test_center_xy_ground_z_collection_instances(self):
        import_file("placement.3dm", import_origin_mode="GROUND")
        self.assertBounds((-6.0, -11.0, 0.0), (6.0, 11.0, 13.0))
        self.assertVec(world_pos(bpy.data.objects["MainMass"]), (-106.0, -211.0, 0.0))
        self.assertVec(world_pos(self._top_instance_empty()), (4.0, 9.0, 0.0))

    def test_center_bounding_box_linked_duplicates(self):
        import_file(
            "placement.3dm",
            import_instances_as_linked_duplicates=True,
            import_origin_mode="CENTER",
        )
        self.assertBounds((-6.0, -11.0, -6.5), (6.0, 11.0, 6.5))
        self.assertVec(world_pos(bpy.data.objects["MainMass"]), (-106.0, -211.0, -6.5))
        self.assertVec(world_pos(bpy.data.objects["PillarMesh"]), (4.0, 9.0, -6.5))

    def test_center_xy_ground_z_linked_duplicates(self):
        import_file(
            "placement.3dm",
            import_instances_as_linked_duplicates=True,
            import_origin_mode="GROUND",
        )
        self.assertBounds((-6.0, -11.0, 0.0), (6.0, 11.0, 13.0))
        self.assertVec(world_pos(bpy.data.objects["MainMass"]), (-106.0, -211.0, 0.0))
        self.assertVec(world_pos(bpy.data.objects["PillarMesh"]), (4.0, 9.0, 0.0))

    def test_empty_filtered_import_with_origin_mode_does_not_fail(self):
        import_file(
            "layers_v8.3dm",
            import_layers_filter=True,
            import_layer_names="Missing",
            import_origin_mode="CENTER",
        )
        self.assertEqual(len(bpy.data.objects), 0)


# ---------------------------------------------------------------------------
# N-gons (coplanar face merging)
# ---------------------------------------------------------------------------

class TestNgons(Import3dmTestCase):
    def test_default_keeps_original_topology(self):
        import_file("ngons.3dm")
        grid = bpy.data.objects["PlanarGrid"].data
        folded = bpy.data.objects["FoldedPair"].data
        cube = bpy.data.objects["PlainCube"].data
        self.assertEqual(len(grid.vertices), 16)
        self.assertEqual(len(grid.polygons), 9)
        self.assertEqual(len(folded.polygons), 2)
        self.assertEqual(len(cube.polygons), 6)

    def test_merge_coplanar_faces_creates_ngons_and_keeps_uvs(self):
        import_file("ngons.3dm", merge_coplanar_faces=True)
        grid = bpy.data.objects["PlanarGrid"].data
        folded = bpy.data.objects["FoldedPair"].data
        cube = bpy.data.objects["PlainCube"].data

        self.assertEqual(len(grid.polygons), 1)
        # Collinear perimeter vertices are dissolved as well, so the nine
        # quads become one four-corner n-gon (a quad in this fixture).
        self.assertEqual(len(grid.polygons[0].vertices), 4)
        self.assertEqual(len(grid.vertices), 4)

        # 10 degree fold is above the default 1 degree limit.
        self.assertEqual(len(folded.polygons), 2)
        # Cube faces meet at 90 degrees, so they stay separate quads.
        self.assertEqual(len(cube.polygons), 6)
        self.assertTrue(all(len(p.vertices) == 4 for p in cube.polygons))

        self.assertIn("RhinoUVMap", grid.uv_layers)
        uv_layer = grid.uv_layers["RhinoUVMap"]
        self.assertEqual(len(uv_layer.data), len(grid.loops))
        uvs = {(round(item.uv[0], 3), round(item.uv[1], 3)) for item in uv_layer.data}
        self.assertIn((0.0, 0.0), uvs)
        self.assertIn((1.0, 1.0), uvs)
        self.assertTrue(all(0.0 <= u <= 1.0 and 0.0 <= v <= 1.0 for u, v in uvs))

    def test_angle_limit_controls_merging(self):
        import_file(
            "ngons.3dm",
            merge_coplanar_faces=True,
            merge_coplanar_angle=math.radians(20.0),
        )
        self.assertEqual(len(bpy.data.objects["PlanarGrid"].data.polygons), 1)
        # The 10 degree fold is now below the 20 degree limit.
        self.assertEqual(len(bpy.data.objects["FoldedPair"].data.polygons), 1)
        # The 90 degree cube edges still stay separate.
        cube = bpy.data.objects["PlainCube"].data
        self.assertEqual(len(cube.polygons), 6)
        self.assertTrue(all(len(p.vertices) == 4 for p in cube.polygons))

    def test_reimport_rebuilds_mesh_without_duplicate_uv_layers(self):
        import_file("ngons.3dm")
        self.assertEqual(len(bpy.data.objects["PlanarGrid"].data.polygons), 9)

        import_file("ngons.3dm", merge_coplanar_faces=True)
        grid_obj = bpy.data.objects["PlanarGrid"]
        grid = grid_obj.data
        self.assertEqual(len(grid.polygons), 1)
        self.assertEqual(len(grid.polygons[0].vertices), 4)
        self.assertEqual(len(grid.uv_layers), 1)
        self.assertEqual(len(grid.uv_layers["RhinoUVMap"].data), len(grid.loops))
        self.assertEqual(len(bpy.data.objects), len([o for o in bpy.data.objects]))
        self.assertEqual(len(mesh_names()), 3)


# ---------------------------------------------------------------------------
# Annotations
# ---------------------------------------------------------------------------

class TestAnnotations(Import3dmTestCase):
    def test_text_and_leader_import_and_unsupported_dimension_is_skipped(self):
        import_file("annotations.3dm")
        self.assertIn("LabelText", bpy.data.objects)
        self.assertIn("LeaderNote", bpy.data.objects)
        self.assertEqual(bpy.data.objects["LabelText"].type, 'CURVE')
        self.assertEqual(bpy.data.objects["LeaderNote"].type, 'CURVE')
        fonts = {obj.name for obj in bpy.data.objects if obj.type == 'FONT'}
        self.assertEqual(fonts, {"TXTLabelText", "TXTLeaderNote"})
        # LinearDimension helpers still use the rhino3dm 8.x API and are skipped.
        self.assertNotIn("LinearDim", bpy.data.objects)

    def test_disable_annotations(self):
        import_file("annotations.3dm", import_annotations=False)
        self.assertEqual(mesh_names(), set())
        self.assertFalse(any(obj.type in {'FONT', 'CURVE'} for obj in bpy.data.objects))


if __name__ == "__main__":
    unittest.main()
