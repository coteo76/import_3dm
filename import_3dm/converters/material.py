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

from __future__ import annotations

import binascii
import struct
import bpy
import rhino3dm as r3d
from bpy_extras.node_shader_utils import ShaderWrapper, PrincipledBSDFWrapper
from bpy_extras.node_shader_utils import rgba_to_rgb, rgb_to_rgba
from . import utils
from . import rdk_manager
from pathlib import Path, PureWindowsPath, PurePosixPath
import base64
import tempfile
import uuid
import os

from typing import Any, Tuple

### default Rhino material name
DEFAULT_RHINO_MATERIAL = "Rhino Default Material"
DEFAULT_TEXT_MATERIAL = "Rhino Default Text"
DEFAULT_RHINO_MATERIAL_ID = uuid.UUID("00000000-ABCD-EF01-2345-000000000000")
DEFAULT_RHINO_TEXT_MATERIAL_ID = uuid.UUID("00000000-ABCD-EF01-6789-000000000000")

#### material hashing functions

_black = (0, 0, 0, 1.0)
_white = (0.2, 1.0, 0.6, 1.0)


def Bbytes(b):
    """
    Return bytes representation of boolean
    """
    return struct.pack("?", b)


def Fbytes(f):
    """
    Return bytes representation of float
    """
    return struct.pack("f", f)


def Cbytes(c):
    """
    Return bytes representation of Color, a 4-tuple containing integers
    """
    return struct.pack("IIII", *c)


def tobytes(d):
    t = type(d)
    if t is bool:
        return Bbytes(d)
    if t is float:
        return Fbytes(d)
    if t is tuple and len(d) == 4:
        return Cbytes(d)


def hash_color(C, crc):
    """
    return crc from color C
    """
    crc = binascii.crc32(tobytes(C), crc)
    return crc


def hash_material(M):
    """
    Hash a rhino3dm.Material. A CRC32 is calculated using the
    material name and data that affects render results
    """
    crc = 13
    crc = binascii.crc32(_parameter_text(M.Name).encode("utf-8"))
    crc = hash_color(M.DiffuseColor, crc)
    crc = hash_color(M.EmissionColor, crc)
    crc = hash_color(M.ReflectionColor, crc)
    crc = hash_color(M.SpecularColor, crc)
    crc = hash_color(M.TransparentColor, crc)
    crc = binascii.crc32(tobytes(M.DisableLighting), crc)
    crc = binascii.crc32(tobytes(M.FresnelIndexOfRefraction), crc)
    crc = binascii.crc32(tobytes(M.FresnelReflections), crc)
    crc = binascii.crc32(tobytes(M.IndexOfRefraction), crc)
    crc = binascii.crc32(tobytes(M.ReflectionGlossiness), crc)
    crc = binascii.crc32(tobytes(M.Reflectivity), crc)
    crc = binascii.crc32(tobytes(M.RefractionGlossiness), crc)
    crc = binascii.crc32(tobytes(M.Shine), crc)
    crc = binascii.crc32(tobytes(M.Transparency), crc)
    return crc


def srgb_eotf(srgb_color: Tuple[float, float, float, float]) -> Tuple[float, float, float, float]:
    # sRGB piece-wise electro optical transfer function
    # also known as "sRGB to linear"
    # assuming Rhino uses this instead of pure 2.2 gamma function
    def cc(value):
        if value <= 0.04045:
            return value / 12.92
        else:
            return ((value + 0.055) / 1.055) ** 2.4

    linear_color = tuple(cc(x) for x in srgb_color)
    return linear_color


def _parameter_text(value) -> str:
    """Convert a render-content parameter to text for rhino3dm 8.x and 9.x."""
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", "replace")
    return str(value)


