# -*- coding: utf-8 -*-
"""Build a small Rhino fixture with a SubD object for Blender tests.

Development helper. Launch Rhino 8/9 and run:

    _-RunPythonScript "rhino/build_subd_fixture.py"

Writes test/fixtures/subd.3dm.
"""
from __future__ import division, print_function

import os
import traceback

import Rhino
import scriptcontext as sc
import System
from System.Drawing import Color

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_PATH = os.path.join(REPO_DIR, "test", "fixtures", "subd.3dm")


def main():
    doc = sc.doc
    try:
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
        layer.Name = "SubD"
        layer.Color = Color.FromArgb(80, 140, 200)
        layer_index = doc.Layers.Add(layer)

        # A subdivided box provides a small, valid quad mesh for a SubD.
        size = Rhino.Geometry.Interval(0, 4)
        box = Rhino.Geometry.Box(Rhino.Geometry.Plane.WorldXY, size, size, size)
        mesh = Rhino.Geometry.Mesh.CreateFromBox(box, 3, 3, 3)
        subd = Rhino.Geometry.SubD.CreateFromMesh(mesh)
        if subd is None:
            raise RuntimeError("SubD.CreateFromMesh returned None")

        attributes = Rhino.DocObjects.ObjectAttributes()
        attributes.Name = "SubDBox"
        attributes.LayerIndex = layer_index
        object_id = doc.Objects.AddSubD(subd, attributes)
        if object_id == System.Guid.Empty:
            raise RuntimeError("could not add SubD object")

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
