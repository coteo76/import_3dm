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


bl_info = {
    "name": "Import Rhinoceros 3D",
    "author": "Nathan 'jesterKing' Letwory, Joel Putnam, Tom Svilans, Lukas Fertig, Bernd Moeller, coteo76 (fork)",
    "version": (0, 2, 1),
    "blender": (4, 2, 0),
    "location": "File > Import > Rhinoceros 3D (.3dm)",
    "description": "Import Rhino 8/9 .3dm files in Blender 4.2 and later, including Blender 5.x",
    "warning": "The importer doesn't handle all data in 3dm files yet",
    "wiki_url": "https://github.com/coteo76/import_3dm",
    "category": "Import-Export",
}

# with extentions bl_info is deleted, we keep a copy of the version
bl_info_version = bl_info["version"][:]

import os

import bpy
# ImportHelper is a helper class, defines filename and
# invoke() function which calls the file selector.
from bpy_extras.io_utils import ImportHelper, poll_file_object_drop
from bpy.props import (
    FloatProperty, StringProperty, BoolProperty, EnumProperty, IntProperty,
    CollectionProperty,
)
from bpy.types import Operator, PropertyGroup, UIList

from typing import Any, Dict

from .read3dm import read_3dm
from . import snapshots as snapshot_import


# Shared option names used when the dialog operator forwards settings to read_3dm.
COMMON_OPTION_NAMES = (
    "import_hidden_objects",
    "import_hidden_layers",
    "import_layers_as_empties",
    "import_annotations",
    "import_curves",
    "import_meshes",
    "import_subd",
    "import_extrusions",
    "import_brep",
    "import_pointset",
    "import_views",
    "import_named_views",
    "import_groups",
    "import_nested_groups",
    "import_instances",
    "import_instances_as_linked_duplicates",
    "import_instances_grid_layout",
    "import_instances_grid",
    "link_materials_to",
    "update_materials",
    "merge_by_distance",
    "merge_distance",
    "merge_coplanar_faces",
    "merge_coplanar_angle",
    "import_origin_mode",
    "subD_level_viewport",
    "subD_level_render",
    "subD_boundary_smooth",
)


class IMPORT3DM_PG_layer_item(PropertyGroup):
    layer_id: StringProperty(default="") # type: ignore
    label: StringProperty(default="") # type: ignore
    object_count: IntProperty(default=0) # type: ignore
    selected: BoolProperty(name="Import", default=True) # type: ignore


class IMPORT3DM_UL_layers(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item, "selected", text="")
        row.label(text=item.label)
        row.label(text=str(item.object_count))


def _layers_select_all_update(self, context):
    for item in self.layer_items:
        item.selected = True


def _layers_select_none_update(self, context):
    for item in self.layer_items:
        item.selected = False