def _parameter_bytes(value) -> bytes:
    """Return a stable, type-aware byte representation for hashing."""
    if value is None:
        return b"<none>"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return b"bytes:" + bytes(value)
    if isinstance(value, bool):
        return b"bool:1" if value else b"bool:0"
    if isinstance(value, (int, float)):
        return ("number:" + repr(float(value))).encode("utf-8")
    if isinstance(value, str):
        return b"str:" + value.encode("utf-8")
    if isinstance(value, (tuple, list)):
        return b"tuple:(" + b",".join(_parameter_bytes(v) for v in value) + b")"
    if all(hasattr(value, attr) for attr in ("R", "G", "B")):
        rgba = (float(value.R), float(value.G), float(value.B), float(getattr(value, "A", 1.0)))
        return ("rgba:" + ",".join(repr(v) for v in rgba)).encode("utf-8")
    return b"repr:" + str(value).encode("utf-8")


def _parse_color_text(text):
    parts = [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]
    if len(parts) < 3:
        return None
    try:
        values = [float(part) for part in parts[:4]]
    except ValueError:
        return None
    if len(values) == 3:
        values.append(1.0)
    return values


def _normalize_color(values):
    r, g, b = values[0], values[1], values[2]
    a = values[3] if len(values) > 3 else 1.0
    if max(abs(r), abs(g), abs(b)) > 1.0001:
        # 8-bit colour components (possibly also alpha).
        r, g, b = r / 255.0, g / 255.0, b / 255.0
        if abs(a) > 1.0001:
            a = a / 255.0
    return (r, g, b, a)


def _color_values(value):
    """Extract an (r, g, b, a) tuple from a typed RenderContent parameter."""
    if value is None:
        return None
    if isinstance(value, str):
        return _parse_color_text(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        # Some builds return text-encoded parameter values as bytes.
        try:
            text = raw.decode("utf-8").strip()
            parsed = _parse_color_text(text)
            if parsed is not None:
                return _normalize_color(parsed)
        except Exception:
            pass
        try:
            if len(raw) == 3:
                return _normalize_color([raw[0], raw[1], raw[2], 255.0])
            if len(raw) == 4:
                return _normalize_color([raw[0], raw[1], raw[2], raw[3]])
            if len(raw) == 12:
                vals = list(struct.unpack("<3f", raw)) + [1.0]
                return _normalize_color(vals)
            if len(raw) == 16:
                return _normalize_color(list(struct.unpack("<4f", raw)))
            if len(raw) == 24:
                vals = list(struct.unpack("<3d", raw)) + [1.0]
                return _normalize_color(vals)
            if len(raw) == 32:
                return _normalize_color(list(struct.unpack("<4d", raw)))
        except Exception:
            return None
        return None
    if all(hasattr(value, attr) for attr in ("R", "G", "B")):
        return _normalize_color([
            float(value.R), float(value.G), float(value.B), float(getattr(value, "A", 1.0))
        ])
    if isinstance(value, (tuple, list)):
        try:
            vals = [float(v) for v in value]
        except (TypeError, ValueError):
            return None
        if len(vals) >= 3:
            if len(vals) == 3:
                vals.append(1.0)
            return _normalize_color(vals[:4])
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _normalize_color([float(value), float(value), float(value), 1.0])
    return None


def get_color_field(rm : r3d.RenderMaterial, field_name : str) -> Tuple[float, float, float, float]:
    """
    Get a color field from a rhino3dm render material (8.x strings or 9.x
    typed values such as Color4f, tuples or bytes).
    """
    values = _color_values(rm.GetParameter(field_name))
    if values is None:
        return _white
    return srgb_eotf(values)


def get_float_field(rm : r3d.RenderMaterial, field_name : str, default : float = 0.0) -> float:
    """
    Get a float field from a rhino3dm render material.
    """
    value = rm.GetParameter(field_name)
    if value is None:
        return default
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        value = bytes(value).decode("utf-8", "replace")
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return default
    if all(hasattr(value, attr) for attr in ("R", "G", "B")):
        return float(value.R)
    if isinstance(value, (tuple, list)) and value:
        try:
            return float(value[0])
        except (TypeError, ValueError):
            return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default

def get_bool_field(rm : r3d.RenderMaterial, field_name : str) -> bool:
    """
    Get a boolean field from a rhino3dm render material.
    """
    value = rm.GetParameter(field_name)
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, (bytes, bytearray, memoryview)):
        value = bytes(value).decode("utf-8", "replace")
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)

