# -*- coding: utf-8 -*-
"""Export Rhino Snapshots and Named Views to a JSON file next to the active .3dm.

Run from Rhino 8 or Rhino 9 (desktop, not headless) with:

    _-RunPythonScript "path/to/export_snapshots.py"

The script restores every snapshot in turn to read its layer and object
visibility and object positions. RhinoCommon only exposes snapshot names, not
snapshot contents, so restoring is the supported way to read them. Snapshot
cameras are not captured: animation steps only contain scene state. Named views
are read directly from the document and exported separately under "views" with
their Rhino names and camera data.

The document must be saved and have no unsaved modifications before running so
that the captured baseline matches the .3dm file that Blender will import. The
script creates a temporary snapshot of the current state, restores it and
deletes it again at the end. It never saves the .3dm.

Output: <document path without .3dm>.json
"""
from __future__ import division, print_function

import datetime
import json
import math
import os
import sys
import time
import traceback

import Rhino
import scriptcontext as sc
from System import Guid

# Rhino 8 usually runs this script with IronPython 2.7 (unicode), while
# Rhino 9 / ScriptEditor may run Python 3 (str). Use a single text helper.
try:
    text_type = unicode
except NameError:
    text_type = str


def _text(value):
    if value is None:
        return u""
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8", "replace")
        except Exception:
            return text_type(value)
    if not isinstance(value, text_type):
        return text_type(value)
    return value


SCHEMA = "import_3dm.snapshots"
SCHEMA_VERSION = 2
GENERATOR = "rhino/export_snapshots.py"
GENERATOR_VERSION = "2.0.0"

TEMP_SNAPSHOT_BASE = "__import3dm_export_restore__"
MAX_SAMPLE_POINTS = 128
FIT_RELATIVE_TOLERANCE = 0.002

# Fit modes stored in the JSON:
#   identity      -> omitted transform (object is at its baseline position)
#   exact         -> block instance matrix (InstanceXform)
#   similarity    -> rigid + uniform scale fit from sampled geometry points
#   translation   -> fallback only, geometry changed or could not be fitted
#   unavailable   -> object missing during restore or no samples at all


class SnapshotExportError(Exception):
    pass


# ---------------------------------------------------------------------------
# small math helpers
# ---------------------------------------------------------------------------

def _round(value, digits=6):
    if value is None:
        return None
    value = float(value)
    if abs(value) < 0.5 * (10 ** -digits):
        value = 0.0
    return round(value, digits)


def _rvec(v):
    return [_round(v.X), _round(v.Y), _round(v.Z)]


def _rpt(p):
    return [_round(p.X), _round(p.Y), _round(p.Z)]


def _matrix_rows(xform):
    return [
        [_round(xform.M00, 9), _round(xform.M01, 9), _round(xform.M02, 9), _round(xform.M03)],
        [_round(xform.M10, 9), _round(xform.M11, 9), _round(xform.M12, 9), _round(xform.M13)],
        [_round(xform.M20, 9), _round(xform.M21, 9), _round(xform.M22, 9), _round(xform.M23)],
        [0.0, 0.0, 0.0, 1.0],
    ]


def _flatten(matrix):
    return [value for row in matrix for value in row]


def _flatten_rounded(matrix):
    return [_round(value, 9) for row in matrix for value in row]