class Import3dm(Operator, ImportHelper):
    """Import Rhinoceros 3D files (.3dm). Currently does render meshes only, more geometry and data to follow soon."""
    bl_idname = "import_3dm.some_data"  # important since its how bpy.ops.import_3dm.some_data is constructed
    bl_label = "Import Rhinoceros 3D file"
    bl_options = {"REGISTER", "UNDO"}

    # ImportHelper mixin class uses this
    filename_ext = ".3dm"

    filter_glob: StringProperty(
        default="*.3dm",
        options={'HIDDEN'},
        maxlen=1024,  # Max internal buffer length, longer would be clamped.
    ) # type: ignore

    # List of operator properties, the attributes will be assigned
    # to the class instance from the operator settings before calling.
    import_hidden_objects: BoolProperty(
        name="Hidden Geometry",
        description="Import hidden geometry.",
        default=True,
    ) # type: ignore

    import_hidden_layers: BoolProperty(
        name="Hidden Layers",
        description="Import hidden layers.",
        default=True,
    ) # type: ignore

    import_layers_as_empties: BoolProperty(
        name="Layers as Empties",
        description="Import layers as empties instead of collections.",
        default=True,
    ) # type: ignore

    import_layers_filter: BoolProperty(
        name="Filter Layers",
        description="Import only the layers matching the list below. Leave the list empty to import all layers.",
        default=False,
    ) # type: ignore

    import_layer_names: StringProperty(
        name="Layers",
        description="Comma-separated layer names, full paths or wildcards, for example: Walls, Floors, Building/*, *Glass. Selecting a layer also imports its sublayers",
        default="",
        maxlen=4096,
    ) # type: ignore

    import_selected_layers: StringProperty(
        name="Selected Layers",
        description="Internal: newline-separated layer GUIDs chosen in the import dialog",
        default="",
        options={'HIDDEN'},
        maxlen=65536,
    ) # type: ignore

    import_annotations: BoolProperty(
        name="Annotations",
        description="Import annotations.",
        default=True,
    ) # type: ignore

    import_curves: BoolProperty(
        name="Curves",
        description="Import curves.",
        default=True,
    ) # type: ignore

    import_meshes: BoolProperty(
        name="Meshes",
        description="Import meshes.",
        default=True,
    ) # type: ignore

    import_subd: BoolProperty(
        name="SubD",
        description="Import SubDs.",
        default=True,
    ) # type: ignore

    import_extrusions: BoolProperty(
        name="Extrusions",
        description="Import extrusions.",
        default=True,
    ) # type: ignore

    import_brep: BoolProperty(
        name="BRep",
        description="Import B-Reps.",
        default=True,
    ) # type: ignore

    import_pointset: BoolProperty(
        name="PointSet",
        description="Import PointSets.",
        default=True,
    ) # type: ignore

    import_views: BoolProperty(
        name="Standard",
        description="Import standard views (Top, Front, Right, Perspective) as cameras.",
        default=False,
    ) # type: ignore

    import_named_views: BoolProperty(
        name="Named",
        description="Import named views as cameras.",
        default=True,
    ) # type: ignore

    import_groups: BoolProperty(
        name="Groups",
        description="Import groups as collections.",
        default=False,
    ) # type: ignore

    import_nested_groups: BoolProperty(
        name="Nested Groups",
        description="Recreate nested group hierarchy as collections.",
        default=False,
    ) # type: ignore

    import_instances: BoolProperty(
        name="Blocks",
        description="Import blocks as collection instances.",
        default=True,
    ) # type: ignore

    import_instances_as_linked_duplicates: BoolProperty(
        name="Linked Duplicates",
        description="Import block references as linked duplicate objects sharing mesh data, easier to edit than collection instances. Nested blocks are expanded and the grid layout is not used",
        default=False,
    ) # type: ignore

    import_instances_grid_layout: BoolProperty(
        name="Grid Layout",
        description="Lay out block definitions in a grid (collection instances mode only)",
        default=False,
    ) # type: ignore

    import_instances_grid: IntProperty(
        name="Grid",
        description="Block layout grid size (in import units)",
        default=10,
        min=1,
    ) # type: ignore

    link_materials_to : EnumProperty(
        items=(("PREFERENCES", "Use Preferences", "Use the option defined in preferences."),
               ("OBJECT", "Object", "Link material to object."),
               ("DATA", "Object Data", "Link material to object data.")),
        name="Link To",
        description="Set how materials should be linked",
        default="PREFERENCES",
    )  # type: ignore

    update_materials: BoolProperty(
        name="Update Materials",
        description="Update existing materials. When unchecked create new materials if existing ones are found.",
        default=True,
    ) # type: ignore

    merge_by_distance: BoolProperty(
        name="Merge Vertices By Distance",
        description="Merge vertices based on their proximity.",
        default=False,
    ) # type: ignore

    merge_distance: FloatProperty(
        name="Merge Distance",
        description="Maximinum distance between elements to merge.",
        default=0.0001,
        min=0.0,
        subtype="DISTANCE"
    ) # type: ignore

    merge_coplanar_faces: BoolProperty(
        name="Merge Coplanar Faces (N-Gons)",
        description="Merge adjacent coplanar triangles and quads into n-gons. UV island boundaries are kept",
        default=False,
    ) # type: ignore

    merge_coplanar_angle: FloatProperty(
        name="Angle Limit",
        description="Maximum angle between adjacent faces for them to be merged into an n-gon",
        default=0.017453292519943295,  # 1 degree
        min=0.0,
        max=3.141592653589793,  # 180 degrees
        subtype="ANGLE",
    ) # type: ignore

    import_origin_mode: EnumProperty(
        items=(
            ("KEEP", "Keep Rhino Coordinates", "Keep the coordinates from the .3dm file"),
            ("CENTER", "Center Bounding Box", "Move the imported geometry so the center of its bounding box is at the world origin"),
            ("GROUND", "Center XY, Ground Z", "Center the bounding box on X/Y and place its lowest point on Z=0"),
        ),
        name="Origin",
        description="Where to place the imported geometry relative to the world origin",
        default="KEEP",
    ) # type: ignore

    subD_level_viewport: IntProperty(
        name="SubD Levels Viewport",
        description="Number of subdivisions to perform in the 3D viewport.",
        default=2,
        min=0,
        max=6,
    ) # type: ignore

    subD_level_render: IntProperty(
        name="SubD Levels Render",
        description="Number of subdivisions to perform when rendering.",
        default=2,
        min=0,
        max=6,
    ) # type: ignore

    subD_boundary_smooth: EnumProperty(
        items=(("ALL", "All", "Smooth boundaries, including corners"),
               ("PRESERVE_CORNERS", "Keep Corners", "Smooth boundaries, but corners are kept sharp"),),
        name="SubD Boundary Smooth",
        description="Controls how open boundaries are smoothed",
        default="ALL",
    ) # type: ignore

    import_snapshots: BoolProperty(
        name="Import Snapshots",
        description="Import snapshot animation steps and named-view cameras from the JSON file next to the .3dm",
        default=False,
    ) # type: ignore

    snapshot_frame_step: IntProperty(
        name="Frames per Snapshot",
        description="Number of frames each snapshot remains active before the next snapshot starts",
        default=10,
        min=1,
        max=100000,
    ) # type: ignore

    # Internal state used when the operator runs as the interactive options dialog.
    use_import_dialog: BoolProperty(
        default=False,
        options={'HIDDEN'},
    ) # type: ignore
    layer_items: CollectionProperty(type=IMPORT3DM_PG_layer_item) # type: ignore
    layer_index: IntProperty(default=0, options={'HIDDEN'}) # type: ignore
    layers_error: StringProperty(default="", options={'HIDDEN'}) # type: ignore
    snapshot_valid: BoolProperty(default=False, options={'HIDDEN'}) # type: ignore
    snapshot_exists: BoolProperty(default=False, options={'HIDDEN'}) # type: ignore
    snapshot_count: IntProperty(default=0, options={'HIDDEN'}) # type: ignore
    snapshot_message: StringProperty(default="", options={'HIDDEN'}) # type: ignore
    layers_select_all: BoolProperty(
        name="All", description="Select all layers", default=False, options={'SKIP_SAVE'},
        update=_layers_select_all_update,
    ) # type: ignore
    layers_select_none: BoolProperty(
        name="None", description="Deselect all layers", default=False, options={'SKIP_SAVE'},
        update=_layers_select_none_update,
    ) # type: ignore

    @classmethod
    def poll(cls, context: bpy.types.Context):
        return context.mode == "OBJECT"

    def _populate_dialog(self):
        # Reset the bulk-selection toggle buttons before loading the new layers.
        self.layers_select_all = False
        self.layers_select_none = False
        info = snapshot_import.inspect_import_dialog(self.filepath)
        self.layer_items.clear()
        for layer in info["layers"]:
            item = self.layer_items.add()
            item.layer_id = layer["id"]
            label = layer["path"] or layer["name"]
            if layer.get("hidden"):
                label += "  (hidden)"
            item.label = label
            item.object_count = layer["object_count"]
            item.selected = True
        self.layer_index = 0
        self.layers_error = info.get("layers_error") or ""

        snapshot_info = info["snapshot"]
        self.snapshot_exists = bool(snapshot_info["exists"])
        self.snapshot_valid = bool(snapshot_info["valid"])
        self.snapshot_count = int(snapshot_info.get("count", 0))
        if self.snapshot_valid:
            names = snapshot_info.get("names") or []
            preview = ", ".join(names[:3])
            if len(names) > 3:
                preview += ", ..."
            self.snapshot_message = "{} snapshot(s), {} named view(s) in {}: {}".format(
                snapshot_info["count"], snapshot_info.get("view_count", 0),
                snapshot_info["filename"], preview)
        else:
            self.snapshot_message = snapshot_info.get("error") or "Snapshot JSON is not valid"
        self.import_snapshots = False
        self.snapshot_frame_step = 10

    def _execute_dialog(self, context):
        selected_ids = [item.layer_id for item in self.layer_items if item.selected]
        if self.layer_items and not selected_ids:
            self.report({'WARNING'}, "Select at least one layer to import")
            return {'CANCELLED'}
        if not self.layer_items and self.layers_error:
            self.report({'ERROR'}, self.layers_error)
            return {'CANCELLED'}
        if self.import_snapshots:
            info = snapshot_import.inspect_snapshot_file(self.filepath)
            if not info["valid"]:
                self.report({'ERROR'}, info["error"] or "Snapshot JSON is not valid")
                return {'CANCELLED'}

        options = {name: getattr(self, name) for name in COMMON_OPTION_NAMES}
        options["import_layers_filter"] = bool(self.layer_items)
        options["import_selected_layers"] = "\n".join(selected_ids)
        options["import_layer_names"] = ""
        options["import_snapshots"] = self.import_snapshots
        options["snapshot_frame_step"] = self.snapshot_frame_step
        result = read_3dm(context, self.filepath, options)
        _report_snapshot_result(self, options)
        return result

    def execute(self, context : bpy.types.Context):
        if self.use_import_dialog:
            return self._execute_dialog(context)
        options = self.as_keywords()
        if options.get("import_snapshots"):
            info = snapshot_import.inspect_snapshot_file(self.filepath)
            if not info["valid"]:
                self.report({'ERROR'}, info["error"] or "Snapshot JSON is not valid")
                return {'CANCELLED'}
        result = read_3dm(context, self.filepath, options)
        _report_snapshot_result(self, options)
        return result

    def draw(self, _ : bpy.types.Context):
        layout = self.layout
        if self.use_import_dialog:
            layout.label(text="Import {}".format(os.path.basename(self.filepath)), icon='FILE')

            # Horizontal dialog: layers on the left, all other options on the right.
            main = layout.split(factor=0.30)
            left = main.column(align=True)
            right = main.column(align=True)

            layers_box = left.box()
            layers_box.label(text="Layers with objects", icon='OUTLINER_COLLECTION')
            if self.layers_error:
                layers_box.label(text=self.layers_error, icon='ERROR')
            elif not self.layer_items:
                layers_box.label(text="No layers with objects found in this file.", icon='INFO')
            else:
                header = layers_box.row()
                header.label(text="Import")
                header.label(text="Layer")
                header.label(text="Objects")
                # Fixed row count matching the right-hand column height; the list
                # scrolls when the file has more layers.
                layers_box.template_list(
                    "IMPORT3DM_UL_layers", "", self, "layer_items",
                    self, "layer_index", rows=18)
                selected = sum(1 for item in self.layer_items if item.selected)
                row = layers_box.row(align=True)
                row.label(text="{} / {} selected".format(selected, len(self.layer_items)))
                row.prop(self, "layers_select_all", toggle=True, text="All")
                row.prop(self, "layers_select_none", toggle=True, text="None")
            layers_box.prop(self, "import_layers_as_empties")

            # Snapshots occupy a single compact row with the frame interval next to the checkbox.
            snapshot_box = right.box()
            snapshot_box.label(text="Snapshots", icon='CAMERA_DATA')
            row = snapshot_box.row(align=True)
            sub = row.row(align=True)
            sub.enabled = self.snapshot_valid
            sub.prop(self, "import_snapshots", text="Import Snapshots")
            sub = row.row(align=True)
            sub.enabled = bool(self.snapshot_valid and self.import_snapshots)
            sub.prop(self, "snapshot_frame_step", text="Frames")
            if self.snapshot_valid:
                snapshot_box.label(text=self.snapshot_message, icon='INFO')
            elif self.snapshot_exists:
                snapshot_box.label(text=self.snapshot_message, icon='ERROR')
            else:
                snapshot_box.label(text=self.snapshot_message, icon='INFO')

            _draw_compact_options(right, self)
            return

        layout.label(text="Import .3dm v{}.{}.{}".format(bl_info_version[0], bl_info_version[1], bl_info_version[2]))
        _draw_common_options(layout, self, show_layer_filter=True)

    def invoke(self, context, event):
        if self.use_import_dialog:
            self._populate_dialog()
            return context.window_manager.invoke_props_dialog(self, width=840)
        self.files = []
        return ImportHelper.invoke_popup(self, context)