def hash_rendermaterial(M : r3d.RenderMaterial):
    """
    Hash a rhino3dm.Material. A CRC32 is calculated using the
    material name and data that affects render results.
    """
    crc = 13
    crc = binascii.crc32(_parameter_text(M.Name).encode("utf-8"))
    for field_name in (
        "pbr-base-color",
        "pbr-emission",
        "pbr-subsurface_scattering-color",
    ):
        crc = binascii.crc32(_parameter_bytes(M.GetParameter(field_name)), crc)
    for field_name in (
        "pbr-opacity",
        "pbr-opacity-ior",
        "pbr-opacity-roughness",
        "pbr-roughness",
        "pbr-metallic",
    ):
        crc = binascii.crc32(_parameter_bytes(get_float_field(M, field_name)), crc)
    return crc & 0xFFFFFFFF



def material_name(m):
    h = hash_material(m)
    return m.Name # + "~" + str(h)

def rendermaterial_name(m):
    h = hash_rendermaterial(m)
    return m.Name  #+ "~" + str(h)


class PlasterWrapper(ShaderWrapper):
    NODES_LIST = (
        "node_out",
        "node_diffuse_bsdf",

        "_node_texcoords",
    )

    __slots__ = (
        "material",
        *NODES_LIST
    )

    NODES_LIST = ShaderWrapper.NODES_LIST + NODES_LIST

    def __init__(self, material):
        super().__init__(material, is_readonly=False)

    def update(self):
        super(PlasterWrapper, self).update()

        tree = self.material.node_tree
        nodes = tree.nodes
        links = tree.links

        nodes.clear()

        node_out = nodes.new('ShaderNodeOutputMaterial')
        node_out.label = "Material Output"
        self._grid_to_location(1, 1, ref_node=node_out)
        self.node_out = node_out

        node_diffuse_bsdf = nodes.new('ShaderNodeBsdfDiffuse')
        node_diffuse_bsdf.label = "Diffuse BSDF"
        self._grid_to_location(0, 1, ref_node=node_diffuse_bsdf)
        links.new(node_diffuse_bsdf.outputs["BSDF"], self.node_out.inputs["Surface"])
        self.node_diffuse_bsdf = node_diffuse_bsdf

    def base_color_get(self):
        if self.node_diffuse_bsdf is None:
            return self.material.diffuse_color
        return self.node_diffuse_bsdf.inputs["Color"].default_value

    def base_color_set(self, color):
        #color = rgb_to_rgba(color)
        self.material.diffuse_color = color
        if self.node_diffuse_bsdf is not None:
            self.node_diffuse_bsdf.inputs["Color"].default_value = color

    base_color = property(base_color_get, base_color_set)


def paint_material(rhino_material : r3d.RenderMaterial, blender_material : bpy.types.Material):
    paint = PrincipledBSDFWrapper(blender_material, is_readonly = False)
    col = get_color_field(rhino_material, "color")[0:3]
    roughness = 1.0 - get_float_field(rhino_material, "reflectivity")
    paint.base_color = col
    paint.metallic = 0.0
    paint.specular = 0.5
    paint.roughness = roughness
    _apply_optional_emission(rhino_material, paint)

def plaster_material(rhino_material : r3d.RenderMaterial, blender_material : bpy.types.Material):
    plaster = PlasterWrapper(blender_material)
    col = get_color_field(rhino_material, "color")
    plaster.base_color = col

