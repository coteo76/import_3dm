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

import os
import os.path
import re
import sys
from pathlib import Path
from typing import Any, Dict, Set

import bpy
from mathutils import Matrix, Vector


def modules_path():
    # set up addons/modules under the user
    # script path. Here we'll install the
    # dependencies
    modulespath = os.path.normpath(
        os.path.join(
            bpy.utils.script_path_user(),
            "addons",
            "modules"
        )
    )
    if not os.path.exists(modulespath):
        os.makedirs(modulespath)

    # set user modules path at beginning of paths for earlier hit
    if sys.path[1] != modulespath:
        sys.path.insert(1, modulespath)

    return modulespath

modules_path()


import rhino3dm as r3d
from . import converters
from .converters import utils as conv_utils


def create_or_get_top_layer(context, filepath):
    top_collection_name = Path(filepath).stem
    if top_collection_name in context.blend_data.collections.keys():
        toplayer = context.blend_data.collections[top_collection_name]
    else:
        toplayer = context.blend_data.collections.new(name=top_collection_name)
    return toplayer


def _set_origin(context, root_objects, origin_mode):
    """Translate imported root objects to the origin and return the offset."""
    if origin_mode not in {"CENTER", "GROUND"} or not root_objects:
        return Vector((0.0, 0.0, 0.0))
    context.view_layer.update()
    offset = conv_utils.compute_origin_offset(context, root_objects, origin_mode)
    if offset.length == 0.0:
        return Vector((0.0, 0.0, 0.0))
    delta = Matrix.Translation(offset)
    for obj in root_objects:
        try:
            obj.matrix_world = delta @ obj.matrix_world
        except ReferenceError:
            pass
    context.view_layer.update()
    return offset.copy()


