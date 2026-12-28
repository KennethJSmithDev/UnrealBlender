"""Blender → Unreal Material Bridge, Blender add-on.

Native Blender FBX transports meshes, weights and rig data. Our sidecar stores
the supported Principled BSDF surface and exact, relocatable texture payloads.
"""

bl_info = {
    "name": "Blender to Unreal Material Bridge",
    "author": "Blender UE Bridge contributors",
    "version": (0, 1, 0),
    "blender": (4, 2, 0),
    "location": "File > Export > Unreal Material Bundle (.uebridge)",
    "description": "Export selected FBX and a portable Principled PBR material bundle",
    "category": "Import-Export",
}

import hashlib
import json
import os
from pathlib import Path
import tempfile

from .pbr_export import UnsupportedGraph, analyse_material


def _prove_grayscale(image):
    """Exact grayscale predicate on Blender's decoded pixels; no sampling.

    Chunking bounds temporary Python memory even for large RGBA maps. If the
    image cannot be inspected the safe path is an explicit component link.
    """
    pixels = getattr(image, "pixels", None)
    if pixels is None:
        return False
    try:
        width, height = image.size
        n = len(pixels)
        count = int(width) * int(height)
        if not count or not n or n % count != 0:
            return False
        channels = n // count
        if channels == 1:
            return True
        if channels not in (3, 4):
            return False
        stride = channels * 32768
        for start in range(0, n, stride):
            values = pixels[start:min(start + stride, n)]
            red = values[0::channels]
            if red != values[1::channels] or red != values[2::channels]:
                return False
        return True
    except (AttributeError, TypeError, ValueError, OverflowError, RuntimeError):
        return False


def _write_image(image, staging, bpy):
    """Export only supported image payload formats, without leaking source paths."""
    if getattr(image, "is_dirty", False):
        raise UnsupportedGraph("image has unsaved pixel changes; save it first")
    packed = getattr(image, "packed_file", None)
    source = None
    temp = None
    if packed is None:
        raw = getattr(image, "filepath", "")
        if not raw:
            raise UnsupportedGraph("image has no saved or packed source")
        src = Path(bpy.path.abspath(raw, library=getattr(image, "library", None)))
        if not src.is_file():
            raise UnsupportedGraph("image source not found: " + image.name)
        source = src.open("rb")
    try:
        if packed is not None:
            import io
            source = io.BytesIO(packed.data)
        root = staging / "textures"
        root.mkdir(exist_ok=True)
        sha = hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=root, prefix="writing-", delete=False) as f:
            temp = Path(f.name)
            header = source.read(32)
            # Use the encoded file signature (not an artist-controlled name or
            # path). UE built-in TextureFactory decodes these formats directly.
            ext = ".png" if header.startswith(b"\x89PNG\r\n\x1a\n") else (
                ".jpg" if header.startswith(b"\xff\xd8\xff") else None)
            if ext is None:
                raise UnsupportedGraph("only PNG/JPEG images are supported; convert " + image.name)
            sha.update(header); f.write(header)
            while True:
                block = source.read(1 << 20)
                if not block:
                    break
                sha.update(block); f.write(block)
        dest = root / (sha.hexdigest() + ext)
        if not dest.exists():
            temp.rename(dest)
            temp = None
        return dest.relative_to(staging).as_posix()
    finally:
        if source is not None:
            source.close()
        if temp is not None and temp.exists():
            temp.unlink()