def default_material(blender_material : bpy.types.Material):
    plaster = PlasterWrapper(blender_material)
    plaster.base_color = (0.9, 0.9, 0.9, 1.0)

def default_text_material(blender_material : bpy.types.Material):
    plaster = PlasterWrapper(blender_material)
    plaster.base_color = (0.05, 0.05, 0.05, 1.0)

def metal_material(rhino_material : r3d.RenderMaterial, blender_material : bpy.types.Material):
    metal = PrincipledBSDFWrapper(blender_material, is_readonly=False)
    col = get_color_field(rhino_material, "color")[0:3]
    roughness = get_float_field(rhino_material, "polish-amount")
    metal.base_color = col
    metal.metallic = 1.0
    metal.roughness = roughness
    metal.transmission = 0.0

def glass_material(rhino_material : r3d.RenderMaterial, blender_material : bpy.types.Material):
    glass = PrincipledBSDFWrapper(blender_material, is_readonly=False)
    col = get_color_field(rhino_material, "color")[0:3]
    roughness = 1.0 - get_float_field(rhino_material, "clarity-amount")
    ior = get_float_field(rhino_material, "ior", 1.5)
    if ior <= 0.0:
        ior = 1.5
    glass.base_color = col
    glass.transmission = 1.0
    glass.roughness = roughness
    glass.metallic = 0.0
    glass.ior = ior
    _apply_optional_emission(rhino_material, glass)

def plastic_material(rhino_material : r3d.RenderMaterial, blender_material : bpy.types.Material):
    plastic = PrincipledBSDFWrapper(blender_material, is_readonly=False)
    col = get_color_field(rhino_material, "color")[0:3]
    roughness = 1.0 - get_float_field(rhino_material, "polish-amount")
    transparency = get_float_field(rhino_material, "transparency")
    plastic.base_color = col
    plastic.transmission = transparency
    plastic.roughness = roughness
    plastic.metallic = 0.0
    plastic.ior = 1.5
    _apply_optional_emission(rhino_material, plastic)


def _get_blender_pbr_texture(pbr : PrincipledBSDFWrapper, field_name : str):
    if field_name == "pbr-base-color":
        return pbr.base_color_texture
    elif field_name == "pbr-roughness":
        return pbr.roughness_texture
    elif field_name == "pbr-metallic":
        return pbr.metallic_texture
    elif field_name == "pbr-specular":
        return pbr.specular_texture
    elif field_name == "pbr-opacity":
        return pbr.transmission_texture
    elif field_name == "pbr-alpha":
        return pbr.alpha_texture
    elif field_name == "pbr-emission":
        return pbr.emission_color_texture
    elif field_name == "pbr-emission-double-amount":
        return pbr.emission_strength_texture
    else:
        raise ValueError(f"Unknown field name {field_name}")


def _get_blender_basic_texture(pbr : PrincipledBSDFWrapper, field_name : str):
    if field_name == "bitmap-texture":
        return pbr.base_color_texture
    else:
        raise ValueError(f"Unknown field name {field_name}")

def _child_filename(child):
    """Return a texture child's file name across rhino3dm 8/9 attribute names."""
    for attr in ("FileName", "Filename"):
        try:
            value = getattr(child, attr)
        except Exception:
            continue
        if value:
            return _parameter_text(value)
    return ""


def handle_pbr_texture(rhino_material : r3d.RenderMaterial, pbr : PrincipledBSDFWrapper, field_name : str):
    rhino_tex = rhino_material.FindChild(field_name)
    if rhino_tex:
        filename = _child_filename(rhino_tex)
        if not filename:
            return
        fp = _name_from_embedded_filepath(filename)
        use_alpha = get_bool_field(rhino_tex, "use-alpha-channel")
        if fp in _efps.keys():
            pbr_tex = _get_blender_pbr_texture(pbr, field_name)
            img = _efps[fp]
            pbr_tex.node_image.image = img
            if use_alpha and field_name in ("pbr-base-color", "diffuse"):
                pbr.material.node_tree.links.new(pbr_tex.node_image.outputs['Alpha'], pbr.node_principled_bsdf.inputs['Alpha'])
        else:
            print(f"Image {fp} not found in Blender")