def _report_snapshot_result(operator, options):
    report = options.get("snapshot_report")
    if report:
        frames = report.get("frames") or []
        operator.report(
            {'INFO'},
            "Imported {} snapshots and {} named-view cameras (frames 1-{})".format(
                report.get("snapshots", 0), report.get("views", report.get("cameras", 0)),
                frames[-1] if frames else 1),
        )
        if report.get("missing_states"):
            operator.report(
                {'WARNING'},
                "{} object states were missing in the snapshot JSON".format(report["missing_states"]),
            )
    error = options.get("snapshot_error")
    if error:
        operator.report({'WARNING'}, "Snapshots were not imported: {}".format(error))


def _draw_common_options(layout, op, show_layer_filter=True):
    box = layout.box()
    box.label(text="Objects")
    row = box.row()
    col = row.column()
    col.prop(op, "import_brep")
    col.prop(op, "import_extrusions")
    col.prop(op, "import_subd")
    col.prop(op, "import_meshes")
    col = row.column()
    col.prop(op, "import_curves")
    col.prop(op, "import_annotations")
    col.prop(op, "import_pointset")

    box = layout.box()
    box.label(text="Visibility")
    col = box.column()
    col.prop(op, "import_hidden_objects")
    col.prop(op, "import_hidden_layers")

    box = layout.box()
    box.label(text="Layers")
    row = box.row()
    row.prop(op, "import_layers_as_empties")
    if show_layer_filter:
        row = box.row()
        row.prop(op, "import_layers_filter")
        col = box.column()
        col.enabled = op.import_layers_filter
        col.prop(op, "import_layer_names", text="")
    else:
        box.label(text="Use the layer checklist above to choose which layers to import.", icon='INFO')

    box = layout.box()
    box.label(text="Placement")
    box.prop(op, "import_origin_mode")

    box = layout.box()
    box.label(text="Views")
    row = box.row()
    row.prop(op, "import_views")
    row.prop(op, "import_named_views")

    box = layout.box()
    box.label(text="Groups")
    row = box.row()
    row.prop(op, "import_groups")
    row.prop(op, "import_nested_groups")

    box = layout.box()
    box.label(text="Blocks")
    col = box.column()
    col.prop(op, "import_instances")
    col = box.column()
    col.enabled = op.import_instances
    col.prop(op, "import_instances_as_linked_duplicates")
    grid_col = col.column()
    grid_col.enabled = not op.import_instances_as_linked_duplicates
    grid_col.prop(op, "import_instances_grid_layout")
    grid_col.prop(op, "import_instances_grid")

    box = layout.box()
    box.label(text="Materials")
    col = box.column()
    col.prop(op, "link_materials_to")
    col.prop(op, "update_materials")

    box = layout.box()
    box.label(text="Meshes & SubD")
    box.prop(op, "subD_level_viewport")
    box.prop(op, "subD_level_render")
    box.prop(op, "subD_boundary_smooth")
    box.prop(op, "merge_by_distance")
    col = box.column()
    col.enabled = op.merge_by_distance
    col.prop(op, "merge_distance")
    col = box.column()
    col.prop(op, "merge_coplanar_faces")
    sub = col.column()
    sub.enabled = op.merge_coplanar_faces
    sub.prop(op, "merge_coplanar_angle")