def _identity_flat():
    return [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _is_identity(matrix, eps=1e-7):
    ident = _identity_flat()
    for a, b in zip(_flatten(matrix), ident):
        if abs(a - b) > eps:
            return False
    return True


def _even_indices(count, limit):
    count = int(count)
    if count <= 0:
        return []
    if count <= limit:
        return list(range(count))
    if limit <= 1:
        return [0]
    indices = []
    for i in range(limit):
        idx = int(round(i * (count - 1) / float(limit - 1)))
        if not indices or indices[-1] != idx:
            indices.append(idx)
    return indices


def _max_eigenvector_symmetric_4x4(matrix):
    """Jacobi eigenvalue iteration for a symmetric 4x4; returns top eigenvector."""
    a = [list(row) for row in matrix]
    v = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]

    for _ in range(96):
        p, q = 0, 1
        largest = 0.0
        for i in range(4):
            for j in range(i + 1, 4):
                if abs(a[i][j]) > largest:
                    largest = abs(a[i][j])
                    p, q = i, j
        if largest < 1e-15:
            break

        app = a[p][p]
        aqq = a[q][q]
        apq = a[p][q]
        tau = (aqq - app) / (2.0 * apq)
        if tau >= 0.0:
            t = 1.0 / (tau + math.sqrt(1.0 + tau * tau))
        else:
            t = -1.0 / (-tau + math.sqrt(1.0 + tau * tau))
        c = 1.0 / math.sqrt(1.0 + t * t)
        s = t * c

        for k in range(4):
            if k == p or k == q:
                continue
            akp = a[k][p]
            akq = a[k][q]
            a[k][p] = a[p][k] = c * akp - s * akq
            a[k][q] = a[q][k] = s * akp + c * akq
        a[p][p] = c * c * app - 2.0 * s * c * apq + s * s * aqq
        a[q][q] = s * s * app + 2.0 * s * c * apq + c * c * aqq
        a[p][q] = a[q][p] = 0.0

        for k in range(4):
            vkp = v[k][p]
            vkq = v[k][q]
            v[k][p] = c * vkp - s * vkq
            v[k][q] = s * vkp + c * vkq

    best = max(range(4), key=lambda i: a[i][i])
    return [v[i][best] for i in range(4)]