def handle_basic_texture(rhino_material : r3d.RenderMaterial, pbr : PrincipledBSDFWrapper, field_name : str):
    rhino_tex = rhino_material.FindChild(field_name)
    if rhino_tex:
        filename = _child_filename(rhino_tex)
        if not filename:
            return
        fp = _name_from_embedded_filepath(filename)
        if fp in _efps.keys():
            pbr_tex = _get_blender_basic_texture(pbr, field_name)
            img = _efps[fp]
            pbr_tex.node_image.image = img
        else:
            print(f"Image {fp} not found in Blender")

def pbr_material(rhino_material : r3d.RenderMaterial, blender_material : bpy.types.Material):
    pbr = PrincipledBSDFWrapper(blender_material, is_readonly=False)

    refl = get_float_field(rhino_material, "pbr-metallic")
    transp = 1.0 - get_float_field(rhino_material, "pbr-opacity", 1.0)
    ior = get_float_field(rhino_material, "pbr-opacity-ior", 1.5)
    if ior <= 0.0:
        ior = 1.5
    roughness = get_float_field(rhino_material, "pbr-roughness")
    spec = get_float_field(rhino_material, "pbr-specular", 0.5)
    if spec <= 0.0 and refl > 0.0:
        # Rhino PBR "metallic" is treated as specular reflectance here:
        # only rdk-metal-material is imported as Blender metal.
        spec = min(1.0, refl)
    alpha = get_float_field(rhino_material, "pbr-alpha", 1.0)
    basecol = get_color_field(rhino_material, "pbr-base-color")
    emission_color = get_color_field(rhino_material, "pbr-emission")
    emission_amount = get_float_field(rhino_material, "emission-multiplier", 1.0)

    pbr.base_color = basecol[0:3]
    pbr.metallic = 0.0
    pbr.transmission = transp
    pbr.ior = ior
    pbr.roughness = roughness
    pbr.specular = spec
    pbr.emission_color = emission_color[0:3]
    pbr.emission_strength = emission_amount
    pbr.alpha = alpha

    handle_pbr_texture(rhino_material, pbr, "pbr-base-color")
    handle_pbr_texture(rhino_material, pbr, "pbr-roughness")
    handle_pbr_texture(rhino_material, pbr, "pbr-specular")
    handle_pbr_texture(rhino_material, pbr, "pbr-opacity")
    handle_pbr_texture(rhino_material, pbr, "pbr-alpha")
    handle_pbr_texture(rhino_material, pbr, "pbr-emission")
    handle_pbr_texture(rhino_material, pbr, "emission-multiplier")

def rcm_basic_material(rhino_material : r3d.RenderMaterial, blender_material : bpy.types.Material):
    pbr = PrincipledBSDFWrapper(blender_material, is_readonly=False)

    base_color = get_color_field(rhino_material, "diffuse")
    trans_color = _first_color_field(
        rhino_material, ("transparency-color",), (0.0, 0.0, 0.0, 1.0))
    refl_color = _first_color_field(
        rhino_material, ("reflectivity-color",), (1.0, 1.0, 1.0, 1.0))

    fresnel_enabled = get_bool_field(rhino_material, "fresnel-enabled")

    transparency = get_float_field(rhino_material, "transparency")
    reflectivity = get_float_field(rhino_material, "reflectivity")
    ior = get_float_field(rhino_material, "ior", 1.5)
    if ior <= 0.0:
        ior = 1.5
    roughness = 1.0 - get_float_field(rhino_material, "polish-amount")

    if transparency > 0.0:
        base_color = trans_color
    pbr.base_color = base_color[0:3]
    pbr.roughness = roughness
    pbr.metallic = 0.0
    # Rhino basic-material reflectivity is a specular/Fresnel reflection,
    # never a metallic workflow flag. Only rdk-metal-material is metal.
    pbr.specular = max(0.0, min(1.0, reflectivity))
    if fresnel_enabled:
        pbr.specular_tint = refl_color[0:3]
    pbr.transmission = transparency
    pbr.ior = ior
    _apply_optional_emission(rhino_material, pbr)
    handle_basic_texture(rhino_material, pbr, "bitmap-texture")



