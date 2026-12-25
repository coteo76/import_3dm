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

import uuid
from math import sqrt

import bpy
import rhino3dm as r3d
from mathutils import Matrix, Vector

from . import utils


#TODO
#test w/ more complex blocks and empty blocks


def _instance_matrix(xform, scale):
    """Convert a Rhino instance transform to Blender units."""
    m = utils.matrix_from_xform(xform)
    m[0][3] *= scale
    m[1][3] *= scale
    m[2][3] *= scale
    return m


def _idef_tags(idef, options):
    scope = options.get("import_scope", None)
    key = f"idef:{scope}:{idef.Id}" if scope is not None else None
    return utils.create_tag_dict(idef.Id, idef.Name, None, None, True, key=key)


def _find_or_create_definition_collection(context, toplayer, layername):
    for child in toplayer.children:
        if child.name == layername:
            return child
    instance_col = context.blend_data.collections.new(name=layername)
    instance_col.hide_render = True
    instance_col.hide_viewport = True
    toplayer.children.link(instance_col)
    return instance_col


def handle_instance_definitions(context, model, toplayer, layername):
    """
    Import instance definitions from rhino model as empty collections. These
    will later be populated to contain actual geometry.
    """
    instance_col = _find_or_create_definition_collection(context, toplayer, layername)

    for idef in model.InstanceDefinitions:
        key = f"idef:{toplayer.name}:{idef.Id}"
        tags = utils.create_tag_dict(idef.Id, idef.Name, None, None, True, key=key)
        idef_col = utils.get_or_create_iddata(context.blend_data.collections, tags, None)

        try:
            instance_col.children.link(idef_col)
        except Exception:
            pass


def _duplicate_collection(context : bpy.context, collection : bpy.types.Collection, newname : str):
    new_collection = bpy.context.blend_data.collections.new(name=newname)
    def _recurse_duplicate_collection(collection : bpy.types.Collection):
        for obj in collection.children:
            if type(obj.type) == bpy.types.Collection:
                pass
            else:
                new_obj = context.blend_data.objects.new(name=obj.name, object_data=obj.data)
                new_collection.objects.link(new_obj)
        for child in collection.children:
            new_child = bpy.context.blend_data.collections.new(name=child.name)
            new_collection.children.link(new_child)
            _recurse_duplicate_collection(child,new_child)


def import_instance_reference(context : bpy.context, ob : r3d.File3dmObject, iref : bpy.types.Object, name : str, scale : float, options):
    # To be able to support ByParent material we need to add actual objects
    # instead of collection instances. That will allow us to add material slots
    # to instances and set them to 'OBJECT', which allows us to essentially
    # 'override' the material for the original mesh data
    idef = options["rh_model"].InstanceDefinitions.FindId(ob.Geometry.ParentIdefId)
    if idef is None:
        print("Instance definition not found for", name)
        return
    iref.instance_type = 'COLLECTION'
    iref.instance_collection = utils.get_or_create_iddata(
        context.blend_data.collections, _idef_tags(idef, options), None)
    iref.matrix_world = _instance_matrix(ob.Geometry.Xform, scale)


def populate_instance_definitions(context, model, toplayer, layername, options, scale):
    import_as_grid = options.get("import_instances_grid_layout", False)

    if import_as_grid:
        count = 0
        columns = int(sqrt(len(model.InstanceDefinitions)))
        grid = options.get("import_instances_grid", False) * scale

    # for every instance definition fish out the instance definition objects
    # and link them to their parent
    for idef in model.InstanceDefinitions:
        parent = utils.get_or_create_iddata(
            context.blend_data.collections, _idef_tags(idef, options), None)
        objectids = idef.GetObjectIds()

        if import_as_grid:
            # calculate position offset to lay out block definitions in xy plane
            offset = Vector((count % columns * grid, (count - count % columns) / columns * grid, 0))
            parent.instance_offset = offset  # this sets the offset for the collection instances (read: resets the origin)
            count += 1

        for ob in context.blend_data.objects:
            for guid in objectids:
                if ob.get('rhid', None) == str(guid):
                    try:
                        parent.objects.link(ob)
                        if import_as_grid:
                            ob.location += offset  # apply the previously calculated offset to all instance definition objects
                    except Exception:
                        pass


