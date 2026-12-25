# MIT License

# Copyright (c) 2026 coteo76 (fork modifications)

# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:

# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.

# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

"""Read scene JSON files written by rhino/export_snapshots.py and apply them
to the Blender scene.

Snapshots are stepped animation states (layer and object visibility plus
object transforms). Named views from Rhino are imported as independent static
cameras, keeping their Rhino names. Transforms are interpolated smoothly
between snapshot frames; visibility is constant because it is boolean.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

try:  # optional at import time; needed for layer inventory / dialog helpers
    import rhino3dm
except Exception:  # pragma: no cover - only when running outside Blender
    rhino3dm = None

SCHEMA = "import_3dm.snapshots"
SCHEMA_VERSION = 2
NAMED_VIEWS_COLLECTION = "Named Views"
SNAPSHOT_OWNER_PROP = "rh_snapshot_owner"
SNAPSHOT_KIND_PROP = "rh_snapshot_kind"
SNAPSHOT_ACTION_PROP = "rh_snapshot_action"
SCENE_MARKER_MANIFEST = "import_3dm_snapshot_markers"


class SnapshotError(Exception):
    """Raised when snapshot JSON data cannot be read or applied."""


# ---------------------------------------------------------------------------
# inspection helpers (dialog + validation)
# ---------------------------------------------------------------------------

def snapshot_json_path(filepath):
    """Return the JSON path next to a .3dm file with the same base name."""
    return str(Path(filepath).with_suffix(".json"))


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _vec3(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 3 or not all(_is_number(v) for v in value):
        raise SnapshotError(f"{label} must be a list of 3 numbers")
    return (float(value[0]), float(value[1]), float(value[2]))


def _matrix16(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 16 or not all(_is_number(v) for v in value):
        raise SnapshotError(f"{label} must be a list of 16 numbers")
    return tuple(float(v) for v in value)


def _validate_camera(camera, label):
    if not isinstance(camera, dict):
        raise SnapshotError(f"{label}: camera is missing")
    projection = camera.get("projection")
    if projection not in ("perspective", "parallel"):
        raise SnapshotError(f"{label}: camera.projection must be 'perspective' or 'parallel'")
    normalized = {
        "location": _vec3(camera.get("location"), f"{label}: camera.location"),
        "x_axis": _vec3(camera.get("x_axis"), f"{label}: camera.x_axis"),
        "y_axis": _vec3(camera.get("y_axis"), f"{label}: camera.y_axis"),
        "z_axis": _vec3(camera.get("z_axis"), f"{label}: camera.z_axis"),
        "projection": projection,
        "lens_mm": float(camera.get("lens_mm", 50.0) or 50.0),
    }
    if not _is_number(camera.get("lens_mm", 50.0)):
        raise SnapshotError(f"{label}: camera.lens_mm must be a number")
    frustum = camera.get("frustum")
    if not isinstance(frustum, dict):
        raise SnapshotError(f"{label}: camera.frustum is missing")
    normalized_frustum = {}
    for key in ("left", "right", "bottom", "top", "near", "far"):
        value = frustum.get(key)
        if key in ("near", "far") and value is None:
            value = 0.001 if key == "near" else 1000.0
        if not _is_number(value):
            raise SnapshotError(f"{label}: camera.frustum.{key} must be a number")
        normalized_frustum[key] = float(value)
    if normalized_frustum["right"] <= normalized_frustum["left"] or normalized_frustum["top"] <= normalized_frustum["bottom"]:
        raise SnapshotError(f"{label}: camera frustum is empty or inverted")
    normalized["frustum"] = normalized_frustum
    viewport = camera.get("viewport")
    if isinstance(viewport, (list, tuple)) and len(viewport) == 2 and all(_is_number(v) for v in viewport):
        normalized["viewport"] = (int(viewport[0]), int(viewport[1]))
    return normalized


def _load_json(json_path):
    if not os.path.isfile(json_path):
        raise SnapshotError(f"Snapshot JSON not found: {json_path}")
    try:
        with open(json_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise SnapshotError(f"Could not read snapshot JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SnapshotError("Snapshot JSON root must be an object")
    if data.get("schema") != SCHEMA:
        raise SnapshotError(f"Unsupported JSON schema: {data.get('schema')!r} (expected {SCHEMA!r})")
    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version != SCHEMA_VERSION:
        raise SnapshotError(f"Unsupported snapshot JSON version: {version!r} (expected {SCHEMA_VERSION})")
    return data


def _normalize_snapshot_data(data):
    source = data.get("source") if isinstance(data.get("source"), dict) else {}
    layer_list = data.get("layers") if isinstance(data.get("layers"), list) else []

    object_list = data.get("objects")
    if not isinstance(object_list, list):
        raise SnapshotError("Snapshot JSON has no objects list")
    object_meta = {}
    for index, item in enumerate(object_list):
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            raise SnapshotError(f"objects[{index}] has no valid id")
        kind = item.get("kind", "geometry")
        if kind not in ("geometry", "instance"):
            raise SnapshotError(f"objects[{index}] has unknown kind {kind!r}")
        space = item.get("transform_space")
        if space is None:
            space = "instance_absolute" if kind == "instance" else "baseline_to_snapshot"
        object_meta[item["id"]] = {
            "id": item["id"],
            "name": str(item.get("name") or ""),
            "type": str(item.get("type") or ""),
            "kind": kind,
            "transform_space": space,
            "layer_id": item.get("layer_id"),
        }

    raw_views = data.get("views")
    if not isinstance(raw_views, list):
        raise SnapshotError("Snapshot JSON has no views list")
    views = []
    seen_view_names = set()
    for index, raw in enumerate(raw_views):
        label = f"views[{index}]"
        if not isinstance(raw, dict):
            raise SnapshotError(f"{label} must be an object")
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            raise SnapshotError(f"{label}.name must be a non-empty string")
        if name in seen_view_names:
            raise SnapshotError(f"{label}.name duplicates another named view: {name!r}")
        seen_view_names.add(name)
        camera = _validate_camera(raw.get("camera"), label)
        views.append({
            "index": index,
            "name": name,
            "camera": camera,
        })

    raw_snapshots = data.get("snapshots")
    if not isinstance(raw_snapshots, list) or not raw_snapshots:
        raise SnapshotError("Snapshot JSON contains no snapshots")

    snapshots = []
    for index, raw in enumerate(raw_snapshots):
        label = f"snapshots[{index}]"
        if not isinstance(raw, dict):
            raise SnapshotError(f"{label} must be an object")
        if "camera" in raw:
            raise SnapshotError(
                f"{label}.camera is not supported in JSON version {SCHEMA_VERSION}; "
                "cameras come from named views"
            )
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            name = f"Snapshot {index + 1:02d}"
        raw_objects = raw.get("objects", {})
        if not isinstance(raw_objects, dict):
            raise SnapshotError(f"{label}.objects must be an object")
        states = {}
        for object_id, state in raw_objects.items():
            if not isinstance(state, dict):
                raise SnapshotError(f"{label}.objects[{object_id!r}] must be an object")
            visible = state.get("visible", True)
            if not isinstance(visible, bool):
                raise SnapshotError(f"{label}.objects[{object_id!r}].visible must be a boolean")
            normalized = {
                "visible": visible,
                "hidden": bool(state.get("hidden", False)),
                "fit": state.get("fit"),
            }
            if "transform" in state and state["transform"] is not None:
                normalized["transform"] = _matrix16(
                    state["transform"], f"{label}.objects[{object_id!r}].transform")
            if isinstance(state.get("error"), (int, float)) and not isinstance(state.get("error"), bool):
                normalized["error"] = float(state["error"])
            states[object_id] = normalized
        layers = raw.get("layers", {})
        if not isinstance(layers, dict):
            layers = {}
        snapshots.append({
            "index": index,
            "name": name,
            "layers": {str(k): bool(v) for k, v in layers.items()},
            "objects": states,
            "warnings": list(raw.get("warnings", [])) if isinstance(raw.get("warnings"), list) else [],
        })

    return {
        "source": source,
        "layers": layer_list,
        "objects": object_meta,
        "views": views,
        "snapshots": snapshots,
    }


def load_snapshot_data(filepath_3dm):
    """Load and validate the snapshot JSON next to ``filepath_3dm``."""
    json_path = snapshot_json_path(filepath_3dm)
    return _normalize_snapshot_data(_load_json(json_path)), json_path


def inspect_snapshot_file(filepath_3dm):
    """Return availability/validation information for the dialog."""
    json_path = snapshot_json_path(filepath_3dm)
    info = {
        "path": json_path,
        "filename": os.path.basename(json_path),
        "exists": os.path.isfile(json_path),
        "valid": False,
        "error": None,
        "count": 0,
        "names": [],
        "view_count": 0,
        "view_names": [],
    }
    if not info["exists"]:
        info["error"] = f"No snapshot JSON found next to the .3dm ({info['filename']})"
        return info
    try:
        data = _normalize_snapshot_data(_load_json(json_path))
    except SnapshotError as exc:
        info["error"] = str(exc)
        return info
    info["valid"] = True
    info["count"] = len(data["snapshots"])
    info["names"] = [item["name"] for item in data["snapshots"]]
    info["view_count"] = len(data["views"])
    info["view_names"] = [item["name"] for item in data["views"]]
    return info


def _layer_is_visible(layer):
    visible = getattr(layer, "IsVisible", None)
    if visible is None:
        visible = getattr(layer, "Visible", True)
    return bool(visible)


def _layer_path(model, layer):
    try:
        full = layer.FullPath
        if full:
            return full
    except Exception:
        pass
    by_id = {str(item.Id): item for item in model.Layers}
    parts = []
    seen = set()
    current = layer
    while current is not None:
        cid = str(current.Id)
        if cid in seen:
            break
        seen.add(cid)
        parts.append(current.Name or "")
        parent_id = str(current.ParentLayerId)
        if parent_id not in by_id or parent_id == cid:
            break
        current = by_id[parent_id]
    return "::".join(reversed(parts))


def inspect_3dm_layers(filepath_3dm):
    """Return layers that contain top-level objects, in layer table order."""
    if rhino3dm is None:
        raise SnapshotError("rhino3dm is not available")
    try:
        model = rhino3dm.File3dm.Read(filepath_3dm)
    except Exception as exc:
        raise SnapshotError(f"Could not read .3dm file: {exc}") from exc
    if model is None:
        raise SnapshotError("Could not read .3dm file")
    layers = list(model.Layers)
    layer_by_index = {layer.Index: layer for layer in layers}
    counts = {}
    for obj in model.Objects:
        attr = obj.Attributes
        if getattr(attr, "IsInstanceDefinitionObject", False):
            continue
        counts[attr.LayerIndex] = counts.get(attr.LayerIndex, 0) + 1
    result = []
    for layer in layers:
        layer_index = layer.Index
        if layer_index not in layer_by_index:
            continue
        count = counts.get(layer_index, 0)
        if count <= 0:
            continue
        result.append({
            "id": str(layer.Id),
            "index": layer_index,
            "name": layer.Name or "",
            "path": _layer_path(model, layer),
            "object_count": count,
            "hidden": not _layer_is_visible(layer),
        })
    return result


def inspect_import_dialog(filepath_3dm):
    """Collect everything the options dialog needs for a selected .3dm."""
    try:
        layers = inspect_3dm_layers(filepath_3dm)
        layers_error = None
    except SnapshotError as exc:
        layers = []
        layers_error = str(exc)
    return {
        "layers": layers,
        "layers_error": layers_error,
        "snapshot": inspect_snapshot_file(filepath_3dm),
    }


# ---------------------------------------------------------------------------
# transform helpers
# ---------------------------------------------------------------------------

def _matrix_from_flat(flat):
    return Matrix([
        [flat[0], flat[1], flat[2], flat[3]],
        [flat[4], flat[5], flat[6], flat[7]],
        [flat[8], flat[9], flat[10], flat[11]],
        [flat[12], flat[13], flat[14], flat[15]],
    ])


def _scaled_transform(flat, scale):
    """Convert a Rhino-unit 4x4 matrix to Blender units (uniform scale)."""
    matrix = _matrix_from_flat(flat) if flat is not None else Matrix.Identity(4)
    for row in range(3):
        matrix[row][3] *= scale
    return matrix


def _camera_matrix_world(camera, scale, origin_delta):
    x_axis = Vector(camera["x_axis"])
    y_axis = Vector(camera["y_axis"])
    z_axis = Vector(camera["z_axis"])
    # Same convention as the existing named-view importer.
    matrix = Matrix((
        (x_axis.x, x_axis.y, x_axis.z, 0.0),
        (y_axis.x, y_axis.y, y_axis.z, 0.0),
        (z_axis.x, z_axis.y, z_axis.z, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))
    matrix.invert()
    location = Vector(camera["location"]) * scale
    matrix[0][3] = location.x
    matrix[1][3] = location.y
    matrix[2][3] = location.z
    return Matrix.Translation(origin_delta) @ matrix


def _matrices_close(a, b, eps=1e-6):
    for row in range(4):
        for col in range(4):
            if abs(a[row][col] - b[row][col]) > eps:
                return False
    return True


# ---------------------------------------------------------------------------
# Blender animation helpers (Blender 4.x and 5.x Action APIs)
# ---------------------------------------------------------------------------

def _iter_action_fcurves(action):
    if action is None:
        return
    legacy = getattr(action, "fcurves", None)
    if legacy is not None:
        for fcurve in legacy:
            yield fcurve
        return
    for layer in getattr(action, "layers", []):
        for strip in getattr(layer, "strips", []):
            for channelbag in getattr(strip, "channelbags", []):
                for fcurve in channelbag.fcurves:
                    yield fcurve


_TRANSFORM_DATA_PATHS = {
    "location", "rotation_quaternion", "rotation_euler", "scale",
}
_VISIBILITY_DATA_PATHS = {"hide_viewport", "hide_render"}


def _configure_action_interpolation(obj):
    """Smooth transforms between snapshots, keep boolean visibility stepped."""
    animation_data = getattr(obj, "animation_data", None)
    action = animation_data.action if animation_data else None
    for fcurve in _iter_action_fcurves(action):
        if fcurve.data_path in _VISIBILITY_DATA_PATHS:
            for point in fcurve.keyframe_points:
                point.interpolation = 'CONSTANT'
        elif fcurve.data_path in _TRANSFORM_DATA_PATHS:
            for point in fcurve.keyframe_points:
                point.interpolation = 'BEZIER'
                point.handle_left_type = 'AUTO_CLAMPED'
                point.handle_right_type = 'AUTO_CLAMPED'
            fcurve.update()
    if action is not None:
        obj[SNAPSHOT_ACTION_PROP] = action.name


def _tag_snapshot_object(obj, owner):
    obj[SNAPSHOT_OWNER_PROP] = owner


def _clear_props(obj, prefix="rh_snapshot_"):
    for key in list(obj.keys()):
        if key.startswith(prefix):
            try:
                del obj[key]
            except Exception:
                pass


def _load_marker_manifest(scene):
    raw = scene.get(SCENE_MARKER_MANIFEST)
    if not raw:
        return []
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return []
    if not isinstance(value, list):
        return []
    return value


def _store_marker_manifest(scene, entries):
    if entries:
        scene[SCENE_MARKER_MANIFEST] = json.dumps(entries)
    elif SCENE_MARKER_MANIFEST in scene:
        try:
            del scene[SCENE_MARKER_MANIFEST]
        except Exception:
            pass


def _remove_scope_markers(scene, scope):
    manifest = _load_marker_manifest(scene)
    remove = {(entry.get("name"), entry.get("frame")) for entry in manifest if entry.get("scope") == scope}
    if remove:
        for marker in list(scene.timeline_markers):
            if (marker.name, marker.frame) in remove:
                try:
                    scene.timeline_markers.remove(marker)
                except Exception:
                    pass
    remaining = [entry for entry in manifest if entry.get("scope") != scope]
    _store_marker_manifest(scene, remaining)
    return remaining


def _cleanup_previous(context, toplayer, scope):
    """Remove generated named-view cameras, animation and markers for this import."""
    scene = context.scene
    for obj in list(bpy.data.objects):
        if obj.get(SNAPSHOT_OWNER_PROP) != scope:
            continue
        kind = obj.get(SNAPSHOT_KIND_PROP)
        if kind == "camera":
            data = obj.data
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
            except Exception:
                pass
            if isinstance(data, bpy.types.Camera) and data.users == 0:
                try:
                    bpy.data.cameras.remove(data)
                except Exception:
                    pass
            continue
        # Animated object: only touch animation data that this importer created.
        animation_data = getattr(obj, "animation_data", None)
        stored_action = obj.get(SNAPSHOT_ACTION_PROP)
        if animation_data is not None and animation_data.action is not None:
            action = animation_data.action
            if not stored_action or action.name == stored_action:
                try:
                    obj.animation_data_clear()
                except Exception:
                    pass
                if action.users == 0:
                    try:
                        bpy.data.actions.remove(action)
                    except Exception:
                        pass
        _clear_props(obj)

    _remove_scope_markers(scene, scope)


def _get_camera_collection(toplayer):
    for child in toplayer.children:
        if child.get(SNAPSHOT_KIND_PROP) == "cameras":
            return child
    collection = bpy.data.collections.new(name=NAMED_VIEWS_COLLECTION)
    collection[SNAPSHOT_KIND_PROP] = "cameras"
    toplayer.children.link(collection)
    return collection


def _hidden_collection_names(root):
    hidden = set()

    def walk(collection, parent_hidden):
        is_hidden = parent_hidden or collection.hide_viewport
        if is_hidden:
            hidden.add(collection.name)
        for child in collection.children:
            walk(child, is_hidden)

    walk(root, False)
    return hidden


def _imported_objects(toplayer):
    hidden = _hidden_collection_names(toplayer)
    result = []
    for obj in toplayer.all_objects:
        collections = [c.name for c in obj.users_collection]
        if collections and all(name in hidden for name in collections):
            continue
        if obj.get("rh_kind") == "layer":
            continue
        if obj.get(SNAPSHOT_KIND_PROP) == "camera":
            continue
        result.append(obj)
    return result


def _collect_targets(toplayer):
    """Map Rhino source GUID -> list of imported Blender objects."""
    targets = {}
    for obj in _imported_objects(toplayer):
        instance_id = obj.get("rhinstance_rhid")
        if instance_id:
            key = str(instance_id)
        else:
            key = obj.get("rhid")
            if not key or str(key) == "None":
                continue
            key = str(key)
        targets.setdefault(key, []).append(obj)
    return targets


def _add_view_camera(context, toplayer, view, index, scale, origin_delta, owner):
    """Create one static Blender camera from a Rhino named view."""
    camera_data = view["camera"]
    name = view["name"]
    camera = bpy.data.cameras.new(name)
    if camera_data["projection"] == "perspective":
        camera.type = 'PERSP'
        camera.lens = camera_data["lens_mm"]
        camera.sensor_fit = 'HORIZONTAL'
        camera.sensor_width = 36.0
    else:
        camera.type = 'ORTHO'
        frustum = camera_data["frustum"]
        camera.sensor_fit = 'HORIZONTAL'
        camera.ortho_scale = max(1e-6, (frustum["right"] - frustum["left"]) * scale)
    frustum = camera_data["frustum"]
    camera.clip_start = max(0.001, frustum["near"] * scale)
    camera.clip_end = max(camera.clip_start + 0.001, frustum["far"] * scale)

    camera_object = bpy.data.objects.new(name, camera)
    collection = _get_camera_collection(toplayer)
    collection.objects.link(camera_object)
    camera_object.matrix_world = _camera_matrix_world(camera_data, scale, origin_delta)
    camera_object[SNAPSHOT_OWNER_PROP] = owner
    camera_object[SNAPSHOT_KIND_PROP] = "camera"
    camera_object["rh_view_index"] = index
    camera_object["rh_view_name"] = name
    return camera_object


# ---------------------------------------------------------------------------
# apply snapshots
# ---------------------------------------------------------------------------

def apply_snapshots(context, *, filepath, toplayer, scale, origin_delta, frame_step, scope, data=None):
    """Apply the scene JSON next to ``filepath`` to the imported scene.

    Creates one independent static camera per Rhino named view (keeping the
    Rhino view name), one timeline marker per snapshot (without binding a
    camera), keyframes visibility and transforms at ``1 + index * frame_step``.
    Transform channels use smooth Bezier interpolation with auto-clamped handles;
    boolean visibility channels stay constant. Named-view cameras never change
    with the animation.
    """
    if frame_step is None:
        frame_step = 10
    try:
        frame_step = int(frame_step)
    except (TypeError, ValueError) as exc:
        raise SnapshotError("Frames per snapshot must be an integer") from exc
    if frame_step < 1:
        raise SnapshotError("Frames per snapshot must be at least 1")

    if data is None:
        data, json_path = load_snapshot_data(filepath)
    else:
        json_path = snapshot_json_path(filepath)
    snapshots = data["snapshots"]
    views = data["views"]
    object_meta = data["objects"]
    scene = context.scene
    delta = Vector(origin_delta)

    _cleanup_previous(context, toplayer, scope)
    targets = _collect_targets(toplayer)

    mapped = {guid: objs for guid, objs in targets.items() if objs and guid in object_meta}
    mapped_objects = set()
    for objs in mapped.values():
        mapped_objects.update(objs)

    # Reset mapped objects to their imported baseline before creating animation.
    for guid, objs in mapped.items():
        meta = object_meta[guid]
        if meta["kind"] == "geometry":
            for obj in objs:
                obj.matrix_world = Matrix.Translation(delta)
        # Visibility baseline: imported objects are shown unless a snapshot says otherwise.
        for obj in objs:
            obj.hide_viewport = False
            obj.hide_render = False

    baseline_matrices = {obj: obj.matrix_world.copy() for obj in mapped_objects}
    visibility_targets = {}
    for obj in mapped_objects:
        targets_for_obj = [obj]
        for child in getattr(obj, "children_recursive", []):
            if child not in mapped_objects and child.get(SNAPSHOT_KIND_PROP) != "camera":
                targets_for_obj.append(child)
        visibility_targets[obj] = targets_for_obj

    for obj in [o for objs in mapped.values() for o in objs]:
        for child in visibility_targets.get(obj, []):
            child.hide_viewport = False
            child.hide_render = False

    frames = [1 + index * frame_step for index in range(len(snapshots))]
    transform_states = {obj: [] for obj in mapped_objects}  # obj -> [(frame, target matrix)]
    visibility_states = {}  # obj -> [(frame, visible)]
    missing_entries = 0

    for index, snapshot in enumerate(snapshots):
        frame = frames[index]
        for guid, objs in mapped.items():
            meta = object_meta[guid]
            state = snapshot["objects"].get(guid)
            if state is None:
                missing_entries += 1
                continue
            visible = bool(state["visible"])
            for obj in objs:
                for target in visibility_targets[obj]:
                    visibility_states.setdefault(target, []).append((frame, visible))
                flat = state.get("transform")
                local_matrix = _scaled_transform(flat, scale) if flat is not None else Matrix.Identity(4)
                target_matrix = Matrix.Translation(delta) @ local_matrix
                transform_states[obj].append((frame, target_matrix))

    animated_transform_objects = 0
    animated_visibility_objects = 0
    for obj, states in transform_states.items():
        if not states:
            continue
        baseline = baseline_matrices.get(obj)
        if all(_matrices_close(target, baseline) for _, target in states):
            continue
        obj.rotation_mode = 'QUATERNION'
        previous_quaternion = None
        for frame, target in states:
            obj.matrix_world = target.copy()
            quaternion = obj.rotation_quaternion.copy()
            if previous_quaternion is not None and quaternion.dot(previous_quaternion) < 0.0:
                quaternion = -quaternion
                obj.rotation_quaternion = quaternion
            previous_quaternion = quaternion.copy()
            obj.keyframe_insert(data_path="location", frame=frame)
            obj.keyframe_insert(data_path="rotation_quaternion", frame=frame)
            obj.keyframe_insert(data_path="scale", frame=frame)
        obj.matrix_world = baseline.copy()
        animated_transform_objects += 1
        _tag_snapshot_object(obj, scope)

    for obj, states in visibility_states.items():
        if not states:
            continue
        values = {value for _, value in states}
        if len(values) == 1:
            hidden = not next(iter(values))
            if hidden:
                obj.hide_viewport = True
                obj.hide_render = True
            continue
        for frame, visible in states:
            obj.hide_viewport = not visible
            obj.hide_render = not visible
            obj.keyframe_insert(data_path="hide_viewport", frame=frame)
            obj.keyframe_insert(data_path="hide_render", frame=frame)
        obj.hide_viewport = False
        obj.hide_render = False
        animated_visibility_objects += 1
        _tag_snapshot_object(obj, scope)

    # Smooth transform curves and stepped visibility curves for generated actions.
    for obj in {o for objs in mapped.values() for o in objs}:
        if obj.get(SNAPSHOT_OWNER_PROP) == scope:
            _configure_action_interpolation(obj)
        for child in visibility_targets.get(obj, []):
            if child.get(SNAPSHOT_OWNER_PROP) == scope:
                _configure_action_interpolation(child)

    # One independent static camera per named view, keeping the Rhino view name.
    cameras = []
    for index, view in enumerate(views):
        camera_object = _add_view_camera(
            context, toplayer, view, index, scale, delta, scope)
        cameras.append(camera_object)

    # One marker per snapshot, intentionally without a camera binding.
    manifest = _load_marker_manifest(scene)
    for index, snapshot in enumerate(snapshots):
        marker = scene.timeline_markers.new(snapshot["name"], frame=frames[index])
        marker.camera = None
        manifest.append({
            "scope": scope,
            "name": marker.name,
            "frame": marker.frame,
        })
    _store_marker_manifest(scene, manifest)

    if cameras:
        scene.camera = cameras[0]
    scene.frame_start = 1
    scene.frame_end = max(1, frames[-1])
    scene.frame_set(1)

    unmatched_metadata = sorted(set(object_meta) - set(mapped))
    return {
        "json_path": json_path,
        "snapshots": len(snapshots),
        "views": len(views),
        "cameras": len(cameras),
        "frames": frames,
        "animated_transform_objects": animated_transform_objects,
        "animated_visibility_objects": animated_visibility_objects,
        "mapped_objects": len(mapped_objects),
        "skipped_metadata_objects": unmatched_metadata,
        "missing_states": missing_entries,
    }
