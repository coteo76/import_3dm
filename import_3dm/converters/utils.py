# MIT License

# Copyright (c) 2018-2024 Nathan Letwory, Joel Putnam, Tom Svilans, Lukas Fertig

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

# *** data tagging

import bpy
import uuid
import rhino3dm as r3d
from mathutils import Matrix, Vector

from typing import Any, Dict


# ---------------------------------------------------------------------------
# rhino3dm API compatibility helpers
# ---------------------------------------------------------------------------

def attribute_id(attributes):
    """Return the object GUID for rhino3dm 8.x and 9.x.

    rhino3dm 9 renamed ObjectAttributes.Id to ObjectAttributes.ObjectId.
    """
    oid = getattr(attributes, 'ObjectId', None)
    if oid is None:
        oid = getattr(attributes, 'Id', None)
    return oid


def layer_is_visible(layer) -> bool:
    """Return layer visibility for rhino3dm 8.x and 9.x.

    rhino3dm 9 renamed Layer.Visible to Layer.IsVisible.
    """
    visible = getattr(layer, 'IsVisible', None)
    if visible is None:
        visible = getattr(layer, 'Visible', True)
    return bool(visible)


def scoped_key(scope, guid):
    """Build the lookup key used to keep imports of different files apart."""
    if scope is None or guid is None:
        return None
    return f"{scope}:{guid}"


# Factor to convert one Rhino unit into meters. rhino3dm 9 removed
# UnitSystem.UnitScale, so keep the conversion table here.
_UNIT_TO_METERS = {
    "Angstroms": 1e-10,
    "Nanometers": 1e-9,
    "Microns": 1e-6,
    "Millimeters": 1e-3,
    "Centimeters": 1e-2,
    "Decimeters": 1e-1,
    "Meters": 1.0,
    "Dekameters": 1e1,
    "Hectometers": 1e2,
    "Kilometers": 1e3,
    "Megameters": 1e6,
    "Gigameters": 1e9,
    "Inches": 0.0254,
    "Feet": 0.3048,
    "Yards": 0.9144,
    "Miles": 1609.344,
    "NauticalMiles": 1852.0,
    "Mils": 0.0000254,
    "Microinches": 2.54e-8,
    "AstronomicalUnits": 149597870700.0,
    "LightYears": 9460730472580800.0,
    "Parsecs": 3.085677581491367e16,
    "PrinterPoints": 0.0254 / 72.0,
    "PrinterPicas": 0.0254 / 6.0,
    "CustomUnits": 1.0,
    "Unset": 1.0,
    "None": 1.0,
}


def unit_scale_to_meters(unit_system) -> float:
    """Convert a Rhino UnitSystem to meters for rhino3dm 8.x and 9.x."""
    unit_scale = getattr(r3d.UnitSystem, "UnitScale", None)
    if unit_scale is not None:
        try:
            return unit_scale(unit_system, r3d.UnitSystem.Meters)
        except Exception:
            pass
    name = str(unit_system).split(".")[-1]
    return _UNIT_TO_METERS.get(name, 1.0)


def _tag_key(tag_dict: Dict[str, Any]):
    key = tag_dict.get('rhkey', None)
    if key is None:
        key = tag_dict.get('rhid', None)
    if key is None or str(key) == 'None':
        return None
    return str(key)


def tag_data(
        idblock : bpy.types.ID,
        tag_dict: Dict[str, Any]
    )   -> None:
    """
    Given a Blender data idblock tag it with the id an name
    given using custom properties. These are used to track
    the relationship with original Rhino data.
    """
    guid = tag_dict.get('rhid', None)
    name = tag_dict.get('rhname', None)
    matid = tag_dict.get('rhmatid', None)
    parentid = tag_dict.get('rhparentid', None)
    is_idef = tag_dict.get('rhidef', False)
    key = _tag_key(tag_dict)
    idblock['rhid'] = str(guid)
    idblock['rhkey'] = key if key is not None else str(guid)
    idblock['rhname'] = name
    idblock['rhmatid'] = str(matid)
    idblock['rhparentid'] = str(parentid)
    idblock['rhidef'] = is_idef
    idblock['rhmat_from_object'] = tag_dict.get('rhmat_from_object', True)


def create_tag_dict(
        guid            : uuid.UUID,
        name            : str,
        matid           : uuid.UUID = None,
        parentid        : uuid.UUID = None,
        is_idef         : bool = False,
        mat_from_object : bool = True,
        key             : str = None,
    ) -> Dict[str, Any]:
    """
    Create a dictionary with the tag data. This can be used
    to pass to the tag_dict and get_or_create_iddata functions.

    guid and name are mandatory. ``key`` is an optional lookup key
    that lets different files reuse the same Rhino GUIDs without
    merging their Blender data. ``rhid`` always remains the real
    Rhino identifier.
    """
    return {
        'rhid': guid,
        'rhkey': str(key) if key is not None else (str(guid) if guid is not None else None),
        'rhname': name,
        'rhmatid': matid,
        'rhparentid': parentid,
        'rhidef': is_idef,
        'rhmat_from_object': mat_from_object
    }


def create_scoped_tag_dict(
        scope           : str,
        guid            : uuid.UUID,
        name            : str,
        matid           : uuid.UUID = None,
        parentid        : uuid.UUID = None,
        is_idef         : bool = False,
        mat_from_object : bool = True,
    ) -> Dict[str, Any]:
    """Create a tag dictionary whose lookup key is scoped to one import."""
    return create_tag_dict(
        guid, name, matid, parentid, is_idef, mat_from_object,
        key=scoped_key(scope, guid),
    )