# ---------------------------------------------------------------------------
# Linked duplicates mode
# ---------------------------------------------------------------------------

_MAX_BLOCK_DEPTH = 32


def _remove_unused_data(data):
    try:
        if data.users > 0:
            return
    except ReferenceError:
        return
    try:
        if isinstance(data, bpy.types.Mesh):
            bpy.data.meshes.remove(data)
        elif isinstance(data, bpy.types.Curve):
            bpy.data.curves.remove(data)
        elif isinstance(data, bpy.types.Camera):
            bpy.data.cameras.remove(data)
        elif isinstance(data, bpy.types.Light):
            bpy.data.lights.remove(data)
        elif hasattr(bpy.types, 'PointCloud') and isinstance(data, bpy.types.PointCloud):
            bpy.data.pointclouds.remove(data)
    except ReferenceError:
        pass


def _link_duplicate(obj, target_layer, layers_as_empties):
    if target_layer is None:
        return
    try:
        if layers_as_empties:
            obj.parent = target_layer
            for col in target_layer.users_collection:
                col.objects.link(obj)
        else:
            target_layer.objects.link(obj)
    except RuntimeError:
        # Already linked to this collection.
        pass


def _copy_linked_template(context, template, matrix, target_layer, layers_as_empties,
                          inst_id, path, source_guid, scope=None):
    """Create one linked duplicate (and copies of its Blender children)."""
    duplicate = template.copy()
    # Linked data is intentional: all copies share meshes/curves with each other.
    duplicate.parent = None
    duplicate.matrix_parent_inverse = Matrix.Identity(4)

    token = f"import_3dm:object:{inst_id}:{path}:{source_guid}"
    new_id = str(uuid.uuid5(uuid.NAMESPACE_URL, token))
    duplicate['rhid'] = new_id
    duplicate['rhkey'] = new_id
    duplicate['rhsource_rhid'] = str(source_guid)
    duplicate['rhinstance_rhid'] = str(inst_id)
    duplicate['rh_linked_copy'] = True
    duplicate['rhscope'] = str(scope) if scope is not None else ""

    # Annotation imports attach an extra text object as child of the main
    # object. Copy those children too so they follow the block instance.
    child_copies = []
    for child_index, child in enumerate(template.children):
        child_copy = child.copy()
        child_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{token}:child:{child_index}"))
        child_copy['rhid'] = child_id
        child_copy['rhkey'] = child_id
        child_copy['rh_linked_copy'] = True
        child_copy['rhscope'] = str(scope) if scope is not None else ""
        child_copies.append(child_copy)

    _link_duplicate(duplicate, target_layer, layers_as_empties)
    duplicate.matrix_world = matrix.copy()

    for child_copy in child_copies:
        child_copy.parent = duplicate
        if target_layer is not None:
            try:
                if layers_as_empties:
                    cols = list(target_layer.users_collection)
                else:
                    cols = [target_layer]
                for col in cols:
                    col.objects.link(child_copy)
            except RuntimeError:
                pass

    return duplicate


def remove_linked_copies(context, scope):
    """Remove linked copies generated by a previous import of the same file.

    Called early by read_3dm (before definition templates are created) so
    re-importing replaces the copies without leaving *.001 name suffixes.
    """
    old_data = {}
    old_actions = []
    for existing in list(bpy.data.objects):
        if existing.get('rh_linked_copy') and str(existing.get('rhscope') or '') == str(scope):
            try:
                data = existing.data
                if data is not None:
                    old_data[data.as_pointer()] = data
            except ReferenceError:
                pass
            animation_data = getattr(existing, "animation_data", None)
            action = animation_data.action if animation_data is not None else None
            stored_action = existing.get('rh_snapshot_action')
            bpy.data.objects.remove(existing, do_unlink=True)
            if action is not None and (not stored_action or stored_action == action.name):
                old_actions.append(action)
    for action in old_actions:
        if action.users == 0:
            try:
                bpy.data.actions.remove(action)
            except Exception:
                pass
    for data in old_data.values():
        _remove_unused_data(data)
    # Drop lookup entries that pointed at the removed objects/data.
    utils.reset_all_dict(context)


