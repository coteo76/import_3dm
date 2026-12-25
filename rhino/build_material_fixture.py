# -*- coding: utf-8 -*-
"""Build a Rhino fixture with a real PBR render material for Blender tests.

Development helper. Launch Rhino 8/9 and run:

    _-RunPythonScript "rhino/build_material_fixture.py"

The script clears the current document, creates one cube on a layer with a
PBR material backed by a RenderMaterial and writes
test/fixtures/materials_pbr.3dm. It does not save any other document.
"""
from __future__ import division, print_function

import os
import sys
import traceback

import Rhino
import scriptcontext as sc
from System.Drawing import Color

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_PATH = os.path.join(REPO_DIR, "test", "fixtures", "materials_pbr.3dm")


def main():
    doc = sc.doc
    try:
        # Remove objects/definitions so the fixture starts clean.
        settings = Rhino.DocObjects.ObjectEnumeratorSettings()
        for prop in ("HiddenObjects", "LockedObjects", "NormalObjects", "ActiveObjects", "ReferenceObjects"):
            try:
                setattr(settings, prop, True)
            except Exception:
                pass
        for obj in list(doc.Objects.GetObjectList(settings)):
            try:
                doc.Objects.Delete(obj.Attributes.ObjectId, True)
            except Exception:
                pass
        for idef in list(doc.InstanceDefinitions):
            try:
                doc.InstanceDefinitions.Delete(idef.Index, True, True)
            except Exception:
                pass

        doc.ModelUnitSystem = Rhino.UnitSystem.Meters
        doc.ModelAbsoluteTolerance = 0.001

        layer = Rhino.DocObjects.Layer()
        layer.Name = "MaterialLayer"
        layer.Color = Color.FromArgb(200, 200, 200)
        layer_index = doc.Layers.Add(layer)

        # Use a native Mesh object so the fixture does not depend on cached
        # BRep render meshes when imported into Blender.
        mesh = Rhino.Geometry.Mesh()
        for point in (
            (0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
            (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1),
        ):
            mesh.Vertices.Add(*point)
        for face in (
            (0, 3, 2, 1), (4, 5, 6, 7),
            (0, 1, 5, 4), (1, 2, 6, 5),
            (2, 3, 7, 6), (3, 0, 4, 7),
        ):
            mesh.Faces.AddFace(*face)
        mesh.Normals.ComputeNormals()
        mesh.Compact()

        attributes = Rhino.DocObjects.ObjectAttributes()
        attributes.Name = "PBRCube"
        attributes.LayerIndex = layer_index
        object_id = doc.Objects.AddMesh(mesh, attributes)

        material = Rhino.DocObjects.Material()
        material.Name = "PBR Red"
        material.DiffuseColor = Color.FromArgb(200, 40, 30)
        material.ToPhysicallyBased()
        physical = material.PhysicallyBased
        physical.BaseColor = Rhino.Display.Color4f(0.8, 0.1, 0.05, 1.0)
        physical.Metallic = 0.25
        physical.Roughness = 0.35
        physical.Opacity = 1.0
        physical.OpacityIOR = 1.5
        physical.Emission = Rhino.Display.Color4f(0.0, 0.0, 0.0, 1.0)
        material.CommitChanges()
        doc.Materials.Add(material)

        render_material = Rhino.Render.RenderMaterial.CreateBasicMaterial(material, doc)
        doc.RenderMaterials.Add(render_material)
        render_material.Name = "PBR Red"

        obj = doc.Objects.FindId(object_id)
        obj.RenderMaterial = render_material
        obj.CommitChanges()

        ok = doc.WriteFile(OUT_PATH, Rhino.FileIO.FileWriteOptions())
        if not ok or not os.path.exists(OUT_PATH):
            raise RuntimeError("could not write %s" % OUT_PATH)
        Rhino.RhinoApp.WriteLine("import_3dm: wrote %s (%d bytes)" % (OUT_PATH, os.path.getsize(OUT_PATH)))
    except Exception:
        Rhino.RhinoApp.WriteLine("import_3dm: ERROR\n%s" % traceback.format_exc())
    finally:
        try:
            doc.Modified = False
        except Exception:
            pass
    try:
        Rhino.RhinoApp.RunScript("_-Exit", False)
    except Exception:
        pass


if __name__ == "__main__":
    main()