def _fit_similarity(source, target):
    """Fit target ~= s * R * source + t (Horn quaternion method).

    Returns (4x4 matrix rows, rms_error) or None when correspondences are
    invalid. Reflections (negative scale) are deliberately not fitted.
    """
    n = len(source)
    if n == 0 or n != len(target):
        return None

    mx = [sum(p[axis] for p in source) / float(n) for axis in range(3)]
    my = [sum(p[axis] for p in target) / float(n) for axis in range(3)]

    xs = [[p[axis] - mx[axis] for axis in range(3)] for p in source]
    ys = [[p[axis] - my[axis] for axis in range(3)] for p in target]

    var_x = sum(x[0] * x[0] + x[1] * x[1] + x[2] * x[2] for x in xs)
    var_y = sum(y[0] * y[0] + y[1] * y[1] + y[2] * y[2] for y in ys)

    if var_x < 1e-18:
        # All reference samples coincide: only a translation is observable.
        r = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        scale = 1.0
    else:
        sxx = sxy = sxz = 0.0
        syx = syy = syz = 0.0
        szx = szy = szz = 0.0
        for x, y in zip(xs, ys):
            sxx += x[0] * y[0]
            sxy += x[0] * y[1]
            sxz += x[0] * y[2]
            syx += x[1] * y[0]
            syy += x[1] * y[1]
            syz += x[1] * y[2]
            szx += x[2] * y[0]
            szy += x[2] * y[1]
            szz += x[2] * y[2]

        nmat = [
            [sxx + syy + szz, syz - szy, szx - sxz, sxy - syx],
            [syz - szy, sxx - syy - szz, sxy + syx, szx + sxz],
            [szx - sxz, sxy + syx, -sxx + syy - szz, syz + szy],
            [sxy - syx, szx + sxz, syz + szy, -sxx - syy + szz],
        ]
        q0, q1, q2, q3 = _max_eigenvector_symmetric_4x4(nmat)
        norm = math.sqrt(q0 * q0 + q1 * q1 + q2 * q2 + q3 * q3)
        if norm < 1e-15:
            return None
        q0, q1, q2, q3 = q0 / norm, q1 / norm, q2 / norm, q3 / norm

        r = [
            [q0 * q0 + q1 * q1 - q2 * q2 - q3 * q3,
             2.0 * (q1 * q2 - q0 * q3),
             2.0 * (q1 * q3 + q0 * q2)],
            [2.0 * (q1 * q2 + q0 * q3),
             q0 * q0 - q1 * q1 + q2 * q2 - q3 * q3,
             2.0 * (q2 * q3 - q0 * q1)],
            [2.0 * (q1 * q3 - q0 * q2),
             2.0 * (q2 * q3 + q0 * q1),
             q0 * q0 - q1 * q1 - q2 * q2 + q3 * q3],
        ]
        scale = math.sqrt(var_y / var_x) if var_y > 1e-18 else 1.0

    t = [
        my[axis] - scale * (r[axis][0] * mx[0] + r[axis][1] * mx[1] + r[axis][2] * mx[2])
        for axis in range(3)
    ]

    squared = 0.0
    for x, y in zip(xs, ys):
        for axis in range(3):
            predicted = scale * (r[axis][0] * x[0] + r[axis][1] * x[1] + r[axis][2] * x[2]) + my[axis] - my[axis]
            # evaluate against centered target (translation is exact by construction)
            diff = predicted - y[axis]
            squared += diff * diff
    rms = math.sqrt(squared / float(n))

    matrix = [
        [scale * r[0][0], scale * r[0][1], scale * r[0][2], t[0]],
        [scale * r[1][0], scale * r[1][1], scale * r[1][2], t[1]],
        [scale * r[2][0], scale * r[2][1], scale * r[2][2], t[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]
    return matrix, rms


def _translation_matrix(delta):
    return [
        [1.0, 0.0, 0.0, delta[0]],
        [0.0, 1.0, 0.0, delta[1]],
        [0.0, 0.0, 1.0, delta[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]


# ---------------------------------------------------------------------------
# geometry sampling for similarity fitting
# ---------------------------------------------------------------------------

def _sample_point(p):
    return (float(p.X), float(p.Y), float(p.Z))


def _sample_surface(surface, limit):
    dom_u = surface.Domain(0)
    dom_v = surface.Domain(1)
    side = max(2, min(7, int(math.sqrt(limit))))
    points = []
    for iu in range(side):
        fu = iu / float(side - 1)
        u = dom_u.T0 + (dom_u.T1 - dom_u.T0) * fu
        for iv in range(side):
            fv = iv / float(side - 1)
            v = dom_v.T0 + (dom_v.T1 - dom_v.T0) * fv
            try:
                points.append(_sample_point(surface.PointAt(u, v)))
            except Exception:
                pass
    return points


def _sample_brep(brep, limit):
    try:
        faces = list(brep.Faces)
    except Exception:
        return []
    if not faces:
        return []
    per_face = 9
    max_faces = max(1, min(len(faces), limit // per_face))
    face_indices = _even_indices(len(faces), max_faces)
    points = []
    for fi in face_indices:
        try:
            surface = faces[fi].UnderlyingSurface()
            points.extend(_sample_surface(surface, per_face))
        except Exception:
            pass
    return points[:limit]


def _sample_curve(curve, limit):
    try:
        dom = curve.Domain
    except Exception:
        return []
    count = min(limit, 33)
    points = []
    for i in range(count):
        f = i / float(count - 1)
        t = dom.T0 + (dom.T1 - dom.T0) * f
        try:
            points.append(_sample_point(curve.PointAt(t)))
        except Exception:
            pass
    return points


def sample_geometry_points(geom):
    """Return deterministic world-space sample points for a geometry object.

    The same sampling applied to the same geometry before and after restoring
    a snapshot yields point correspondences for transform fitting.
    """
    if geom is None:
        return []
    try:
        if isinstance(geom, Rhino.Geometry.Mesh):
            verts = geom.Vertices
            count = verts.Count
            points = []
            for i in _even_indices(count, MAX_SAMPLE_POINTS):
                v = verts[i]
                points.append((float(v.X), float(v.Y), float(v.Z)))
            return points
        if isinstance(geom, Rhino.Geometry.Brep):
            return _sample_brep(geom, MAX_SAMPLE_POINTS)
        if isinstance(geom, Rhino.Geometry.Extrusion):
            try:
                return _sample_brep(geom.ToBrep(), MAX_SAMPLE_POINTS)
            except Exception:
                return []
        if isinstance(geom, Rhino.Geometry.SubD):
            points = []
            try:
                verts = geom.Vertices
                count = verts.Count
                for i in _even_indices(count, MAX_SAMPLE_POINTS):
                    v = verts[i]
                    p = getattr(v, "ControlNetPoint", None)
                    if p is None:
                        p = getattr(v, "SurfacePoint", None)
                    if p is not None:
                        points.append(_sample_point(p))
            except Exception:
                pass
            return points
        if isinstance(geom, Rhino.Geometry.Surface):
            return _sample_surface(geom, MAX_SAMPLE_POINTS)
        if isinstance(geom, Rhino.Geometry.Curve):
            return _sample_curve(geom, MAX_SAMPLE_POINTS)
        if isinstance(geom, Rhino.Geometry.PointCloud):
            points = []
            try:
                count = geom.Count
                for i in _even_indices(count, MAX_SAMPLE_POINTS):
                    p = geom[i]
                    points.append((float(p.X), float(p.Y), float(p.Z)))
            except Exception:
                pass
            return points
        if isinstance(geom, Rhino.Geometry.Point):
            return [_sample_point(geom.Location)]
        if isinstance(geom, Rhino.Geometry.TextDot):
            return [_sample_point(geom.Point)]
        if isinstance(geom, Rhino.Geometry.AnnotationBase):
            # A text/dimension annotation plane carries position and rotation.
            plane = getattr(geom, "Plane", None)
            if plane is not None:
                return [
                    _sample_point(plane.Origin),
                    _sample_point(plane.PointAt(1.0, 0.0)),
                    _sample_point(plane.PointAt(0.0, 1.0)),
                ]
    except Exception:
        return []
    return []


# ---------------------------------------------------------------------------
# Rhino document helpers
# ---------------------------------------------------------------------------

def _run_script(script):
    return bool(Rhino.RhinoApp.RunScript(script, False))


def _wait_idle():
    try:
        Rhino.RhinoApp.Wait()
    except Exception:
        pass


def _view_fingerprint(doc):
    view = doc.Views.ActiveView
    if view is None:
        return None
    vp = view.ActiveViewport
    fr = vp.GetFrustum()
    values = [
        vp.CameraLocation.X, vp.CameraLocation.Y, vp.CameraLocation.Z,
        vp.CameraDirection.X, vp.CameraDirection.Y, vp.CameraDirection.Z,
        vp.CameraUp.X, vp.CameraUp.Y, vp.CameraUp.Z,
        vp.CameraX.X, vp.CameraX.Y, vp.CameraX.Z,
        vp.CameraY.X, vp.CameraY.Y, vp.CameraY.Z,
        vp.CameraZ.X, vp.CameraZ.Y, vp.CameraZ.Z,
        vp.Camera35mmLensLength,
        fr[1], fr[2], fr[3], fr[4], fr[5], fr[6],
        bool(vp.IsPerspectiveProjection), bool(vp.IsParallelProjection),
    ]
    return (
        _text(vp.Name or ""),
        tuple(round(float(value), 6) for value in values),
    )


def wait_for_view_settle(doc, min_elapsed=0.6, quiet_time=0.45, timeout=8.0, interval=0.08):
    """Wait while Rhino animates or lazily updates a restored viewport.

    Rhino 8/9 can update the active viewport asynchronously after restoring a
    snapshot. Polling the camera fingerprint until it stays unchanged avoids
    capturing an intermediate camera state. RhinoApp.Wait() pumps the UI queue
    so animation timers can finish.
    """
    start = time.time()
    last = _view_fingerprint(doc)
    stable_since = start
    while True:
        now = time.time()
        if now - start >= timeout:
            return False
        _wait_idle()
        time.sleep(interval)
        now = time.time()
        current = _view_fingerprint(doc)
        if current != last:
            last = current
            stable_since = now
            continue
        if now - start >= min_elapsed and now - stable_since >= quiet_time:
            return True


def _quote_snapshot_name(name):
    if not name:
        raise SnapshotExportError("An empty snapshot name cannot be restored by script.")
    if '"' in name or "\r" in name or "\n" in name:
        raise SnapshotExportError(
            'Snapshot name %r contains a double quote or line break and cannot be restored by script.' % name
        )
    return u'"%s"' % name


def _snapshot_names(doc):
    try:
        return [_text(n) for n in doc.Snapshots.Names]
    except Exception:
        return [str(n) for n in doc.Snapshots.Names]


def _restore_snapshot(doc, name):
    if not _run_script(u"_-Snapshots _Restore %s _Enter _Enter" % _quote_snapshot_name(name)):
        raise SnapshotExportError(u"Rhino could not restore snapshot %r." % name)
    _wait_idle()
    if not wait_for_view_settle(doc):
        raise SnapshotExportError(
            u"Viewport did not settle after restoring snapshot %r. "
            u"Disable snapshot restore animation or try again." % name)


def _save_snapshot(doc, name):
    if not _run_script(u"_-Snapshots _Save %s _Enter" % _quote_snapshot_name(name)):
        raise SnapshotExportError(u"Rhino could not save snapshot %r." % name)
    _wait_idle()


def _delete_snapshot(doc, name):
    if not _run_script(u"_-Snapshots _Delete %s _Enter" % _quote_snapshot_name(name)):
        raise SnapshotExportError(u"Rhino could not delete snapshot %r." % name)
    _wait_idle()


def _choose_temp_name(existing_names):
    candidate = TEMP_SNAPSHOT_BASE
    suffix = 1
    while candidate in existing_names:
        suffix += 1
        candidate = "%s_%d" % (TEMP_SNAPSHOT_BASE, suffix)
    return candidate


def _doc_layers(doc):
    layers = []
    for layer in doc.Layers:
        try:
            if layer.IsDeleted:
                continue
        except Exception:
            pass
        layers.append(layer)
    return layers


def _layer_path(doc, layer):
    try:
        full = layer.FullPath
        if full:
            return _text(full)
    except Exception:
        pass
    by_id = {}
    for item in _doc_layers(doc):
        by_id[str(item.Id)] = item
    parts = []
    seen = set()
    current = layer
    while current is not None:
        current_id = str(current.Id)
        if current_id in seen:
            break
        seen.add(current_id)
        parts.append(_text(current.Name or ""))
        parent_id = str(current.ParentLayerId)
        if parent_id not in by_id or parent_id == current_id:
            break
        current = by_id[parent_id]
    return u"::".join(reversed(parts))


def _layer_infos(doc):
    result = []
    for layer in _doc_layers(doc):
        result.append({
            "id": str(layer.Id),
            "name": _text(layer.Name or ""),
            "path": _layer_path(doc, layer),
        })
    return result


def _all_objects(doc):
    settings = Rhino.DocObjects.ObjectEnumeratorSettings()
    for prop in ("HiddenObjects", "LockedObjects", "NormalObjects", "ActiveObjects", "ReferenceObjects"):
        try:
            setattr(settings, prop, True)
        except Exception:
            pass
    try:
        objects = list(doc.Objects.GetObjectList(settings))
    except Exception:
        objects = list(doc.Objects.GetObjectList(Rhino.DocObjects.ObjectType.AnyObject))
    return [obj for obj in objects if obj is not None and not obj.IsDeleted]


def _geometry_bbox_center(geom):
    try:
        bbox = geom.GetBoundingBox(True)
        return _sample_point(bbox.Center)
    except Exception:
        return None


def _object_layer_id(doc, obj):
    try:
        layer = doc.Layers[obj.Attributes.LayerIndex]
        return str(layer.Id)
    except Exception:
        return None


def _object_type_name(geom):
    try:
        return str(geom.ObjectType)
    except Exception:
        return type(geom).__name__


def _is_instance_object(obj):
    try:
        return isinstance(obj, Rhino.DocObjects.InstanceObject)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# baseline and snapshot capture
# ---------------------------------------------------------------------------

def _capture_baseline(doc):
    objects = []
    for obj in _all_objects(doc):
        guid = str(obj.Attributes.ObjectId)
        geom = obj.Geometry
        instance = _is_instance_object(obj)
        record = {
            "id": guid,
            "name": _text(obj.Attributes.Name or ""),
            "type": _object_type_name(geom),
            "kind": "instance" if instance else "geometry",
            "layer_id": _object_layer_id(doc, obj),
            "transform_space": "instance_absolute" if instance else "baseline_to_snapshot",
        }
        if instance:
            try:
                definition = obj.InstanceDefinition
                if definition is not None:
                    record["definition_id"] = str(definition.Id)
                    record["definition_name"] = _text(definition.Name or "")
            except Exception:
                pass
        samples = [] if instance else sample_geometry_points(geom)
        bbox_center = _geometry_bbox_center(geom)
        objects.append({
            "meta": record,
            "samples": samples,
            "bbox_center": bbox_center,
            "is_instance": instance,
        })
    return objects


def _camera_from_viewport_info(vp, view_name):
    """Build camera JSON data from a Rhino.DocObjects.ViewportInfo."""
    try:
        frustum = {
            "left": _round(vp.FrustumLeft),
            "right": _round(vp.FrustumRight),
            "bottom": _round(vp.FrustumBottom),
            "top": _round(vp.FrustumTop),
            "near": _round(vp.FrustumNear),
            "far": _round(vp.FrustumFar),
        }
    except Exception:
        values = vp.GetFrustum()
        frustum = {
            "left": _round(values[1]),
            "right": _round(values[2]),
            "bottom": _round(values[3]),
            "top": _round(values[4]),
            "near": _round(values[5]),
            "far": _round(values[6]),
        }
    camera = {
        "location": _rpt(vp.CameraLocation),
        "direction": _rvec(vp.CameraDirection),
        "up": _rvec(vp.CameraUp),
        "x_axis": _rvec(vp.CameraX),
        "y_axis": _rvec(vp.CameraY),
        "z_axis": _rvec(vp.CameraZ),
        "projection": "perspective" if vp.IsPerspectiveProjection else "parallel",
        "lens_mm": _round(vp.Camera35mmLensLength, 6),
        "view_name": _text(view_name or ""),
        "frustum": frustum,
    }
    viewport = [0, 0]
    try:
        port = vp.GetScreenPort()
        if port is not None:
            width, height = int(port.Width), int(port.Height)
            if width > 0 and height > 0:
                viewport = [width, height]
    except Exception:
        pass
    camera["viewport"] = viewport
    return camera


def _capture_named_views(doc):
    """Return one view record per Rhino named view, preserving view names."""
    views = []
    try:
        named_views = list(doc.NamedViews)
    except Exception as exc:
        raise SnapshotExportError("Could not enumerate named views: %s" % exc)
    for index, named_view in enumerate(named_views):
        name = _text(getattr(named_view, "Name", "") or "")
        if not name:
            name = u"Named View %02d" % (index + 1)
        try:
            viewport_info = named_view.Viewport
            if viewport_info is None:
                raise SnapshotExportError("named view has no viewport")
            camera = _camera_from_viewport_info(viewport_info, name)
        except SnapshotExportError:
            raise
        except Exception as exc:
            raise SnapshotExportError("Could not read named view %r: %s" % (name, exc))
        views.append({
            "name": name,
            "index": index,
            "camera": camera,
        })
    return views


def _capture_layers(doc):
    states = {}
    for layer in _doc_layers(doc):
        try:
            states[str(layer.Id)] = bool(layer.IsVisible)
        except Exception:
            pass
    return states


def _capture_snapshot(doc, baseline_objects):
    states = {}
    warnings = []

    for record in baseline_objects:
        meta = record["meta"]
        guid = meta["id"]
        obj = doc.Objects.FindId(Guid(meta["id"]))
        if obj is None or obj.IsDeleted:
            states[guid] = {"visible": False, "fit": "unavailable"}
            warnings.append("%s (%s) is missing in this snapshot" % (meta["name"] or "<unnamed>", guid))
            continue

        state = {"visible": bool(obj.Visible)}
        if meta["kind"] == "instance":
            try:
                xform = obj.InstanceXform
                matrix = _matrix_rows(xform)
            except Exception as exc:
                state["fit"] = "unavailable"
                warnings.append("%s: could not read InstanceXform (%s)" % (meta["name"] or guid, exc))
                states[guid] = state
                continue
            if not _is_identity(matrix):
                state["transform"] = _flatten(matrix)
                state["fit"] = "exact"
            states[guid] = state
            continue

        # Regular geometry: fit source samples to the restored geometry.
        geom = obj.Geometry
        current_samples = sample_geometry_points(geom)
        baseline_samples = record["samples"]
        fit = None
        if baseline_samples and len(baseline_samples) == len(current_samples):
            fit = _fit_similarity(baseline_samples, current_samples) if current_samples else None
        if fit is not None:
            matrix, rms = fit
            baseline_bbox = record["bbox_center"]
            current_bbox = _geometry_bbox_center(geom)
            extent = 1.0
            if baseline_bbox is not None and current_bbox is not None:
                extent = max(1e-9, math.sqrt(sum((current_bbox[i] - baseline_bbox[i]) ** 2 for i in range(3))))
                try:
                    bbox = geom.GetBoundingBox(True)
                    diag = bbox.Max - bbox.Min
                    extent = max(extent, math.sqrt(diag.X * diag.X + diag.Y * diag.Y + diag.Z * diag.Z))
                except Exception:
                    pass
            relative = rms / extent if extent > 1e-9 else rms
            if _is_identity(matrix):
                states[guid] = state
            elif relative <= FIT_RELATIVE_TOLERANCE:
                state["transform"] = _flatten_rounded(matrix)
                state["fit"] = "similarity"
                state["error"] = _round(relative, 9)
                states[guid] = state
            else:
                centroid_delta = None
                if record["bbox_center"] is not None and current_bbox is not None:
                    centroid_delta = [current_bbox[i] - record["bbox_center"][i] for i in range(3)]
                if centroid_delta is not None and max(abs(v) for v in centroid_delta) > 1e-7:
                    state["transform"] = _flatten_rounded(_translation_matrix(centroid_delta))
                    state["fit"] = "translation"
                    state["error"] = _round(relative, 9)
                else:
                    state["fit"] = "unavailable" if centroid_delta is None else "identity_unavailable"
                states[guid] = state
                warnings.append(
                    "%s: geometry changed between baseline and snapshot (residual %.6g); "
                    "only translation is used%s" % (
                        meta["name"] or guid, relative,
                        "" if centroid_delta is not None and state.get("fit") == "translation" else " (no offset)"))
        else:
            baseline_bbox = record["bbox_center"]
            current_bbox = _geometry_bbox_center(geom)
            if baseline_bbox is not None and current_bbox is not None:
                delta = [current_bbox[i] - baseline_bbox[i] for i in range(3)]
                if max(abs(v) for v in delta) > 1e-7:
                    state["transform"] = _flatten_rounded(_translation_matrix(delta))
                    state["fit"] = "translation"
                else:
                    state["fit"] = "translation"
                warnings.append(
                    "%s: geometry type %s has no sample-based fit; only bounding-box translation is used"
                    % (meta["name"] or guid, meta["type"]))
            else:
                state["fit"] = "unavailable"
                warnings.append("%s: cannot determine position" % (meta["name"] or guid))
            states[guid] = state

    return {
        "layers": _capture_layers(doc),
        "objects": states,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# public entry points
# ---------------------------------------------------------------------------

def _json_path_for_document(doc):
    if not doc.Path:
        raise SnapshotExportError("Save the .3dm document before exporting snapshots.")
    return os.path.splitext(doc.Path)[0] + ".json"


def export_snapshots(doc=None, output_path=None, require_saved=True, log=None):
    """Export all snapshots and named views of ``doc`` to JSON.

    Returns a dictionary with the result. Raises SnapshotExportError on error.
    With ``require_saved=True`` the document must have a path and no unsaved
    changes so that its current state matches the .3dm file on disk.
    """
    if log is None:
        log = lambda message: Rhino.RhinoApp.WriteLine(_text(message))
    if doc is None:
        doc = sc.doc
    if doc is None:
        raise SnapshotExportError("No active Rhino document.")

    saved_path = doc.Path
    if output_path is None:
        output_path = _json_path_for_document(doc)
    if require_saved:
        if not saved_path or not os.path.exists(saved_path):
            raise SnapshotExportError("Save the .3dm document before exporting snapshots.")
        if doc.Modified:
            raise SnapshotExportError(
                "The document has unsaved changes. Save it, then run the snapshot export again.")

    original_names = _snapshot_names(doc)
    if not original_names:
        raise SnapshotExportError("The document has no snapshots to export.")

    for name in original_names:
        _quote_snapshot_name(name)  # validate names before changing anything

    temp_name = _choose_temp_name(set(original_names))
    baseline_objects = _capture_baseline(doc)
    layer_infos = _layer_infos(doc)
    named_views = _capture_named_views(doc)

    temp_created = False
    state_restored = False
    capture_error = None
    snapshots = []

    try:
        _save_snapshot(doc, temp_name)
        names_after_save = _snapshot_names(doc)
        if temp_name not in names_after_save:
            raise SnapshotExportError("Temporary safety snapshot was not created.")
        temp_created = True

        for index, name in enumerate(original_names):
            log(u"import_3dm snapshots: restoring %d/%d %s" % (index + 1, len(original_names), name))
            _restore_snapshot(doc, name)
            captured = _capture_snapshot(doc, baseline_objects)
            captured["name"] = name
            captured["index"] = index
            snapshots.append(captured)
            for warning in captured.get("warnings", []):
                log(u"  warning: %s" % warning)

    except Exception as exc:
        capture_error = exc
    finally:
        if temp_created:
            if capture_error is not None or not snapshots:
                try:
                    _restore_snapshot(doc, temp_name)
                    state_restored = True
                except Exception as restore_exc:
                    log(u"import_3dm snapshots: ERROR restoring safety snapshot: %s" % restore_exc)
            else:
                try:
                    _restore_snapshot(doc, temp_name)
                    state_restored = True
                except Exception as restore_exc:
                    log(u"import_3dm snapshots: ERROR restoring safety snapshot: %s" % restore_exc)
            if state_restored:
                try:
                    _delete_snapshot(doc, temp_name)
                    log(u"import_3dm snapshots: temporary snapshot removed")
                except Exception as delete_exc:
                    log(u"import_3dm snapshots: ERROR deleting temporary snapshot: %s" % delete_exc)
            names_now = _snapshot_names(doc)
            if names_now != original_names:
                log(u"import_3dm snapshots: WARNING snapshot list differs from original after cleanup: %r" % names_now)

    if capture_error is not None:
        if isinstance(capture_error, SnapshotExportError):
            raise capture_error
        raise SnapshotExportError("Snapshot export failed: %s" % capture_error)

    if not state_restored:
        raise SnapshotExportError(
            "Could not restore the starting document state. Do not save the document; close it without saving.")

    payload = {
        "schema": SCHEMA,
        "version": SCHEMA_VERSION,
        "generator": {"name": GENERATOR, "version": GENERATOR_VERSION},
        "source": {
            "document_name": os.path.basename(saved_path) if saved_path else None,
            "rhino_version": str(Rhino.RhinoApp.Version),
            "units": str(doc.ModelUnitSystem),
            "unit_to_meters": _round(
                Rhino.RhinoMath.UnitScale(doc.ModelUnitSystem, Rhino.UnitSystem.Meters), 12),
            "exported_utc": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        "layers": layer_infos,
        "objects": [record["meta"] for record in baseline_objects],
        "views": named_views,
        "snapshots": snapshots,
    }

    temporary_path = output_path + ".tmp"
    try:
        with open(temporary_path, "wb") as handle:
            handle.write(json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"))
        if os.path.exists(output_path):
            os.remove(output_path)
        os.rename(temporary_path, output_path)
    except Exception as exc:
        try:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
        except Exception:
            pass
        raise SnapshotExportError("Could not write %s: %s" % (output_path, exc))

    object_count = len(payload["objects"])
    warning_count = sum(len(item.get("warnings", [])) for item in snapshots)
    log(u"import_3dm snapshots: wrote %s (%d snapshots, %d views, %d objects, %d warnings)" % (
        output_path, len(snapshots), len(named_views), object_count, warning_count))
    return {
        "path": output_path,
        "snapshot_count": len(snapshots),
        "view_count": len(named_views),
        "object_count": object_count,
        "warning_count": warning_count,
    }


def main():
    try:
        result = export_snapshots()
        Rhino.RhinoApp.WriteLine(u"import_3dm snapshots: OK - %s" % result["path"])
    except SnapshotExportError as exc:
        Rhino.RhinoApp.WriteLine(u"import_3dm snapshots: ERROR - %s" % exc)
    except Exception:
        Rhino.RhinoApp.WriteLine(u"import_3dm snapshots: UNEXPECTED ERROR\n%s" % traceback.format_exc())


if __name__ == "__main__":
    main()