def _first_color_field(rhino_material, field_names, default):
    for field_name in field_names:
        if rhino_material.GetParameter(field_name) is not None:
            return get_color_field(rhino_material, field_name)
    return default


def _first_float_field(rhino_material, field_names, default):
    for field_name in field_names:
        if rhino_material.GetParameter(field_name) is not None:
            return get_float_field(rhino_material, field_name, default)
    return default


def _apply_optional_emission(rhino_material, pbr):
    """Apply Principled emission inputs when the material exposes emission."""
    color = _first_color_field(
        rhino_material, ("emission", "emission-color"), (0.0, 0.0, 0.0, 1.0))
    if max(color[0], color[1], color[2]) > 1e-6:
        strength = _first_float_field(
            rhino_material, ("emission-multiplier", "intensity", "emission-strength"), 1.0)
        pbr.emission_color = color[0:3]
        pbr.emission_strength = max(0.0, strength)
    else:
        pbr.emission_color = (0.0, 0.0, 0.0)
        pbr.emission_strength = 0.0


def emission_material(rhino_material : r3d.RenderMaterial, blender_material : bpy.types.Material):
    """Rhino emission render material -> Principled BSDF emission inputs."""
    pbr = PrincipledBSDFWrapper(blender_material, is_readonly=False)
    emission_color = _first_color_field(
        rhino_material, ("color", "emission-color", "emission"), (1.0, 1.0, 1.0, 1.0))
    strength = _first_float_field(
        rhino_material, ("intensity", "emission-multiplier", "emission-strength"), 1.0)

    # A pure emitter has no diffuse reflection; all light comes from emission.
    pbr.base_color = (0.0, 0.0, 0.0)
    pbr.metallic = 0.0
    pbr.roughness = 1.0
    pbr.specular = 0.0
    pbr.emission_color = emission_color[0:3]
    pbr.emission_strength = max(0.0, strength)
    # Solid viewport colour follows the emission colour (strength is display-only).
    blender_material.diffuse_color = (emission_color[0], emission_color[1], emission_color[2], 1.0)


def not_yet_implemented(rhino_material : r3d.RenderMaterial, blender_material : bpy.types.Material):
    paint = PlasterWrapper(blender_material)
    paint.base_color = (1.0, 0.0, 1.0, 1.0)

material_handlers = {
    'rdk-paint-material': paint_material,
    'rdk-metal-material': metal_material,
    'rdk-plaster-material': plaster_material,
    'rdk-glass-material': glass_material,
    'rdk-plastic-material': plastic_material,
    'rdk-emission-material': emission_material,
    'rcm-basic-material': rcm_basic_material,
    '5a8d7b9b-cdc9-49de-8c16-2ef64fb097ab': pbr_material,
}

def harvest_from_rendercontent(model : r3d.File3dm, mat : r3d.RenderMaterial, blender_material : bpy.types.Material):
    typeName = mat.TypeName
    # Rebuild from a clean tree so re-importing a material of another type (or
    # an old magenta placeholder) never leaves a stale active Material Output.
    node_tree = getattr(blender_material, "node_tree", None)
    if node_tree is not None:
        node_tree.nodes.clear()

    material_handler = material_handlers.get(typeName, not_yet_implemented)
    material_handler(mat, blender_material)


_model = None
_efps = None