all_dict = dict()


def clear_all_dict() -> None:
    global all_dict
    all_dict = dict()


def reset_all_dict(context : bpy.types.Context) -> None:
    global all_dict
    all_dict = dict()
    bases = [
        context.blend_data.objects,
        context.blend_data.cameras,
        context.blend_data.lights,
        context.blend_data.meshes,
        context.blend_data.materials,
        context.blend_data.collections,
        context.blend_data.curves
    ]
    for base in bases:
        t = repr(base).split(',')[1]
        if t in all_dict:
            dct = all_dict[t]
        else:
            dct = dict()
            all_dict[t] = dct
        for item in base:
            key = item.get('rhkey', None) or item.get('rhid', None)
            if key and str(key) != 'None':
                dct[str(key)] = item


def get_dict_for_base(base : bpy.types.bpy_prop_collection) -> Dict[str, bpy.types.ID]:
    global all_dict
    t = repr(base).split(',')[1]
    if t not in all_dict:
        all_dict[t] = dict()
    return all_dict[t]


def get_or_create_iddata(
        base    : bpy.types.bpy_prop_collection,
        tag_dict: Dict[str, Any],
        obdata : bpy.types.ID,
        use_none : bool = False
    )   -> bpy.types.ID:
    """
    Get an iddata.
    The tag_dict collection should contain a guid if the goal
    is to find an existing item. If an object with given guid is found in
    this .blend use that. Otherwise new up one with base.new,
    potentially with obdata if that is set

    If obdata is given then the found object data will be set
    to that.
    """
    founditem : bpy.types.ID = None
    name = tag_dict.get('rhname', None)
    strguid = _tag_key(tag_dict)
    dct = get_dict_for_base(base)
    if strguid is not None and strguid in dct:
        founditem = dct[strguid]
    if founditem:
        theitem = founditem
        theitem['rhname'] = name
        if obdata and type(theitem) != type(obdata):
            theitem.data = obdata
    else:
        if obdata or use_none:
            theitem = base.new(name=name, object_data=obdata)
        else:
            theitem = base.new(name=name)
        if strguid is not None:
            dct[strguid] = theitem
        tag_data(theitem, tag_dict)
    return theitem


def matrix_from_xform(xform : r3d.Transform):
    m = Matrix(
        ((xform.M00, xform.M01, xform.M02, xform.M03),
         (xform.M10, xform.M11, xform.M12, xform.M13),
         (xform.M20, xform.M21, xform.M22, xform.M23),
         (xform.M30, xform.M31, xform.M32, xform.M33))
    )
    return m


_GEOMETRY_OBJECT_TYPES = {
    'MESH', 'CURVE', 'SURFACE', 'FONT', 'CURVES', 'POINTCLOUD', 'META',
}


def compute_origin_offset(context, root_objects, origin_mode):
    """Return the translation needed to move imported geometry to the origin.

    Bounds are evaluated from the dependency graph so that collection
    instances and modifiers contribute their real world-space extents.
    ``CENTER`` moves the bounding-box center to (0, 0, 0); ``GROUND`` centers
    X/Y on the origin and puts the lowest point on Z=0.
    """
    if origin_mode not in {"CENTER", "GROUND"}:
        return Vector((0.0, 0.0, 0.0))
    root_objects = [obj for obj in root_objects if obj is not None]
    if not root_objects:
        return Vector((0.0, 0.0, 0.0))

    root_set = set(root_objects)
    included = set(root_objects)
    for obj in root_objects:
        try:
            included.update(obj.children_recursive)
        except ReferenceError:
            pass

    # Objects that may act as the depsgraph "parent" of an instanced geometry
    # entry: top-level collection instance empties plus all objects inside
    # their collections (for nested collection instances). Built from Blender
    # data, not from depsgraph entries, whose RNA references are short-lived.
    instance_parents = set()
    for obj in root_objects:
        try:
            if obj.type == 'EMPTY' and obj.instance_collection is not None:
                instance_parents.add(obj)
                instance_parents.update(obj.instance_collection.all_objects)
        except (AttributeError, ReferenceError):
            pass

    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()

    mn = [float('inf')] * 3
    mx = [float('-inf')] * 3
    found = False

    def extend(obj, matrix):
        nonlocal found
        if obj is None or obj.type not in _GEOMETRY_OBJECT_TYPES:
            return
        try:
            bbox = obj.bound_box
        except (AttributeError, ReferenceError):
            return
        if not bbox:
            return
        for corner in bbox:
            p = matrix @ Vector(corner)
            for axis in range(3):
                if p[axis] < mn[axis]:
                    mn[axis] = p[axis]
                if p[axis] > mx[axis]:
                    mx[axis] = p[axis]
            found = True

    # Iterate directly: storing DepsgraphObjectInstance references across
    # iterations raises ReferenceError in Blender 5.2.
    for inst in depsgraph.object_instances:
        if inst.is_instance:
            parent = inst.parent
            if parent is not None and parent.original in instance_parents:
                extend(inst.object, inst.matrix_world)
        else:
            if inst.object.original in included:
                extend(inst.object, inst.matrix_world)

    if not found:
        return Vector((0.0, 0.0, 0.0))

    offset = Vector((
        -(mn[0] + mx[0]) / 2.0,
        -(mn[1] + mx[1]) / 2.0,
        -(mn[2] + mx[2]) / 2.0 if origin_mode == "CENTER" else -mn[2],
    ))
    return offset
