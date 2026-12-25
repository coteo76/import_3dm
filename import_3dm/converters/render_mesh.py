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

import math

import bpy
import bmesh
import bpy.app
import rhino3dm as r3d

from . import utils


def _merge_coplanar_faces(mesh, angle_radians):
    """Dissolve edges between faces whose angle is within the limit.

    This turns planar grids of triangles/quads into n-gons. UVs are
    interpolated onto the merged faces. UV seams are deliberately not used
    as a delimiter: Rhino assigns a default per-face UV mapping to many
    meshes, which would otherwise prevent nearly all coplanar faces from
    merging.
    """
    bm = bmesh.new()
    bm.from_mesh(mesh)
    if bm.faces:
        bmesh.ops.dissolve_limit(
            bm,
            angle_limit=angle_radians,
            use_dissolve_boundaries=False,
            verts=bm.verts[:],
            edges=bm.edges[:],
        )
    bm.to_mesh(mesh)
    bm.free()


def _subd_control_mesh(subd, with_texture_coordinates):
    """Return the SubD control mesh for rhino3dm 8.x and 9.x.

    rhino3dm 9 removed the boolean argument from CreateFromSubDControlNet and
    added CreateFromSubDControlNetWithTextureCoordinates as a separate call.
    """
    if with_texture_coordinates:
        creator = getattr(r3d.Mesh, "CreateFromSubDControlNetWithTextureCoordinates", None)
        if creator is not None:
            return creator(subd)
        return r3d.Mesh.CreateFromSubDControlNet(subd, True)
    try:
        return r3d.Mesh.CreateFromSubDControlNet(subd)
    except TypeError:
        return r3d.Mesh.CreateFromSubDControlNet(subd, False)


def import_render_mesh(context, ob, name, scale, options):
    # concatenate all meshes from all (brep) faces,
    # adjust vertex indices for faces accordingly
    # first get all render meshes
    og = ob.Geometry
    oa = ob.Attributes

    needs_welding = options.get("merge_by_distance", False)
    merge_coplanar = options.get("merge_coplanar_faces", False)
    merge_coplanar_angle = options.get("merge_coplanar_angle", math.radians(1.0))

    msh_tex = list()
    if og.ObjectType == r3d.ObjectType.Extrusion:
        msh = [og.GetMesh(r3d.MeshType.Any)]
    elif og.ObjectType == r3d.ObjectType.Mesh:
        msh = [og]
    elif og.ObjectType == r3d.ObjectType.SubD:
        msh = [_subd_control_mesh(og, False)]
        msh_tex = [_subd_control_mesh(og, True)]
    elif og.ObjectType == r3d.ObjectType.Brep:
        msh = [og.Faces[f].GetMesh(r3d.MeshType.Any) for f in range(len(og.Faces)) if type(og.Faces[f]) != list]
    fidx = 0
    faces = []
    vertices = []
    coords = []
    vcls = []

    # now add all faces and vertices to the main lists
    for m in msh:
        if not m:
            continue
        faces.extend([list(map(lambda x: x + fidx, m.Faces[f])) for f in range(len(m.Faces))])

        # Rhino always uses 4 values to describe faces, which can lead to
        # invalid faces in Blender. Tris will have a duplicate index for the 4th
        # value.
        for f in faces:
            if f[-1] == f[-2]:
                del f[-1]

        fidx = fidx + len(m.Vertices)
        vertices.extend([(m.Vertices[v].X * scale, m.Vertices[v].Y * scale, m.Vertices[v].Z * scale) for v in range(len(m.Vertices))])
        coords.extend([(m.TextureCoordinates[v].X, m.TextureCoordinates[v].Y) for v in range(len(m.TextureCoordinates))])
        vcls.extend((m.VertexColors[v][0], m.VertexColors[v][1], m.VertexColors[v][2], m.VertexColors[v][3]) for v in range(len(m.VertexColors)))

    scope = options.get("import_scope", None)
    tags = utils.create_scoped_tag_dict(scope, utils.attribute_id(oa), oa.Name)
    mesh = utils.get_or_create_iddata(context.blend_data.meshes, tags, None)
    mesh.clear_geometry()
    # clear_geometry does not remove UV layers/attributes on a re-import.
    while len(mesh.uv_layers):
        mesh.uv_layers.remove(mesh.uv_layers[0])
    existing_color = mesh.attributes.get("RhinoColor")
    if existing_color is not None:
        mesh.attributes.remove(existing_color)
    mesh.from_pydata(vertices, [], faces, shade_flat=False)

    coords_tex = list()
    for mt in msh_tex:
        if not mt:
            continue
        coords_tex.extend([(mt.TextureCoordinates[v].X, mt.TextureCoordinates[v].Y) for v in range(len(mt.TextureCoordinates))])

    if mesh.loops:  # and len(coords) == len(vertices):
        # todo:
        # * check for multiple mappings and handle them
        # * get mapping name (missing from rhino3dm)
        # * rhino assigns a default mapping to unmapped objects, so if nothing is specified, this will be imported

        #create a new uv_layer and copy texcoords from input mesh
        mesh.uv_layers.new(name="RhinoUVMap")

        if sum(len(x) for x in faces) == len(mesh.uv_layers["RhinoUVMap"].data):
            uvl = mesh.uv_layers["RhinoUVMap"].data[:]

            for loop in mesh.loops:
                try:
                    if coords_tex:
                        uvl[loop.index].uv = coords_tex[loop.index]
                    elif coords:
                        # print(loop.index, loop.vertex_index, len(uvl), len(coords))
                        uvl[loop.index].uv = coords[loop.vertex_index]
                    # else: no texture coordinates; keep Blender's defaults.
                except IndexError:
                    print(name)
                    import traceback
                    print(traceback.format_exc())

            mesh.validate()
            mesh.update()

        else:
            #in case there was a data mismatch, cleanup the created layer
            mesh.uv_layers.remove(mesh.uv_layers["RhinoUVMap"])

    if len(vcls) == len(vertices):
        mesh.attributes.new("RhinoColor", "FLOAT_COLOR", "POINT")
        rcl = mesh.attributes["RhinoColor"]
        for i in range(len(vcls)):
            vcl = vcls[i]
            rcl.data[i].color =  (vcl[0] / 255.0, vcl[1] / 255.0, vcl[2] / 255.0, vcl[3] / 255.0)

        mesh.validate()
        mesh.update()

    if needs_welding:
        bm = bmesh.new()
        bm.from_mesh(mesh)
        merge_distance = options.get("merge_distance", 0.0001)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=merge_distance)
        bm.to_mesh(mesh)
        bm.free()

    if merge_coplanar:
        _merge_coplanar_faces(mesh, merge_coplanar_angle)

    if needs_welding:
        if bpy.app.version >= (4, 1):
            mesh.set_sharp_from_angle(angle=0.523599) # 30deg
        else:
            mesh.use_auto_smooth = True

    mesh.update()

    # done, now add object to blender
    return mesh