def read_3dm(
        context : bpy.types.Context,
        filepath : str,
        options : Dict[str, Any]
    )   -> Set[str]:

    converters.initialize(context)

    # Parse options
    import_views = options.get("import_views", False)
    import_annotations = options.get("import_annotations", False)
    import_curves = options.get("import_curves", False)
    import_pointset = options.get("import_pointset", False)
    import_meshes = options.get("import_meshes", False)
    import_subd = options.get("import_subd", False)
    import_extrusions = options.get("import_extrusions", False)
    import_brep = options.get("import_brep", False)
    import_named_views = options.get("import_named_views", False)
    import_hidden_objects = options.get("import_hidden_objects", False)
    import_hidden_layers = options.get("import_hidden_layers", False)
    import_layers_as_empties = options.get("import_layers_as_empties", False)
    import_groups = options.get("import_groups", False)
    import_nested_groups = options.get("import_nested_groups", False)
    import_instances = options.get("import_instances", False)
    import_instances_linked = options.get("import_instances_as_linked_duplicates", False)
    update_materials = options.get("update_materials", False)
    layer_filter_enabled = options.get("import_layers_filter", False)
    selected_layer_ids = None
    if layer_filter_enabled:
        # The interactive dialog passes explicit selected layer GUIDs; the
        # legacy text filter passes wildcard patterns instead.
        raw_ids = options.get("import_selected_layers", "") or ""
        if raw_ids.strip():
            selected_layer_ids = [part.strip() for part in re.split(r"[\r\n,;]+", raw_ids) if part.strip()]
    layer_filter = None
    if layer_filter_enabled and selected_layer_ids is None:
        layer_filter = options.get("import_layer_names", "")
    origin_mode = options.get("import_origin_mode", "KEEP")

    model = None

    try:
        model = r3d.File3dm.Read(filepath)
    except Exception as exc:
        print("Failed to import .3dm model: {} ({})".format(filepath, exc))
        return {'CANCELLED'}

    if model is None:
        print("Failed to import .3dm model: {}".format(filepath))
        return {'CANCELLED'}

    # place model in context so we can access it when we need to
    # find data from different tables, like for instance dimension
    # styles while working on annotation import.
    options["rh_model"] = model

    toplayer = create_or_get_top_layer(context, filepath)
    # Every tag created for this import is scoped to its top-level collection.
    # This keeps imports of different files (even with identical Rhino GUIDs)
    # separate, while re-importing the same file still updates its own data.
    scope = toplayer.name
    options["import_scope"] = scope

    # Get proper scale for conversion
    scale = conv_utils.unit_scale_to_meters(model.Settings.ModelUnitSystem) / context.scene.unit_settings.scale_length

    layerids = {}
    materials = {}

    # Import Views and NamedViews. When snapshot import is enabled with a valid
    # JSON, named views come from JSON "views" instead (one camera per view).
    snapshot_import = None
    snapshot_data = None
    snapshot_load_error = None
    if options.get("import_snapshots", False):
        from . import snapshots as snapshot_import
        try:
            snapshot_data, _ = snapshot_import.load_snapshot_data(filepath)
        except snapshot_import.SnapshotError as exc:
            snapshot_load_error = str(exc)

    if import_views:
        converters.handle_views(context, model, toplayer, model.Views, "Views", scale)
    if import_named_views and snapshot_data is None:
        converters.handle_views(context, model, toplayer, model.NamedViews, "NamedViews", scale)

    # Handle materials
    converters.handle_materials(context, model, materials, update_materials)

    # Handle layers; object_layer_ids is None when no layer filter is active.
    object_layer_ids = converters.handle_layers(
        context, model, toplayer, layerids, materials, update_materials,
        import_hidden_layers, import_layers_as_empties, layer_filter=layer_filter,
        selected_layer_ids=selected_layer_ids)
    materials[converters.DEFAULT_RHINO_MATERIAL] = None

    instances_linked = import_instances and import_instances_linked
    if instances_linked:
        # Replace linked copies from a previous import of this file before
        # templates are created, so object names stay clean.
        converters.remove_linked_copies(context, scope)

    # Build the skeletal hierarchy of instance definitions as collections
    # (will be populated by the object importer). Linked duplicates mode
    # expands references directly and does not need hidden definition collections.
    if import_instances and not instances_linked:
        converters.handle_instance_definitions(context, model, toplayer, "Instance Definitions")

    root_objects = []
    linked_instance_refs = []

    # Handle objects
    for ob in model.Objects:
        og : r3d.GeometryBase = ob.Geometry
        attr = ob.Attributes
        object_type = og.ObjectType
        is_idef_object = attr.IsInstanceDefinitionObject

        # Skip unsupported object types early. Instance references are only
        # useful when block import is enabled.
        if object_type == r3d.ObjectType.InstanceReference:
            if not import_instances:
                continue
        elif object_type not in converters.RHINO_TYPE_TO_IMPORT:
            print("Unsupported object type: {}".format(object_type))
            continue

        if not import_curves and object_type == r3d.ObjectType.Curve:
            continue
        if not import_annotations and object_type == r3d.ObjectType.Annotation:
            continue
        if not import_pointset and object_type == r3d.ObjectType.PointSet:
            continue
        if not import_brep and object_type == r3d.ObjectType.Brep:
            continue
        if not import_extrusions and object_type == r3d.ObjectType.Extrusion:
            continue
        if not import_subd and object_type == r3d.ObjectType.SubD:
            continue
        if not import_meshes and object_type == r3d.ObjectType.Mesh:
            continue

        # Check object and layer visibility.
        if not attr.Visible and not import_hidden_objects:
            continue
        rhinolayer = model.Layers.FindIndex(attr.LayerIndex)
        if rhinolayer is not None and not conv_utils.layer_is_visible(rhinolayer) and not import_hidden_layers:
            continue

        layer = None
        if is_idef_object:
            # Nested block links inside instance definitions are expanded from
            # the raw definition data in linked-duplicate mode.
            if object_type == r3d.ObjectType.InstanceReference and instances_linked:
                continue
        else:
            if rhinolayer is None:
                continue
            layer_id = str(rhinolayer.Id)
            if object_layer_ids is not None and layer_id not in object_layer_ids:
                continue
            if layer_id not in layerids:
                # Hidden or otherwise excluded layer.
                continue
            layer = layerids[layer_id][1]

        attr_id = conv_utils.attribute_id(attr)

        if not is_idef_object and object_type == r3d.ObjectType.InstanceReference and instances_linked:
            linked_instance_refs.append((ob,layer))
            continue

        # Create object name if none exists or it is an empty string.
        # Otherwise use the name from the 3dm file.
        if attr.Name == "" or attr.Name is None:
            object_name = str(object_type).split(".")[1] + " " + str(attr_id)
        else:
            object_name = attr.Name

        # Get render material, either from object or, if MaterialSource
        # is set to MaterialFromLayer, from the layer.
        mat_index = attr.MaterialIndex
        if attr.MaterialSource == r3d.ObjectMaterialSource.MaterialFromLayer:
            mat_index = rhinolayer.RenderMaterialIndex if rhinolayer is not None else -1
        rhino_material = model.Materials.FindIndex(mat_index) if mat_index >= 0 else None

        # Get material name. In case of the Rhino default material use
        # DEFAULT_RHINO_MATERIAL, otherwise compute a name from the material
        # so that it is fit for Blender usage.
        if mat_index == -1 or rhino_material is None or rhino_material.Name == "":
            matname = converters.material.DEFAULT_RHINO_MATERIAL
        else:
            matname = converters.material_name(rhino_material)

        # Handle object view color
        if attr.ColorSource == r3d.ObjectColorSource.ColorFromLayer and rhinolayer is not None:
            view_color = rhinolayer.Color
        else:
            view_color = attr.ObjectColor

        # Get the corresponding Blender material based on the material name
        # from the material dictionary
        if matname not in materials.keys():
            matname = converters.material.DEFAULT_RHINO_MATERIAL
        blender_material = materials[matname]
        if object_type == r3d.ObjectType.Annotation:
            blender_material = materials[converters.material.DEFAULT_TEXT_MATERIAL]

        if object_type == r3d.ObjectType.InstanceReference and import_instances:
            idef = model.InstanceDefinitions.FindId(og.ParentIdefId)
            if idef is not None:
                object_name = idef.Name

        # Convert object
        converted = converters.convert_object(
            context, ob, object_name, layer, blender_material, view_color, scale, options)
        if not is_idef_object and converted is not None:
            if isinstance(converted, (list, tuple)):
                root_objects.extend(obj for obj in converted if obj is not None)
            else:
                root_objects.append(converted)

        if import_groups and not is_idef_object:
            converters.handle_groups(context, attr, toplayer, import_nested_groups)

    if import_instances:
        if instances_linked:
            copies = converters.import_instance_references_linked(
                context, model, linked_instance_refs, options, scale)
            root_objects.extend(copies)
        else:
            converters.populate_instance_definitions(
                context, model, toplayer, "Instance Definitions", options, scale)

    # finally link in the container collection (top layer) into the main
    # scene collection.
    if toplayer.name not in context.scene.collection.children:
        context.scene.collection.children.link(toplayer)

    # Optionally move the imported geometry to the world origin.
    origin_delta = _set_origin(context, root_objects, origin_mode)

    if len(toplayer.all_objects) > 0:
        if bpy.app.version[0] < 4:
            bpy.ops.object.shade_smooth({'selected_editable_objects': toplayer.all_objects})
        else:
            # set the active object on the viewlayer to none as that is checked by shade smooth
            active_object = bpy.context.view_layer.objects.active
            bpy.context.view_layer.objects.active = None
            with context.temp_override(selected_editable_objects=toplayer.all_objects):
                bpy.ops.object.shade_smooth()
            bpy.context.view_layer.objects.active = active_object

    if options.get("import_snapshots", False):
        if snapshot_load_error is not None:
            options["snapshot_error"] = snapshot_load_error
            print("Snapshots were not imported: {}".format(snapshot_load_error))
        else:
            try:
                report = snapshot_import.apply_snapshots(
                    context,
                    filepath=filepath,
                    toplayer=toplayer,
                    scale=scale,
                    origin_delta=origin_delta,
                    frame_step=options.get("snapshot_frame_step", 10),
                    scope=scope,
                    data=snapshot_data,
                )
                options["snapshot_report"] = report
            except snapshot_import.SnapshotError as exc:
                options["snapshot_error"] = str(exc)
                print("Snapshots were not imported: {}".format(exc))

    converters.cleanup()

    return {'FINISHED'}