def _name_from_embedded_filepath(efp : str) -> str:
    efp = _parameter_text(efp)
    efpath = PureWindowsPath(efp)
    if not efpath.drive:
        efpath = PurePosixPath(efp)
    return efpath.name

def _embedded_file_paths(model : r3d.File3dm):
    """List embedded file paths with rhino3dm 8.x and 9.x APIs."""
    if hasattr(model, "EmbeddedFilePaths"):
        return list(model.EmbeddedFilePaths())
    embedded = getattr(model, "EmbeddedFiles", None)
    if embedded is None:
        return []
    paths = []
    for index in range(embedded.Count):
        entry = embedded.FindIndex(index)
        if entry is not None and entry.Filename:
            paths.append(entry.Filename)
    return paths


def _find_render_material(model, instance_id):
    """Find a render material by instance id (rhino3dm 8.x and 9.x)."""
    render_materials = getattr(model, "RenderMaterials", None)
    if render_materials is not None and hasattr(render_materials, "Find"):
        try:
            found = render_materials.Find(instance_id)
            if found is not None:
                return found
        except Exception:
            pass
    render_content = getattr(model, "RenderContent", None)
    if render_content is not None and hasattr(render_content, "FindId"):
        try:
            return render_content.FindId(instance_id)
        except Exception:
            pass
    return None


def _is_physically_based(material) -> bool:
    flag = getattr(material, "IsPhysicallyBased", None)
    if flag is None:
        flag = getattr(material, "PhysicallyBased", False)
    return bool(flag() if callable(flag) else flag)


def handle_embedded_files(model : r3d.File3dm):
    global _model, _efps
    _model = model
    _efps = dict()

    for rhino_embedded_filename in _embedded_file_paths(_model):

        if rhino_embedded_filename in _efps.keys():
            continue

        encoded_img = _model.GetEmbeddedFileAsBase64(rhino_embedded_filename)
        decoded_img = base64.b64decode(encoded_img)

        ef_name = _name_from_embedded_filepath(rhino_embedded_filename)

        with tempfile.NamedTemporaryFile(delete=False) as tmpf:
            tmpf.write(decoded_img)

        blender_image = bpy.context.blend_data.images.load(tmpf.name, check_existing=True)
        blender_image.name = ef_name
        blender_image.pack()
        _efps[ef_name] = blender_image

        tmpfpath = tmpf.name
        try:
            tmpf.close()
            os.unlink(tmpfpath)
        except RuntimeError:
            pass



def handle_materials(context, model : r3d.File3dm, materials, update):
    """
    """
    handle_embedded_files(model)

    if DEFAULT_RHINO_MATERIAL not in materials:
        tags = utils.create_tag_dict(DEFAULT_RHINO_MATERIAL_ID, DEFAULT_RHINO_MATERIAL)
        blmat = utils.get_or_create_iddata(context.blend_data.materials, tags, None)
        default_material(blmat)
        materials[DEFAULT_RHINO_MATERIAL] = blmat

    if DEFAULT_TEXT_MATERIAL not in materials:
        tags = utils.create_tag_dict(DEFAULT_RHINO_TEXT_MATERIAL_ID, DEFAULT_TEXT_MATERIAL)
        blmat = utils.get_or_create_iddata(context.blend_data.materials, tags, None)
        default_text_material(blmat)
        materials[DEFAULT_TEXT_MATERIAL] = blmat

    for mat in model.Materials:
        if not _is_physically_based(mat):
            mat.ToPhysicallyBased()
        m = _find_render_material(model, mat.RenderMaterialInstanceId)

        if not m:
            continue

        matname = rendermaterial_name(m)
        if matname not in materials:
            tags = utils.create_tag_dict(m.Id, m.Name)
            blmat = utils.get_or_create_iddata(context.blend_data.materials, tags, None)
            if update:
                harvest_from_rendercontent(model, m, blmat)
            materials[matname] = blmat