def import_instance_references_linked(context, model, instance_refs, options, scale):
    """Expand block references into linked duplicate objects.

    ``instance_refs`` is a list of ``(rhino_object, target_layer)`` tuples
    for the top-level instance references selected during import. Nested
    blocks are expanded recursively and keep sharing object data.

    Returns the list of created top-level objects.
    """
    scope = options.get("import_scope", None)
    layers_as_empties = options.get("import_layers_as_empties", False)

    # Normally already done by read_3dm before templates were created.
    remove_linked_copies(context, scope)

    objects_by_id = {
        str(utils.attribute_id(ob.Attributes)): ob for ob in model.Objects
    }
    idefs_by_id = {str(idef.Id): idef for idef in model.InstanceDefinitions}
    object_dict = utils.get_dict_for_base(context.blend_data.objects)

    created = []  # (object, desired base name)

    def expand_definition(idef_id, parent_matrix, active_stack, target_layer, inst_id, path):
        idef_key = str(idef_id)
        if idef_key in active_stack:
            print(f"Skipping cyclic block definition reference: {idef_key}")
            return
        if len(active_stack) >= _MAX_BLOCK_DEPTH:
            print(f"Skipping deeply nested block definition: {idef_key}")
            return
        idef = idefs_by_id.get(idef_key)
        if idef is None:
            return

        next_stack = active_stack + (idef_key,)
        for idx, guid in enumerate(idef.GetObjectIds()):
            guid = str(guid)
            gob = objects_by_id.get(guid)
            if gob is None:
                continue
            child_path = f"{path}.{idx}"
            if gob.Geometry.ObjectType == r3d.ObjectType.InstanceReference:
                nested = gob.Geometry
                nested_matrix = parent_matrix @ _instance_matrix(nested.Xform, scale)
                expand_definition(nested.ParentIdefId, nested_matrix, next_stack,
                                  target_layer, inst_id, child_path)
                continue

            template = object_dict.get(utils.scoped_key(scope, guid))
            if template is None:
                continue
            base_name = template.name
            duplicate = _copy_linked_template(
                context, template, parent_matrix, target_layer, layers_as_empties,
                inst_id, child_path, guid, scope=scope)
            created.append((duplicate, base_name))

    for robj, target_layer in instance_refs:
        idef_id = robj.Geometry.ParentIdefId
        inst_id = utils.attribute_id(robj.Attributes) or uuid.uuid4()
        base_matrix = _instance_matrix(robj.Geometry.Xform, scale)
        expand_definition(idef_id, base_matrix, (), target_layer, inst_id, "0")

    # Collect every template object created for instance definitions during
    # this import, including those of unused definitions.
    template_objects = set()
    for idef in model.InstanceDefinitions:
        for guid in idef.GetObjectIds():
            guid = str(guid)
            gob = objects_by_id.get(guid)
            if gob is None or gob.Geometry.ObjectType == r3d.ObjectType.InstanceReference:
                continue
            template = object_dict.get(utils.scoped_key(scope, guid))
            if template is not None:
                template_objects.add(template)

    all_templates = set(template_objects)
    for template in list(template_objects):
        try:
            for child in template.children:
                all_templates.add(child)
        except ReferenceError:
            pass

    data_blocks = {}
    for template in all_templates:
        try:
            data = template.data
        except ReferenceError:
            continue
        if data is not None:
            data_blocks[data.as_pointer()] = data

    for template in list(all_templates):
        try:
            bpy.data.objects.remove(template, do_unlink=True)
        except ReferenceError:
            pass

    for data in data_blocks.values():
        _remove_unused_data(data)

    # Reassign clean names now that the templates no longer occupy them.
    for duplicate, base_name in created:
        try:
            duplicate.name = base_name
        except ReferenceError:
            pass

    return [duplicate for duplicate, _ in created]
