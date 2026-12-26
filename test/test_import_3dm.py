"""Blender-side tests for the import_3dm fork.

Run with scripts/test_extension.py. Tests use only the standard library
(unittest) plus Blender's bpy/bmesh and the bundled rhino3dm.
"""
import json
import math
import os
import shutil
import tempfile
import unittest

import bpy
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")
SNAPSHOT_FIXTURES = os.path.join(FIXTURES, "snapshots")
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
    for action in list(bpy.data.actions):
        try:
            bpy.data.actions.remove(action)
        except Exception:
            pass
    scene = bpy.context.scene
    for marker in list(scene.timeline_markers):
        scene.timeline_markers.remove(marker)
    if "import_3dm_snapshot_markers" in scene:
        del scene["import_3dm_snapshot_markers"]
    scene.camera = None
    scene.frame_start = 1
    scene.frame_end = 250
    scene.frame_set(1)
    scene.unit_settings.scale_length = 1.0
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

    def _material_module(self):
        import sys
        return next(
            module for name, module in sys.modules.items()
            if name == "import_3dm.converters.material"
            or name.endswith(".import_3dm.converters.material")
        )

    def _render_mesh_module(self):
        import sys
        return next(
            module for name, module in sys.modules.items()
            if name == "import_3dm.converters.render_mesh"
            or name.endswith(".import_3dm.converters.render_mesh")
        )

    @staticmethod
    def _srgb_eotf(values):
        result = []
        for value in values:
            if value <= 0.04045:
                result.append(value / 12.92)
            else:
                result.append(((value + 0.055) / 1.055) ** 2.4)
        return tuple(result)

    def test_pbr_material_fixture_imports_from_rhino(self):
        import_file("materials_pbr.3dm")
        obj = bpy.data.objects.get("PBRCube")
        self.assertIsNotNone(obj)
        self.assertEqual(obj.type, 'MESH')
        self.assertEqual(len(obj.data.polygons), 6)

        material = bpy.data.materials.get("PBR Red")
        self.assertIsNotNone(material)
        # Render material type rcm-basic-material, diffuse stored as Color4f
        # (200, 40, 30) in sRGB; Blender expects linear values.
        expected = self._srgb_eotf((200 / 255.0, 40 / 255.0, 30 / 255.0))
        for actual, target in zip(material.diffuse_color[:3], expected):
            self.assertAlmostEqual(actual, target, places=3)
        self.assertIsNotNone(material.node_tree)
        principled = next(
            node for node in material.node_tree.nodes
            if node.bl_idname == 'ShaderNodeBsdfPrincipled'
        )
        base_color = principled.inputs["Base Color"].default_value
        for actual, target in zip(base_color[:3], expected):
            self.assertAlmostEqual(actual, target, places=3)

    def test_typed_material_parameters_and_pbr_handler(self):
        import sys
        material_module = self._material_module()

        class FakeColor:
            R, G, B, A = 0.8, 0.2, 0.1, 1.0

        class FakeRenderMaterial:
            TypeName = '5a8d7b9b-cdc9-49de-8c16-2ef64fb097ab'
            Name = "Fake PBR"

            def __init__(self, params):
                self.params = params

            def GetParameter(self, name):
                return self.params.get(name)

            def FindChild(self, name):
                return None

        params = {
            "pbr-base-color": FakeColor(),
            "pbr-emission": (0.1, 0.2, 0.3, 1.0),
            "pbr-metallic": 0.25,
            "pbr-roughness": b"0.4",
            "pbr-opacity": 1.0,
            "pbr-opacity-ior": 1.5,
            "pbr-opacity-roughness": 0.0,
            "pbr-specular": 0.5,
            "pbr-alpha": 1.0,
            "emission-multiplier": 2.0,
            "flag_true": True,
            "flag_str": "true",
            "flag_bytes": b"1",
            "flag_false": "false",
        }
        fake = FakeRenderMaterial(params)
        expected_base = self._srgb_eotf((0.8, 0.2, 0.1, 1.0))
        expected_emission = self._srgb_eotf((0.1, 0.2, 0.3, 1.0))

        for actual, target in zip(material_module.get_color_field(fake, "pbr-base-color"), expected_base):
            self.assertAlmostEqual(actual, target, places=5)
        for actual, target in zip(material_module.get_color_field(fake, "pbr-emission"), expected_emission):
            self.assertAlmostEqual(actual, target, places=5)
        # Legacy 8.x string, text bytes and raw 8-bit bytes colour values.
        legacy = FakeRenderMaterial({"c": "0.8, 0.2, 0.1, 1.0"})
        for actual, target in zip(material_module.get_color_field(legacy, "c"), expected_base):
            self.assertAlmostEqual(actual, target, places=5)
        text_bytes = FakeRenderMaterial({"c": b"0.8, 0.2, 0.1, 1.0"})
        for actual, target in zip(material_module.get_color_field(text_bytes, "c"), expected_base):
            self.assertAlmostEqual(actual, target, places=5)
        raw_bytes = FakeRenderMaterial({"c": bytes((255, 128, 0, 255))})
        raw_expected = self._srgb_eotf((1.0, 128 / 255.0, 0.0, 1.0))
        for actual, target in zip(material_module.get_color_field(raw_bytes, "c"), raw_expected):
            self.assertAlmostEqual(actual, target, places=5)

        self.assertAlmostEqual(material_module.get_float_field(fake, "pbr-metallic"), 0.25)
        self.assertAlmostEqual(material_module.get_float_field(fake, "pbr-roughness"), 0.4)
        self.assertAlmostEqual(material_module.get_float_field(legacy, "missing", 0.75), 0.75)
        self.assertTrue(material_module.get_bool_field(fake, "flag_true"))
        self.assertTrue(material_module.get_bool_field(fake, "flag_str"))
        self.assertTrue(material_module.get_bool_field(fake, "flag_bytes"))
        self.assertFalse(material_module.get_bool_field(fake, "flag_false"))
        self.assertFalse(material_module.get_bool_field(fake, "missing"))
        self.assertIsInstance(material_module.hash_rendermaterial(fake), int)

        blmat = bpy.data.materials.new("Fake PBR")
        material_module.pbr_material(fake, blmat)
        principled = next(
            node for node in blmat.node_tree.nodes
            if node.bl_idname == 'ShaderNodeBsdfPrincipled'
        )
        for actual, target in zip(principled.inputs["Base Color"].default_value[:3], expected_base[:3]):
            self.assertAlmostEqual(actual, target, places=4)
        # Only rdk-metal-material is metallic; PBR metallic must not create a metal.
        self.assertAlmostEqual(principled.inputs["Metallic"].default_value, 0.0, places=4)
        self.assertAlmostEqual(
            principled.inputs["Specular IOR Level"].default_value, 0.5, places=4)
        self.assertAlmostEqual(principled.inputs["Roughness"].default_value, 0.4, places=4)

    def test_basic_material_reflectivity_is_specular_not_metallic(self):
        material_module = self._material_module()

        class FakeBasicMaterial:
            def __init__(self, params):
                self.params = params

            def GetParameter(self, name):
                return self.params.get(name)

            def FindChild(self, name):
                return None

        params = {
            "diffuse": (0.94, 0.94, 0.94, 1.0),
            "transparency-color": (0.0, 0.0, 0.0, 1.0),
            "reflectivity-color": (1.0, 1.0, 1.0, 1.0),
            "reflectivity": 1.0,
            "polish-amount": 0.85,
            "fresnel-enabled": True,
            "transparency": 0.0,
            "emission": (0.0, 0.0, 0.0, 1.0),
        }
        blmat = bpy.data.materials.new("Fake ABS basic")
        material_module.rcm_basic_material(FakeBasicMaterial(params), blmat)
        principled = next(
            node for node in blmat.node_tree.nodes
            if node.bl_idname == 'ShaderNodeBsdfPrincipled')
        self.assertAlmostEqual(principled.inputs["Metallic"].default_value, 0.0, places=4)
        self.assertAlmostEqual(
            principled.inputs["Specular IOR Level"].default_value, 1.0, places=4)
        self.assertAlmostEqual(principled.inputs["Roughness"].default_value, 0.15, places=4)
        self.assertAlmostEqual(principled.inputs["IOR"].default_value, 1.5, places=4)
        self.assertAlmostEqual(
            principled.inputs["Emission Strength"].default_value, 0.0, places=4)

        # Emission exposed by rcm-basic-material uses Principled emission inputs.
        emissive_params = dict(params, emission=(0.2, 0.4, 0.6, 1.0))
        blmat_e = bpy.data.materials.new("Fake emissive basic")
        material_module.rcm_basic_material(FakeBasicMaterial(emissive_params), blmat_e)
        principled_e = next(
            node for node in blmat_e.node_tree.nodes
            if node.bl_idname == 'ShaderNodeBsdfPrincipled')
        expected_emission = self._srgb_eotf((0.2, 0.4, 0.6))
        for actual, target in zip(
                principled_e.inputs["Emission Color"].default_value[:3],
                expected_emission[:3]):
            self.assertAlmostEqual(actual, target, places=4)
        self.assertAlmostEqual(
            principled_e.inputs["Emission Strength"].default_value, 1.0, places=4)

        # Transparency uses transparency-color, not reflectivity-color.
        trans_params = dict(
            params,
            transparency=0.5,
            **{"transparency-color": (0.1, 0.2, 0.3, 1.0),
               "reflectivity-color": (1.0, 1.0, 1.0, 1.0)})
        blmat_t = bpy.data.materials.new("Fake transparent basic")
        material_module.rcm_basic_material(FakeBasicMaterial(trans_params), blmat_t)
        principled_t = next(
            node for node in blmat_t.node_tree.nodes
            if node.bl_idname == 'ShaderNodeBsdfPrincipled')
        expected_trans = self._srgb_eotf((0.1, 0.2, 0.3))
        for actual, target in zip(
                principled_t.inputs["Base Color"].default_value[:3],
                expected_trans[:3]):
            self.assertAlmostEqual(actual, target, places=4)

    def test_emission_material_rebuilds_stale_node_tree(self):
        material_module = self._material_module()

        class FakeEmissionMaterial:
            TypeName = 'rdk-emission-material'
            Name = "Emisivo"

            def GetParameter(self, name):
                return {
                    "color": (0.5, 0.25, 0.75, 1.0),
                    "intensity": 2.0,
                }.get(name)

            def FindChild(self, name):
                return None

        blmat = bpy.data.materials.new("Old Magenta Placeholder")
        old_plaster = material_module.PlasterWrapper(blmat)
        old_plaster.base_color = (1.0, 0.0, 1.0, 1.0)
        self.assertTrue(any(
            node.bl_idname == 'ShaderNodeBsdfDiffuse'
            for node in blmat.node_tree.nodes))

        material_module.harvest_from_rendercontent(
            None, FakeEmissionMaterial(), blmat)

        nodes = list(blmat.node_tree.nodes)
        outputs = [
            node for node in nodes
            if node.bl_idname == 'ShaderNodeOutputMaterial']
        self.assertEqual(len(outputs), 1)
        self.assertFalse(any(
            node.bl_idname == 'ShaderNodeBsdfDiffuse' for node in nodes))
        principled = next(
            node for node in nodes if node.bl_idname == 'ShaderNodeBsdfPrincipled')
        surface_links = outputs[0].inputs["Surface"].links
        self.assertEqual(len(surface_links), 1)
        self.assertEqual(surface_links[0].from_node, principled)
        expected = self._srgb_eotf((0.5, 0.25, 0.75))
        for actual, target in zip(
                principled.inputs["Emission Color"].default_value[:3], expected[:3]):
            self.assertAlmostEqual(actual, target, places=4)
        self.assertAlmostEqual(
            principled.inputs["Emission Strength"].default_value, 2.0, places=4)
        self.assertAlmostEqual(principled.inputs["Metallic"].default_value, 0.0, places=4)

    def test_emission_material_uses_principled_emission_inputs(self):
        material_module = self._material_module()

        class FakeColor:
            R, G, B, A = 0.6666667, 0.8392157, 0.9529412, 1.0

        class FakeEmissionMaterial:
            TypeName = 'rdk-emission-material'
            Name = "Metacrilato (EMISIVO 6500K)"

            def __init__(self, params):
                self.params = params

            def GetParameter(self, name):
                return self.params.get(name)

            def FindChild(self, name):
                return None

        fake = FakeEmissionMaterial({"color": FakeColor(), "intensity": 1.5})
        blmat = bpy.data.materials.new("Fake Emission")
        material_module.harvest_from_rendercontent(None, fake, blmat)
        self.assertIsNotNone(blmat.node_tree)
        nodes = list(blmat.node_tree.nodes)
        self.assertFalse(any(node.bl_idname == 'ShaderNodeEmission' for node in nodes))
        principled = next(
            node for node in nodes if node.bl_idname == 'ShaderNodeBsdfPrincipled')
        expected = self._srgb_eotf((0.6666667, 0.8392157, 0.9529412))
        for actual, target in zip(
                principled.inputs["Emission Color"].default_value[:3], expected[:3]):
            self.assertAlmostEqual(actual, target, places=4)
        self.assertAlmostEqual(
            principled.inputs["Emission Strength"].default_value, 1.5, places=4)
        for actual in principled.inputs["Base Color"].default_value[:3]:
            self.assertAlmostEqual(actual, 0.0, places=5)

        # Alternative parameter names used by other Rhino emission materials.
        fallback = FakeEmissionMaterial({
            "emission-color": (0.2, 0.4, 0.6, 1.0),
            "emission-multiplier": 2.0,
        })
        blmat2 = bpy.data.materials.new("Fake Emission Fallback")
        material_module.emission_material(fallback, blmat2)
        principled2 = next(
            node for node in blmat2.node_tree.nodes
            if node.bl_idname == 'ShaderNodeBsdfPrincipled')
        expected2 = self._srgb_eotf((0.2, 0.4, 0.6))
        for actual, target in zip(
                principled2.inputs["Emission Color"].default_value[:3], expected2[:3]):
            self.assertAlmostEqual(actual, target, places=4)
        self.assertAlmostEqual(
            principled2.inputs["Emission Strength"].default_value, 2.0, places=4)

    def test_cached_mapping_channel_uvs_override_rhino9_texture_coordinates(self):
        import rhino3dm as r3d
        render_mesh_module = self._render_mesh_module()
        mapping_channel = r3d.TextureProjectionModes.MappingChannel
        wcs = r3d.TextureProjectionModes.Wcs

        class FakeTransform:
            M00, M01, M03 = 2.0, 0.0, 0.5
            M10, M11, M13 = 0.0, 0.25, 1.0

        class FakeTexture:
            def __init__(self, projection, transform=None):
                self.ProjectionMode = projection
                self.UvwTransform = transform

        class FakeMaterial:
            def __init__(self, texture):
                self.texture = texture

            def GetBitmapTexture(self):
                return self.texture

        class FakeCached:
            Count = 2

            def TryGetAt(self, index):
                values = [(0.25, 0.5), (0.75, 1.0)]
                return (True, values[index][0], values[index][1], 0.0)

        class FakePoint:
            def __init__(self, x, y):
                self.X = x
                self.Y = y

        class FakeVertices:
            def __len__(self):
                return 2

        class FakeMesh:
            Vertices = FakeVertices()
            TextureCoordinates = [FakePoint(0.0, 0.0), FakePoint(0.15, 0.727)]

            def SetCachedTextureCoordinatesFromMaterial(self, model, object_id, material):
                pass

            def GetCachedTextureCoordinates(self, model, object_id, texture):
                return FakeCached()

        class FakeAttrs:
            ObjectId = "fake-object-id"

        model = object()
        mesh = FakeMesh()
        material = FakeMaterial(FakeTexture(mapping_channel, FakeTransform()))
        uvs = render_mesh_module._mesh_uvs(model, FakeAttrs(), mesh, material)
        expected = [(1.0, 1.125), (2.0, 1.25)]
        for actual, target in zip(uvs, expected):
            self.assertAlmostEqual(actual[0], target[0], places=5)
            self.assertAlmostEqual(actual[1], target[1], places=5)

        # WCS/OCS projections fall back to the mesh texture coordinates for now.
        mesh_fallback = FakeMesh()
        fallback = render_mesh_module._mesh_uvs(
            model, FakeAttrs(), mesh_fallback,
            FakeMaterial(FakeTexture(wcs, FakeTransform())))
        self.assertEqual(fallback, [(0.0, 0.0), (0.15, 0.727)])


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