def _draw_compact_options(layout, op):
    """Compact two-column grouping of the import options for the dialog."""
    columns = layout.row(align=True)
    left = columns.column(align=True)
    right = columns.column(align=True)

    box = left.box()
    box.label(text="Objects")
    row = box.row()
    col = row.column()
    col.prop(op, "import_brep")
    col.prop(op, "import_extrusions")
    col.prop(op, "import_subd")
    col.prop(op, "import_meshes")
    col = row.column()
    col.prop(op, "import_curves")
    col.prop(op, "import_annotations")
    col.prop(op, "import_pointset")

    box = left.box()
    box.label(text="Visibility")
    box.prop(op, "import_hidden_objects")
    box.prop(op, "import_hidden_layers")

    box = left.box()
    box.label(text="Blocks")
    box.prop(op, "import_instances")
    col = box.column()
    col.enabled = op.import_instances
    col.prop(op, "import_instances_as_linked_duplicates")
    grid_col = col.column()
    grid_col.enabled = not op.import_instances_as_linked_duplicates
    grid_col.prop(op, "import_instances_grid_layout")
    grid_col.prop(op, "import_instances_grid")

    box = right.box()
    box.label(text="Placement")
    box.prop(op, "import_origin_mode", text="")

    box = right.box()
    box.label(text="Views")
    row = box.row()
    row.prop(op, "import_views")
    row.prop(op, "import_named_views")

    box = right.box()
    box.label(text="Groups")
    row = box.row()
    row.prop(op, "import_groups")
    row.prop(op, "import_nested_groups")

    box = right.box()
    box.label(text="Materials")
    box.prop(op, "link_materials_to", text="")
    box.prop(op, "update_materials")

    box = layout.box()
    box.label(text="Meshes & SubD")
    row = box.row()
    col = row.column()
    col.prop(op, "subD_level_viewport", text="SubD Viewport")
    col.prop(op, "subD_level_render", text="SubD Render")
    col.prop(op, "subD_boundary_smooth", text="Boundary")
    col = row.column()
    col.prop(op, "merge_by_distance", text="Merge Vertices")
    sub = col.column()
    sub.enabled = op.merge_by_distance
    sub.prop(op, "merge_distance", text="Distance")
    col = row.column()
    col.prop(op, "merge_coplanar_faces", text="Coplanar N-Gons")
    sub = col.column()
    sub.enabled = op.merge_coplanar_faces
    sub.prop(op, "merge_coplanar_angle", text="Angle")


