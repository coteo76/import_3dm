# -*- coding: utf-8 -*-
"""Build a Rhino 8/9 snapshot + named-view fixture (.3dm + .json) for the tests.

Development helper. Launch Rhino with /notemplate and:

    _-RunPythonScript "rhino/build_snapshot_fixture.py"

Environment variables:
    IMPORT3DM_FIXTURE_BASE   output path without extension
                             (default: test/fixtures/snapshots/scene)
    IMPORT3DM_FIXTURE_LOG    optional log file

The script saves the document in the state of snapshot "01 - Inicial" before
exporting, so that the .3dm baseline matches the base state used to fit
snapshot transforms.
"""
from __future__ import division, print_function

import math
import os
import sys
import traceback

import Rhino
import rhinoscriptsyntax as rs
import scriptcontext as sc
from System.Drawing import Color

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import export_snapshots as exporter

DEFAULT_BASE = os.path.join(REPO_DIR, "test", "fixtures", "snapshots", "scene")

_log_handle = None


def log(message):
    global _log_handle
    text = exporter._text(message)
    Rhino.RhinoApp.WriteLine(text)
    log_path = os.environ.get("IMPORT3DM_FIXTURE_LOG")
    if log_path:
        if _log_handle is None:
            _log_handle = open(log_path, "wb")
        _log_handle.write((text + u"\n").encode("utf-8"))
        _log_handle.flush()


def add_layer(doc, name, color, visible=True):
    layer = Rhino.DocObjects.Layer()
    layer.Name = name
    layer.Color = color
    if not visible:
        layer.IsVisible = False
    return doc.Layers.Add(layer)


def add_box(doc, name, bounds, layer_index):
    x0, y0, z0, x1, y1, z1 = bounds
    bbox = Rhino.Geometry.BoundingBox(
        Rhino.Geometry.Point3d(x0, y0, z0), Rhino.Geometry.Point3d(x1, y1, z1))
    attrs = Rhino.DocObjects.ObjectAttributes()
    attrs.Name = name
    attrs.LayerIndex = layer_index
    return doc.Objects.AddBrep(bbox.ToBrep(), attrs)


def set_camera(view_name, camera, target, projection, lens):
    rs.ViewCameraTarget(view_name, camera, target)
    rs.ViewProjection(view_name, projection)  # 1 parallel, 2 perspective
    if projection == 2:
        try:
            rs.ViewCameraLens(view_name, lens)
        except Exception as exc:
            log("lens change skipped: %s" % exc)
    # Rhino 8/9 may finish updating the viewport asynchronously.
    if not exporter.wait_for_view_settle(sc.doc, min_elapsed=0.5, quiet_time=0.35):
        log("warning: viewport did not settle after camera setup")


def save_snapshot(name):
    if not exporter.wait_for_view_settle(sc.doc, min_elapsed=0.3, quiet_time=0.25):
        log("warning: viewport did not settle before saving snapshot %s" % name)
    if not Rhino.RhinoApp.RunScript(u'_-Snapshots _Save "%s" _Enter' % name, False):
        raise RuntimeError("could not save snapshot %s" % name)
    exporter._wait_idle()
    exporter.wait_for_view_settle(sc.doc, min_elapsed=0.2, quiet_time=0.2)


def save_named_view(name, view_name):
    try:
        if rs.IsNamedView(name):
            rs.DeleteNamedView(name)
        if rs.AddNamedView(name, view_name):
            log("saved named view %s" % name)
        else:
            log("warning: could not save named view %s" % name)
    except Exception as exc:
        log("warning: could not save named view %s: %s" % (name, exc))


def set_layer_visible(doc, layer_index, visible):
    layer = doc.Layers[layer_index]
    layer.IsVisible = visible
    layer.CommitChanges()


def clear_document(doc):
    """Remove any objects/definitions from the template document."""
    for obj in exporter._all_objects(doc):
        try:
            doc.Objects.Delete(obj.Attributes.ObjectId, True)
        except Exception as exc:
            log("cleanup: could not delete object %s: %s" % (obj.Attributes.Name, exc))
    try:
        for idef in list(doc.InstanceDefinitions):
            try:
                doc.InstanceDefinitions.Delete(idef.Index, True, True)
            except Exception as exc:
                log("cleanup: could not delete definition %s: %s" % (idef.Name, exc))
    except Exception as exc:
        log("cleanup: definitions: %s" % exc)
    try:
        for index in range(doc.NamedViews.Count - 1, -1, -1):
            doc.NamedViews.Delete(index)
    except Exception as exc:
        log("cleanup: named views: %s" % exc)