# ---------------------------------------------------------------------------
# Curves (rhino3dm 9 ControlPoint compatibility)
# ---------------------------------------------------------------------------

class TestCurves(Import3dmTestCase):
    def test_arc_nurbs_line_polyline_and_polycurve_import(self):
        import_file("curves.3dm", import_named_views=False)
        for name in ("Arc", "Line", "Polyline", "CircleNurbs", "PolyCurve"):
            obj = bpy.data.objects.get(name)
            self.assertIsNotNone(obj, name)
            self.assertEqual(obj.type, 'CURVE', name)

        arc = bpy.data.objects["Arc"].data
        self.assertEqual(len(arc.splines), 1)
        spline = arc.splines[0]
        self.assertEqual(spline.type, 'NURBS')
        self.assertTrue(spline.use_bezier_u)
        self.assertFalse(spline.use_cyclic_u)
        arc_points = [
            (p.co[0], p.co[1], p.co[2], p.co[3]) for p in spline.points
        ]
        expected_arc = [
            (0.0, 0.0, 0.0, 1.0),
            (0.0, 1.0, 0.0, 0.70710678),
            (1.0, 1.0, 0.0, 1.0),
            (2.0, 1.0, 0.0, 0.70710678),
            (2.0, 0.0, 0.0, 1.0),
        ]
        self.assertEqual(len(arc_points), len(expected_arc))
        for actual, expected in zip(arc_points, expected_arc):
            for a, e in zip(actual, expected):
                self.assertAlmostEqual(a, e, places=5)

        circle = bpy.data.objects["CircleNurbs"].data
        self.assertEqual(len(circle.splines), 1)
        circle_spline = circle.splines[0]
        self.assertEqual(circle_spline.type, 'NURBS')
        self.assertTrue(circle_spline.use_cyclic_u)
        self.assertTrue(circle_spline.use_bezier_u)
        self.assertEqual(len(circle_spline.points), 8)
        circle_points = [
            (p.co[0], p.co[1], p.co[3]) for p in circle_spline.points
        ]
        expected_circle = [
            (6.0, 0.0, 1.0), (6.0, 1.0, 0.70710678), (5.0, 1.0, 1.0),
            (4.0, 1.0, 0.70710678), (4.0, 0.0, 1.0), (4.0, -1.0, 0.70710678),
            (5.0, -1.0, 1.0), (6.0, -1.0, 0.70710678),
        ]
        for actual, expected in zip(circle_points, expected_circle):
            for a, e in zip(actual, expected):
                self.assertAlmostEqual(a, e, places=5)

        line = bpy.data.objects["Line"].data.splines
        self.assertEqual(len(line), 1)
        self.assertEqual(len(line[0].points), 2)
        self.assertVec(tuple(line[0].points[0].co[:3]), (0.0, 2.0, 0.0))
        self.assertVec(tuple(line[0].points[1].co[:3]), (2.0, 2.0, 0.0))

        polyline = bpy.data.objects["Polyline"].data.splines
        self.assertEqual(len(polyline), 1)
        self.assertEqual(len(polyline[0].points), 3)
        self.assertVec(tuple(polyline[0].points[1].co[:3]), (1.0, 4.5, 0.0))

        polycurve = bpy.data.objects["PolyCurve"].data.splines
        self.assertEqual(len(polycurve), 2)
        self.assertEqual(polycurve[0].type, 'POLY')
        self.assertEqual(len(polycurve[0].points), 2)
        self.assertEqual(polycurve[1].type, 'NURBS')
        self.assertEqual(len(polycurve[1].points), 5)
        self.assertVec(tuple(polycurve[1].points[2].co[:3]), (1.5, 6.5, 0.0))

    def test_control_point_compatibility_helper(self):
        import sys
        curve_module = next(
            module for name, module in sys.modules.items()
            if name == "import_3dm.converters.curve" or name.endswith(".import_3dm.converters.curve")
        )

        class LegacyPoint:
            X, Y, Z, W = 1.0, 2.0, 3.0, 0.5

        class ModernPoint:
            X, Y, Z, Weight = 1.0, 2.0, 3.0, 0.5
            Location = type("Loc", (), {"X": 2.0, "Y": 4.0, "Z": 6.0})()

        legacy = curve_module._control_point_values(LegacyPoint())
        modern = curve_module._control_point_values(ModernPoint())
        for actual, expected in zip(legacy, (2.0, 4.0, 6.0, 0.5)):
            self.assertAlmostEqual(actual, expected)
        for actual, expected in zip(modern, (2.0, 4.0, 6.0, 0.5)):
            self.assertAlmostEqual(actual, expected)