# ---------------------------------------------------------------------------
# Two-step import dialog: choose .3dm, then choose layers and snapshot options
# ---------------------------------------------------------------------------

class IMPORT3DM_OT_select_file(Operator, ImportHelper):
    """Choose a Rhinoceros .3dm file, then open the import options dialog"""
    bl_idname = "import_3dm.select_file"
    bl_label = "Import Rhinoceros 3D file"
    bl_description = "Choose a .3dm file. Layers and snapshot options are shown in the next dialog"
    bl_options = {'REGISTER'}

    filename_ext = ".3dm"
    filter_glob: StringProperty(
        default="*.3dm",
        options={'HIDDEN'},
        maxlen=1024,
    ) # type: ignore

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if not self.filepath:
            return {'CANCELLED'}
        bpy.ops.import_3dm.some_data('INVOKE_DEFAULT', filepath=self.filepath, use_import_dialog=True)
        return {'FINISHED'}

    def draw(self, context):
        self.layout.label(text="Select a .3dm file. Import options open in the next dialog.", icon='INFO')


class IO_FH_3dm_import(bpy.types.FileHandler):
    bl_idname = "IO_FH_3dm_import"
    bl_label = "File handler for Rhinoceros 3D file import"
    bl_import_operator = "import_3dm.some_data"
    bl_file_extensions = ".3dm"

    @classmethod
    def poll_drop(cls, context):
        return poll_file_object_drop(context)


# Only needed if you want to add into a dynamic menu
def menu_func_import(self, _ : bpy.types.Context):
    self.layout.operator(IMPORT3DM_OT_select_file.bl_idname, text="Rhinoceros 3D (.3dm)")


classes = (
    IMPORT3DM_PG_layer_item,
    IMPORT3DM_UL_layers,
    Import3dm,
    IMPORT3DM_OT_select_file,
    IO_FH_3dm_import,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass


if __name__ == "__main__":
    register()

    # test call
    bpy.ops.import_3dm.some_data('INVOKE_DEFAULT')