def export_bundle(context, output_dir, strict=True, bake_procedural=False, bake_resolution=64):
    """Export into a *new* directory. Returns a manifest dict on success.

    For scripts: import blender_ue_bridge; export_bundle(bpy.context, new_dir).
    Select every desired mesh and any controlling armature before export.
    Opt in to bounded UV0 channel snapshots with bake_procedural=True.
    """
    import bpy
    from .bake_channels import ChannelBaker, validate_mesh_domain
    if bake_procedural and not strict:
        raise ValueError("Procedural baking requires strict validation")
    if bpy.app.version[:2] < (4, 2):
        raise ValueError("Blender 4.2 or newer required")
    if context.mode != "OBJECT":
        raise ValueError("Switch to Object Mode before exporting")
    output = Path(output_dir).expanduser().absolute()
    if os.path.lexists(output):
        raise FileExistsError("Choose a new bundle name; existing bundles are never overwritten")
    if not output.parent.is_dir():
        raise ValueError("Choose an existing parent directory")
    objects = list(context.selected_objects)
    meshes = [obj for obj in objects if obj.type == "MESH"]
    if not meshes:
        raise ValueError("Select at least one mesh")
    rigs = []
    armatures = [obj for obj in objects if obj.type == "ARMATURE"]
    for obj in meshes:
        rig = obj.find_armature()
        if rig is not None and rig not in objects:
            raise ValueError("Also select the armature controlling " + obj.name)
        rigs.append(rig)
    if all(rig is None for rig in rigs):
        if armatures:
            raise ValueError("Unselect extraneous armatures before exporting a static mesh bundle")
        mesh_type = "static"
    elif any(rig is None for rig in rigs) or len(armatures) != 1 or any(rig != armatures[0] for rig in rigs):
        raise ValueError("Export either static meshes or meshes driven by one selected armature, never a mixture")
    else:
        mesh_type = "skeletal"
    # Verify the same first UV layer convention for all owners of each material.
    owners = {}
    owner_meshes = {}
    mats = {}
    bundle_warnings = []
    for obj in sorted(meshes, key=lambda o: o.name):
        uvs = obj.data.uv_layers
        first = uvs[0].name if len(uvs) else None
        rendered = next((uv.name for uv in uvs if uv.active_render), None)
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None:
                raise ValueError("Empty material slot on " + obj.name + "; assign or remove the slot")
            folded = mat.name.casefold()
            if folded in mats and mats[folded] != mat:
                raise ValueError("Ambiguous material names in FBX/Unreal: " + mat.name)
            mats[folded] = mat
            owners.setdefault(folded, []).append((first, rendered))
            owner_meshes.setdefault(folded, []).append(obj)
        if not len(obj.material_slots):
            raise ValueError("No material assigned to mesh: " + obj.name)
    with tempfile.TemporaryDirectory(prefix=".blender-ue-export-", dir=output.parent) as work:
        staging = Path(work) / "bundle"
        staging.mkdir()
        tex_cache = {}
        gray_cache = {}

        def save_image(image):
            key = image.as_pointer()
            if key not in tex_cache:
                tex_cache[key] = _write_image(image, staging, bpy)
            return tex_cache[key]

        def grayscale_proof(image):
            key = image.as_pointer()
            if key not in gray_cache:
                gray_cache[key] = _prove_grayscale(image)
            return gray_cache[key]

        materials = []
        baker = ChannelBaker(context, staging, bake_resolution) if bake_procedural else None
        approved_domains = set()

        def bake_texture(material, socket, role, uv_layers):
            key = material.name.casefold()
            if key not in approved_domains:
                validate_mesh_domain(owner_meshes[key])
                approved_domains.add(key)
            result = baker(material, socket, role, uv_layers)
            return result

        if baker:
            bake_texture.resolution = baker.resolution

        for key in sorted(mats):
            entry, notes = analyse_material(mats[key], owners[key], save_image, strict=strict,
                                            grayscale_proof=grayscale_proof,
                                            bake_texture=bake_texture if baker else None)
            materials.append(entry)
            bundle_warnings.extend(notes)
        fbx = staging / "scene.fbx"
        result = bpy.ops.export_scene.fbx(
            filepath=str(fbx), use_selection=True, object_types={"MESH", "ARMATURE"},
            use_mesh_modifiers=False, add_leaf_bones=False, bake_anim=False,
            mesh_smooth_type="FACE", axis_forward="-Z", axis_up="Y", path_mode="STRIP", embed_textures=False,
        )
        if "FINISHED" not in result or not fbx.is_file() or not fbx.stat().st_size:
            raise RuntimeError("Native Blender FBX exporter did not produce a file")
        manifest = {"schema_version": 1, "fbx": fbx.name, "mesh_type": mesh_type,
                    "materials": materials, "warnings": bundle_warnings}
        (staging / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        if os.path.lexists(output):
            raise FileExistsError("Destination appeared during export; nothing overwritten")
        staging.rename(output)
    return manifest


def _build_operator():
    import bpy
    from bpy.props import BoolProperty, StringProperty, EnumProperty
    from bpy_extras.io_utils import ExportHelper

    class EXPORT_SCENE_OT_ue_material_bundle(bpy.types.Operator, ExportHelper):
        bl_idname = "export_scene.ue_material_bundle"
        bl_label = "Export Unreal Material Bundle"
        filename_ext = ".uebridge"
        filter_glob: StringProperty(default="*.uebridge", options={"HIDDEN"})
        strict: BoolProperty(name="Reject unsupported shaders", default=True,
                             description="Stop on unsupported shading instead of using a reported fallback")
        bake_procedural: BoolProperty(name="Bake supported procedural channels", default=False,
                                      description="Sample bounded UV0 color and scalar graphs rather than copying their procedural nodes; requires strict mode")
        bake_resolution: EnumProperty(name="Bake resolution", default="64",
                                    items=[(str(n), f"{n} x {n}", "") for n in (32,64,128,256)])

        def execute(self, context):
            try:
                manifest = export_bundle(context, self.filepath, strict=self.strict,
                                         bake_procedural=self.bake_procedural,
                                         bake_resolution=int(self.bake_resolution))
            except (ValueError, OSError, RuntimeError) as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            count = len(manifest["warnings"])
            self.report({"WARNING"} if count else {"INFO"},
                        f"Exported {len(manifest['materials'])} materials. {count} warnings in manifest.json")
            return {"FINISHED"}

    return EXPORT_SCENE_OT_ue_material_bundle


def _menu(self, context):
    self.layout.operator("export_scene.ue_material_bundle", text="Unreal Material Bundle (.uebridge)")


_operator = None


def register():
    import bpy
    global _operator
    _operator = _build_operator()
    bpy.utils.register_class(_operator)
    bpy.types.TOPBAR_MT_file_export.append(_menu)


def unregister():
    import bpy
    global _operator
    bpy.types.TOPBAR_MT_file_export.remove(_menu)
    bpy.utils.unregister_class(_operator)
    _operator = None