# ---------------------------------------------------------------------------
# SubD (rhino3dm 9 CreateFromSubDControlNet signature)
# ---------------------------------------------------------------------------

class TestSubD(Import3dmTestCase):
    def test_subd_fixture_imports_with_control_mesh_and_texture_coordinates(self):
        import_file("subd.3dm", import_named_views=False)
        obj = bpy.data.objects.get("SubDBox")
        self.assertIsNotNone(obj)
        self.assertEqual(obj.type, 'MESH')
        mesh = obj.data
        self.assertEqual(len(mesh.vertices), 56)
        self.assertEqual(len(mesh.polygons), 54)
        self.assertTrue(all(len(polygon.vertices) == 4 for polygon in mesh.polygons))
        self.assertIn("RhinoUVMap", mesh.uv_layers)
        self.assertEqual(len(mesh.uv_layers["RhinoUVMap"].data), len(mesh.loops))
        self.assertEqual(len(mesh.loops), 216)

        modifiers = [modifier for modifier in obj.modifiers if modifier.name == "SubD"]
        self.assertEqual(len(modifiers), 1)
        self.assertEqual(modifiers[0].type, 'SUBSURF')
        self.assertEqual(modifiers[0].levels, 2)
        self.assertEqual(modifiers[0].render_levels, 2)
        self.assertEqual(modifiers[0].boundary_smooth, 'ALL')


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------