def build(doc):
    clear_document(doc)
    doc.ModelUnitSystem = Rhino.UnitSystem.Meters
    doc.ModelAbsoluteTolerance = 0.001

    ground = add_layer(doc, "Ground", Color.FromArgb(120, 160, 90))
    buildings = add_layer(doc, "Buildings", Color.FromArgb(200, 80, 60))
    details = add_layer(doc, "Details", Color.FromArgb(80, 100, 200))
    add_layer(doc, "UnusedLayer", Color.FromArgb(160, 160, 160))  # no objects

    ground_id = add_box(doc, "GroundSlab", (0, 0, -1, 20, 20, 0), ground)
    tower_id = add_box(doc, "Tower", (2, 2, 0, 4, 4, 10), buildings)
    cottage_id = add_box(doc, "Cottage", (8, 2, 0, 11, 5, 4), buildings)
    detail_id = add_box(doc, "DetailMarker", (15, 15, 0, 16, 16, 2), details)

    part_bbox = Rhino.Geometry.BoundingBox(
        Rhino.Geometry.Point3d(0, 0, 0), Rhino.Geometry.Point3d(1, 1, 5))
    part_attrs = Rhino.DocObjects.ObjectAttributes()
    part_attrs.Name = "PillarPart"
    part_attrs.LayerIndex = buildings
    definition_index = doc.InstanceDefinitions.Add(
        "PillarBlock", "pillar block", Rhino.Geometry.Point3d(0, 0, 0),
        [part_bbox.ToBrep()], [part_attrs])
    ref_attrs = Rhino.DocObjects.ObjectAttributes()
    ref_attrs.Name = "PillarInstance"
    ref_attrs.LayerIndex = buildings
    block_id = doc.Objects.AddInstanceObject(
        definition_index, Rhino.Geometry.Transform.Translation(14, 4, 0), ref_attrs)

    ids = [ground_id, tower_id, cottage_id, detail_id, block_id]
    view_name = doc.Views.ActiveView.ActiveViewport.Name

    # Snapshot 1: base state, perspective camera.
    set_camera(view_name, (25, -25, 18), (8, 8, 2), 2, 50.0)
    save_named_view(u"Camara inicial", view_name)
    save_snapshot(u"01 - Inicial")
    log("saved snapshot 01, names=%r" % list(doc.Snapshots.Names))

    # Snapshot 2: move + rotate Tower, hide Cottage, hide Ground layer,
    # hide Details layer, move block, parallel camera.
    tower_xform = (
        Rhino.Geometry.Transform.Rotation(
            math.radians(30.0), Rhino.Geometry.Vector3d.ZAxis, Rhino.Geometry.Point3d(3, 3, 5))
        * Rhino.Geometry.Transform.Translation(6, 1, 0)
    )
    doc.Objects.Transform(tower_id, tower_xform, True)
    doc.Objects.Hide(cottage_id, True)
    set_layer_visible(doc, ground, False)
    set_layer_visible(doc, details, False)
    doc.Objects.Transform(block_id, Rhino.Geometry.Transform.Translation(-4, 6, 0), True)
    set_camera(view_name, (8, 8, 40), (8, 8, 2), 1, 50.0)
    save_named_view(u"Camara planta", view_name)
    save_snapshot(u"02 - Movido y oculto")
    log("saved snapshot 02, names=%r" % list(doc.Snapshots.Names))

    # Snapshot 3: show Ground + Details layers, show Cottage, hide Tower and
    # DetailMarker objects, move block again, perspective camera with lens 35.
    set_layer_visible(doc, ground, True)
    set_layer_visible(doc, details, True)
    doc.Objects.Show(cottage_id, True)
    doc.Objects.Hide(tower_id, True)
    doc.Objects.Hide(detail_id, True)
    doc.Objects.Transform(block_id, Rhino.Geometry.Transform.Translation(6, -2, 0), True)
    set_camera(view_name, (-15, 30, 12), (8, 8, 2), 2, 35.0)
    save_named_view(u"Camara final ñ", view_name)
    save_snapshot(u"03 - Vista final ñ")
    log("saved snapshot 03, names=%r" % list(doc.Snapshots.Names))

    # Return to snapshot 1 before saving the .3dm baseline.
    if not Rhino.RhinoApp.RunScript(u'_-Snapshots _Restore "01 - Inicial" _Enter _Enter', False):
        raise RuntimeError("could not restore snapshot 01")
    exporter._wait_idle()

    return {
        "ground_id": str(ground_id),
        "tower_id": str(tower_id),
        "cottage_id": str(cottage_id),
        "detail_id": str(detail_id),
        "block_id": str(block_id),
        "layer_ground": str(doc.Layers[ground].Id),
        "layer_buildings": str(doc.Layers[buildings].Id),
        "layer_details": str(doc.Layers[details].Id),
    }


def main():
    base = os.environ.get("IMPORT3DM_FIXTURE_BASE") or DEFAULT_BASE
    base = os.path.abspath(base)
    parent = os.path.dirname(base)
    if not os.path.isdir(parent):
        os.makedirs(parent)
    model_path = base + ".3dm"
    json_path = base + ".json"

    doc = sc.doc
    try:
        info = build(doc)
        log("model ids: %r" % info)
        ok = doc.WriteFile(model_path, Rhino.FileIO.FileWriteOptions())
        if not ok or not os.path.exists(model_path):
            raise RuntimeError("could not write %s" % model_path)
        log("wrote %s (%d bytes)" % (model_path, os.path.getsize(model_path)))
        result = exporter.export_snapshots(
            doc=doc, output_path=json_path, require_saved=False, log=log)
        log("exported %r" % result)
        log("OK")
    except Exception:
        log("ERROR\n" + traceback.format_exc())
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