def _iter_action_fcurves(action):
    for layer in getattr(action, "layers", []):
        for strip in getattr(layer, "strips", []):
            for channelbag in getattr(strip, "channelbags", []):
                for fcurve in channelbag.fcurves:
                    yield fcurve


def _snapshot_module():
    import sys
    for name, module in sys.modules.items():
        if name == "import_3dm.snapshots" or name.endswith(".import_3dm.snapshots"):
            return module
    raise AssertionError("snapshot module not loaded")


def _flat_to_matrix(flat):
    if flat is None:
        return Matrix.Identity(4)
    return Matrix((
        (flat[0], flat[1], flat[2], flat[3]),
        (flat[4], flat[5], flat[6], flat[7]),
        (flat[8], flat[9], flat[10], flat[11]),
        (flat[12], flat[13], flat[14], flat[15]),
    ))


def _scaled_matrix(flat, scale=1.0):
    matrix = _flat_to_matrix(flat)
    for row in range(3):
        matrix[row][3] *= scale
    return matrix


class TestSnapshots(Import3dmTestCase):
    def _load_json(self, filename):
        json_name = os.path.splitext(filename)[0] + ".json"
        with open(os.path.join(SNAPSHOT_FIXTURES, json_name), "r", encoding="utf-8") as handle:
            return json.load(handle)

    def _import_snapshot_fixture(self, filename="scene_r8.3dm", **options):
        return import_file(filename, base=SNAPSHOT_FIXTURES, import_snapshots=True, **options)

    def _view_cameras(self):
        return sorted(
            (obj for obj in bpy.data.objects
             if obj.get("rh_snapshot_kind") == "camera" and obj.type == 'CAMERA'),
            key=lambda obj: obj.get("rh_view_index", -1),
        )

    def _objects_for_guid(self, guid, meta):
        result = []
        for obj in bpy.data.objects:
            if obj.type == 'CAMERA' or obj.get("rh_kind") == "layer":
                continue
            instance_id = obj.get("rhinstance_rhid")
            if instance_id:
                if str(instance_id) == guid:
                    result.append(obj)
            elif meta.get("kind") == "geometry":
                if str(obj.get("rhid") or "") == guid:
                    result.append(obj)
            else:
                # Collection-instance empties carry the instance reference GUID.
                if str(obj.get("rhid") or "") == guid and obj.instance_collection is not None:
                    result.append(obj)
        return result

    def assertMatrixAlmostEqual(self, actual, expected, places=4):
        for row in range(4):
            for col in range(4):
                self.assertAlmostEqual(
                    actual[row][col], expected[row][col], places=places,
                    msg=f"matrix element [{row}][{col}] differs: {actual[row][col]} != {expected[row][col]}")

    def assertViewCameras(self, data, delta=(0.0, 0.0, 0.0), scale=1.0):
        views = data["views"]
        offset = Vector(delta)
        cameras = self._view_cameras()
        self.assertEqual(len(cameras), len(views))
        for index, (view, camera_obj) in enumerate(zip(views, cameras)):
            camera = view["camera"]
            self.assertEqual(camera_obj.name, view["name"])
            self.assertEqual(camera_obj.data.name, view["name"])
            self.assertEqual(camera_obj.get("rh_view_name"), view["name"])
            self.assertEqual(camera_obj.get("rh_view_index"), index)
            expected_location = offset + Vector(camera["location"]) * scale
            self.assertVec(tuple(camera_obj.matrix_world.translation), tuple(expected_location))
            self.assertIsNone(camera_obj.animation_data)
            self.assertIsNone(camera_obj.data.animation_data)
            self.assertEqual(
                camera_obj.data.type,
                'PERSP' if camera["projection"] == "perspective" else 'ORTHO')
            if camera["projection"] == "perspective":
                self.assertAlmostEqual(camera_obj.data.lens, camera["lens_mm"], places=3)
            else:
                expected_ortho = (camera["frustum"]["right"] - camera["frustum"]["left"]) * scale
                self.assertAlmostEqual(camera_obj.data.ortho_scale, expected_ortho, places=3)
            view_dir = (camera_obj.matrix_world.to_3x3() @ Vector((0.0, 0.0, -1.0))).normalized()
            expected_dir = (-Vector(camera["z_axis"])).normalized()
            self.assertGreater(view_dir.dot(expected_dir), 0.999)
        return cameras

    def assertSnapshotState(self, data, filename, step=10, delta=(0.0, 0.0, 0.0), scale=1.0, skip_missing=False):
        meta_by_id = {item["id"]: item for item in data["objects"]}
        frames = [1 + index * step for index in range(len(data["snapshots"]))]
        offset = Vector(delta)
        scene = bpy.context.scene
        cameras = self.assertViewCameras(data, delta=delta, scale=scale)
        if cameras:
            self.assertEqual(scene.camera, cameras[0])

        for index, (snapshot, frame) in enumerate(zip(data["snapshots"], frames)):
            scene.frame_set(frame)

            # Snapshot markers navigate the animation but never bind a camera.
            marker = scene.timeline_markers.get(snapshot["name"])
            self.assertIsNotNone(marker)
            self.assertEqual(marker.frame, frame)
            self.assertIsNone(marker.camera)
            if cameras:
                self.assertEqual(scene.camera, cameras[0])

            for guid, state in snapshot["objects"].items():
                meta = meta_by_id[guid]
                objects = self._objects_for_guid(guid, meta)
                if not objects:
                    if skip_missing:
                        continue
                    self.fail(f"No imported Blender object found for {meta.get('name')} ({guid})")
                expected_matrix = Matrix.Translation(offset) @ _scaled_matrix(state.get("transform"), scale)
                for obj in objects:
                    self.assertEqual(obj.hide_viewport, not state["visible"],
                                     f"{obj.name} viewport visibility at frame {frame}")
                    self.assertEqual(obj.hide_render, not state["visible"],
                                     f"{obj.name} render visibility at frame {frame}")
                    self.assertMatrixAlmostEqual(obj.matrix_world, expected_matrix)

    def _assert_action_interpolation(self, scope):
        for obj in bpy.data.objects:
            if obj.get("rh_snapshot_owner") != scope:
                continue
            animation_data = obj.animation_data
            if animation_data is None or animation_data.action is None:
                continue
            for fcurve in _iter_action_fcurves(animation_data.action):
                if fcurve.data_path in {"location", "rotation_quaternion", "scale"}:
                    for point in fcurve.keyframe_points:
                        self.assertEqual(point.interpolation, 'BEZIER',
                                         f"{obj.name}:{fcurve.data_path} at {point.co[0]}")
                        self.assertEqual(point.handle_left_type, 'AUTO_CLAMPED',
                                         f"{obj.name}:{fcurve.data_path} left handle at {point.co[0]}")
                        self.assertEqual(point.handle_right_type, 'AUTO_CLAMPED',
                                         f"{obj.name}:{fcurve.data_path} right handle at {point.co[0]}")
                elif fcurve.data_path in {"hide_viewport", "hide_render"}:
                    for point in fcurve.keyframe_points:
                        self.assertEqual(point.interpolation, 'CONSTANT',
                                         f"{obj.name}:{fcurve.data_path} at {point.co[0]}")

    def test_rhino_8_and_9_fixtures_end_to_end(self):
        for filename in ("scene_r8.3dm", "scene_r9.3dm"):
            with self.subTest(file=filename):
                clear_scene()
                data = self._load_json(filename)
                self._import_snapshot_fixture(filename)
                scope = os.path.splitext(filename)[0]
                self.assertEqual(bpy.context.scene.frame_current, 1)
                self.assertEqual(bpy.context.scene.frame_start, 1)
                self.assertEqual(bpy.context.scene.frame_end, 21)
                self.assertSnapshotState(data, filename, step=10)
                self._assert_action_interpolation(scope)
                self.assertEqual(len(bpy.context.scene.timeline_markers), 3)
                for marker in bpy.context.scene.timeline_markers:
                    self.assertIsNone(marker.camera)

    def test_one_static_camera_per_named_view(self):
        data = self._load_json("scene_r8.3dm")
        self._import_snapshot_fixture()
        cameras = self._view_cameras()
        self.assertEqual(len(cameras), len(data["views"]))
        self.assertEqual(len({obj.data for obj in cameras}), len(data["views"]))
        self.assertEqual([obj.name for obj in cameras],
                         ["Camara inicial", "Camara planta", "Camara final ñ"])
        self.assertEqual([obj.name for obj in cameras], [view["name"] for view in data["views"]])
        self.assertEqual([obj.data.type for obj in cameras], ['PERSP', 'ORTHO', 'PERSP'])
        for camera_obj in cameras:
            self.assertIsNone(camera_obj.animation_data)
        markers = sorted(bpy.context.scene.timeline_markers, key=lambda marker: marker.frame)
        self.assertEqual([marker.frame for marker in markers], [1, 11, 21])
        self.assertEqual([marker.camera for marker in markers], [None, None, None])
        for frame in (1, 6, 11, 16, 21):
            bpy.context.scene.frame_set(frame)
            self.assertEqual(bpy.context.scene.camera, cameras[0])

    def test_named_view_cameras_collection(self):
        self._import_snapshot_fixture()
        top = bpy.data.collections["scene_r8"]
        cam_cols = [c for c in top.children if c.name == "Named Views"]
        self.assertEqual(len(cam_cols), 1)
        self.assertEqual({obj.name for obj in cam_cols[0].objects}, {c.name for c in self._view_cameras()})
        self.assertFalse(any(c.name == "Snapshot Cameras" for c in top.children))

    def test_snapshots_disabled_by_default(self):
        import_file("scene_r8.3dm", base=SNAPSHOT_FIXTURES)
        self.assertEqual(self._view_cameras(), [])
        self.assertEqual(len(bpy.context.scene.timeline_markers), 0)
        self.assertEqual(len(bpy.data.actions), 0)
        self.assertIsNone(bpy.data.objects["Tower"].animation_data)

    def test_custom_frame_step(self):
        data = self._load_json("scene_r8.3dm")
        self._import_snapshot_fixture(snapshot_frame_step=7)
        self.assertSnapshotState(data, "scene_r8.3dm", step=7)
        markers = sorted(bpy.context.scene.timeline_markers, key=lambda marker: marker.frame)
        self.assertEqual([marker.frame for marker in markers], [1, 8, 15])
        self.assertEqual(bpy.context.scene.frame_end, 15)
        tower = bpy.data.objects["Tower"]
        key_frames = set()
        for fcurve in _iter_action_fcurves(tower.animation_data.action):
            key_frames.update(int(point.co[0]) for point in fcurve.keyframe_points)
        self.assertEqual(key_frames, {1, 8, 15})

    def test_transform_animation_is_smooth_between_snapshots(self):
        self._import_snapshot_fixture()
        scene = bpy.context.scene
        tower = bpy.data.objects["Tower"]
        scene.frame_set(1)
        start = tower.matrix_world.translation.copy()
        scene.frame_set(11)
        end = tower.matrix_world.translation.copy()
        self.assertGreater((end - start).length, 1e-4)
        scene.frame_set(6)
        middle = tower.matrix_world.translation.copy()
        self.assertGreater((middle - start).length, 1e-4)
        self.assertGreater((middle - end).length, 1e-4)

    def test_layer_checklist_selection_with_snapshots(self):
        data = self._load_json("scene_r8.3dm")
        snapshots = _snapshot_module()
        layers = snapshots.inspect_3dm_layers(os.path.join(SNAPSHOT_FIXTURES, "scene_r8.3dm"))
        selected = [layer["id"] for layer in layers if layer["name"] in ("Ground", "Buildings")]
        self._import_snapshot_fixture(
            import_layers_filter=True,
            import_selected_layers="\n".join(selected),
        )
        # PillarPart is the hidden template mesh of the imported block definition.
        self.assertEqual(mesh_names(), {"Tower", "Cottage", "GroundSlab", "PillarPart"})
        self.assertNotIn("DetailMarker", bpy.data.objects)
        self.assertIsNotNone(bpy.data.objects["PillarBlock_Instance"])
        self.assertSnapshotState(data, "scene_r8.3dm", step=10, skip_missing=True)
        self.assertEqual(len(self._view_cameras()), 3)

    def test_single_layer_selection_with_snapshots(self):
        snapshots = _snapshot_module()
        layers = snapshots.inspect_3dm_layers(os.path.join(SNAPSHOT_FIXTURES, "scene_r9.3dm"))
        ground_id = next(layer["id"] for layer in layers if layer["name"] == "Ground")
        self._import_snapshot_fixture(
            "scene_r9.3dm",
            import_layers_filter=True,
            import_selected_layers=ground_id,
            import_instances=False,
        )
        visible_meshes = {name for name in mesh_names() if bpy.data.objects[name].users_collection}
        self.assertEqual(visible_meshes, {"GroundSlab"})
        # Snapshots are still created; only imported objects are animated.
        self.assertEqual(len(self._view_cameras()), 3)
        scene = bpy.context.scene
        ground = bpy.data.objects["GroundSlab"]
        scene.frame_set(1)
        self.assertFalse(ground.hide_viewport)
        scene.frame_set(11)
        self.assertTrue(ground.hide_viewport)
        self.assertTrue(ground.hide_render)
        scene.frame_set(21)
        self.assertFalse(ground.hide_viewport)

    def test_linked_duplicate_blocks_follow_snapshots(self):
        data = self._load_json("scene_r8.3dm")
        self._import_snapshot_fixture(import_instances_as_linked_duplicates=True)
        self.assertEqual(len(self._view_cameras()), 3)
        self.assertFalse(any(
            obj.type == 'EMPTY' and obj.instance_collection is not None
            for obj in bpy.data.objects))
        copies = [obj for obj in bpy.data.objects if obj.get("rhinstance_rhid")]
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].name, "PillarPart")
        self.assertSnapshotState(data, "scene_r8.3dm", step=10)
        instance_guid = next(
            item["id"] for item in data["objects"] if item["kind"] == "instance")
        self.assertEqual(copies[0].get("rhinstance_rhid"), instance_guid)

    def test_origin_modes_shift_snapshots_consistently(self):
        data = self._load_json("scene_r8.3dm")
        for mode, delta in (("GROUND", (-10.0, -10.0, 1.0)), ("CENTER", (-10.0, -10.0, -4.5))):
            with self.subTest(mode=mode):
                clear_scene()
                self._import_snapshot_fixture(import_origin_mode=mode)
                self.assertSnapshotState(data, "scene_r8.3dm", step=10, delta=delta)
                instance = bpy.data.objects["PillarBlock_Instance"]
                bpy.context.scene.frame_set(11)
                # Snapshot 2 instance matrix is translated to (10, 10, 0) in Rhino space.
                self.assertVec(tuple(instance.matrix_world.translation),
                               (10.0 + delta[0], 10.0 + delta[1], 0.0 + delta[2]))

    def test_reimport_replaces_generated_snapshots(self):
        self._import_snapshot_fixture()
        self.assertEqual(len(self._view_cameras()), 3)
        self.assertEqual(len(bpy.context.scene.timeline_markers), 3)
        self.assertEqual(len(bpy.data.actions), 5)
        object_count = len(bpy.data.objects)

        data = self._load_json("scene_r8.3dm")
        self._import_snapshot_fixture(snapshot_frame_step=4)
        self.assertEqual(len(bpy.data.objects), object_count)
        self.assertEqual(len(self._view_cameras()), 3)
        self.assertEqual(len(bpy.context.scene.timeline_markers), 3)
        self.assertEqual(len(bpy.data.actions), 5)
        self.assertSnapshotState(data, "scene_r8.3dm", step=4)
        markers = sorted(bpy.context.scene.timeline_markers, key=lambda marker: marker.frame)
        self.assertEqual([marker.frame for marker in markers], [1, 5, 9])
        self.assertEqual(bpy.context.scene.frame_end, 9)

    def test_linked_duplicate_reimport_with_snapshots_replaces_copies(self):
        self._import_snapshot_fixture(import_instances_as_linked_duplicates=True)
        object_count = len(bpy.data.objects)
        action_count = len(bpy.data.actions)
        self.assertEqual(len(self._view_cameras()), 3)
        self.assertEqual(len([o for o in bpy.data.objects if o.get("rhinstance_rhid")]), 1)

        data = self._load_json("scene_r8.3dm")
        self._import_snapshot_fixture(
            import_instances_as_linked_duplicates=True, snapshot_frame_step=5)
        self.assertEqual(len(bpy.data.objects), object_count)
        self.assertEqual(len(bpy.data.actions), action_count)
        self.assertEqual(len(self._view_cameras()), 3)
        copies = [o for o in bpy.data.objects if o.get("rhinstance_rhid")]
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].name, "PillarPart")
        self.assertSnapshotState(data, "scene_r8.3dm", step=5)

    def test_dialog_operator_defaults_via_invoke(self):
        # In background mode Blender confirms the properties dialog immediately;
        # this exercises the dialog's population and execute paths.
        path = os.path.join(SNAPSHOT_FIXTURES, "scene_r8.3dm")
        result = bpy.ops.import_3dm.some_data(
            'INVOKE_DEFAULT', filepath=path, use_import_dialog=True)
        self.assertEqual(result, {'FINISHED'})
        # Every layer is selected by default: all fixture meshes are imported.
        self.assertTrue({"Tower", "Cottage", "GroundSlab", "DetailMarker", "PillarPart"} <= mesh_names())
        self.assertIsNotNone(bpy.data.objects.get("PillarBlock_Instance"))
        # Snapshot import is unchecked by default.
        self.assertEqual(self._view_cameras(), [])
        self.assertEqual(len(bpy.context.scene.timeline_markers), 0)
        self.assertEqual(len(bpy.data.actions), 0)

        # Bulk layer selection callbacks used by the All / None buttons.
        import sys
        addon_module = next(
            module for name, module in sys.modules.items()
            if name == "import_3dm" or name.endswith(".import_3dm")
        )

        class FakeItem:
            def __init__(self, selected):
                self.selected = selected

        fake = type("FakeOperator", (), {})()
        fake.layer_items = [FakeItem(True), FakeItem(False), FakeItem(False)]
        addon_module._layers_select_all_update(fake, None)
        self.assertTrue(all(item.selected for item in fake.layer_items))
        addon_module._layers_select_none_update(fake, None)
        self.assertFalse(any(item.selected for item in fake.layer_items))

    def test_dialog_inspection_helpers(self):
        snapshots = _snapshot_module()
        for filename in ("scene_r8.3dm", "scene_r9.3dm"):
            with self.subTest(file=filename):
                path = os.path.join(SNAPSHOT_FIXTURES, filename)
                layers = snapshots.inspect_3dm_layers(path)
                self.assertEqual([layer["path"] for layer in layers], ["Ground", "Buildings", "Details"])
                self.assertEqual([layer["object_count"] for layer in layers], [1, 3, 1])
                self.assertTrue(all(not layer["hidden"] for layer in layers))

                snapshot_info = snapshots.inspect_snapshot_file(path)
                self.assertTrue(snapshot_info["exists"])
                self.assertTrue(snapshot_info["valid"], snapshot_info["error"])
                self.assertEqual(snapshot_info["count"], 3)
                self.assertEqual(snapshot_info["names"][2], "03 - Vista final ñ")
                self.assertEqual(snapshot_info["view_count"], 3)
                self.assertEqual(snapshot_info["view_names"],
                                 ["Camara inicial", "Camara planta", "Camara final ñ"])

                info = snapshots.inspect_import_dialog(path)
                self.assertEqual(len(info["layers"]), 3)
                self.assertTrue(info["snapshot"]["valid"])
                self.assertEqual(info["snapshot"]["view_count"], 3)

    def test_missing_and_invalid_snapshot_json(self):
        snapshots = _snapshot_module()
        with tempfile.TemporaryDirectory(prefix="import3dm-snapshots-") as tmp:
            model_path = os.path.join(tmp, "scene_r8.3dm")
            json_path = os.path.join(tmp, "scene_r8.json")
            shutil.copy2(os.path.join(SNAPSHOT_FIXTURES, "scene_r8.3dm"), model_path)

            # No JSON next to the model: checkbox must be disabled and explicit use must fail.
            info = snapshots.inspect_snapshot_file(model_path)
            self.assertFalse(info["exists"])
            self.assertFalse(info["valid"])
            self.assertIn("No snapshot JSON found", info["error"])
            try:
                result = bpy.ops.import_3dm.some_data(filepath=model_path, import_snapshots=True)
            except RuntimeError:
                result = {'CANCELLED'}
            self.assertEqual(result, {'CANCELLED'})
            self.assertEqual(len(bpy.data.objects), 0)

            # Invalid JSON syntax.
            with open(json_path, "w", encoding="utf-8") as handle:
                handle.write("{not valid json")
            info = snapshots.inspect_snapshot_file(model_path)
            self.assertTrue(info["exists"])
            self.assertFalse(info["valid"])
            self.assertIsNotNone(info["error"])
            try:
                result = bpy.ops.import_3dm.some_data(filepath=model_path, import_snapshots=True)
            except RuntimeError:
                result = {'CANCELLED'}
            self.assertEqual(result, {'CANCELLED'})
            self.assertEqual(len(bpy.data.objects), 0)

            # Valid JSON but unsupported schema version.
            with open(os.path.join(SNAPSHOT_FIXTURES, "scene_r8.json"), "r", encoding="utf-8") as handle:
                data = json.load(handle)
            data["version"] = 99
            with open(json_path, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            info = snapshots.inspect_snapshot_file(model_path)
            self.assertTrue(info["exists"])
            self.assertFalse(info["valid"])
            self.assertIn("version", info["error"])

            # Version 1 JSON is rejected: no backwards compatibility.
            data["version"] = 1
            with open(json_path, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            info = snapshots.inspect_snapshot_file(model_path)
            self.assertFalse(info["valid"])
            self.assertIn("version", info["error"])

            # Version 2 snapshots may not carry camera data.
            data["version"] = 2
            data["snapshots"][0]["camera"] = data["views"][0]["camera"]
            with open(json_path, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            info = snapshots.inspect_snapshot_file(model_path)
            self.assertFalse(info["valid"])
            self.assertIn("camera", info["error"])

            # Without requesting snapshots, the .3dm still imports normally.
            clear_scene()
            import_file("scene_r8.3dm", base=SNAPSHOT_FIXTURES)
            self.assertEqual(len(self._view_cameras()), 0)
            self.assertIn("Tower", bpy.data.objects)


if __name__ == "__main__":
    unittest.main()
