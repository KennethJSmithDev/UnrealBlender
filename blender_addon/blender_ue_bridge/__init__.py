"""Blender → Unreal Material Bridge, Blender add-on.

Native Blender FBX transports meshes, weights and rig data. Our sidecar stores
the supported Principled BSDF surface and exact, relocatable texture payloads.
"""

bl_info = {
    "name": "Blender to Unreal Material Bridge",
    "author": "Blender UE Bridge contributors",
    "version": (0, 5, 0),
    "blender": (4, 2, 0),
    "location": "File > Export > Unreal Material Bundle (.uebridge)",
    "description": "Export selected FBX and a portable Principled PBR material bundle",
    "category": "Import-Export",
}

import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import zlib

from .pbr_export import UnsupportedGraph, analyse_material


_MAX_GRAY_BYTES = 256 * 1024 * 1024  # One decoded 4096x4096 RGBA float32.


def _png_grayscale_source(image, encoded_path):
    """Prove grayscale type on the exact *staged* PNG payload, not its suffix.

    PNG color types 0/4 encode one grayscale sample (+ optional alpha).
    The IHDR identity, CRC, dimensions and legal bit depth are checked. This
    is a representation proof, not a replacement for the target's PNG decoder.
    Only clean linear file images with ordinary alpha interpretation qualify.
    """
    if (encoded_path is None or getattr(image, "source", None) != "FILE"
            or getattr(image, "is_dirty", True)
            or getattr(image, "alpha_mode", None) not in ("STRAIGHT", "NONE")
            or getattr(getattr(image, "colorspace_settings", None), "name", None)
                 not in ("Non-Color", "Raw", "Utility - Raw", "Linear", "Linear Rec.709")):
        return False
    try:
        with Path(encoded_path).open("rb") as f:
            header = f.read(33)
        if (len(header) != 33 or header[:8] != b"\x89PNG\r\n\x1a\n"
                or header[8:16] != b"\0\0\0\x0dIHDR"
                or zlib.crc32(header[12:29]) & 0xffffffff != struct.unpack(">I", header[29:33])[0]):
            return False
        w, h, depth, mode, compression, filtering, interlace = struct.unpack(">IIBBBBB", header[16:29])
        permitted_depths = {0: (1, 2, 4, 8, 16), 4: (8, 16)}
        return (w > 0 and h > 0 and (w, h) == tuple(image.size)
                and depth in permitted_depths.get(mode, ())
                and compression == 0 and filtering == 0 and interlace in (0, 1))
    except (OSError, ValueError, TypeError, AttributeError, struct.error):
        return False


def _prove_grayscale(image, encoded_path=None):
    """Exact grayscale proof: encoded grayscale PNG or all decoded RGB equal.

    Blender's pixels[start:end] may repeatedly materialize a large native
    buffer, making even bounded slices expensive. Use one native foreach_get
    into a bounded stdlib float32 buffer then compare its cheap chunks.
    If proof is unavailable the safe path remains explicit channel separation.
    """
    if getattr(image, "is_dirty", False):
        return False
    if _png_grayscale_source(image, encoded_path):
        return True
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
        if n * 4 > _MAX_GRAY_BYTES:
            return False
        # Blender's decoded pixel collection exposes a native bulk reader;
        # tests/ordinary Python sequences already support cheap direct slices.
        if callable(getattr(pixels, "foreach_get", None)):
            from array import array
            pixels_buffer = array("f", [0.0]) * n
            if pixels_buffer.itemsize != 4:
                return False
            pixels.foreach_get(pixels_buffer)
            pixels = pixels_buffer
        stride = channels * 32768
        for start in range(0, n, stride):
            values = pixels[start:min(start + stride, n)]
            red = values[0::channels]
            if red != values[1::channels] or red != values[2::channels]:
                return False
        return True
    except (AttributeError, TypeError, ValueError, OverflowError, RuntimeError, MemoryError):
        return False


def _image_source(image, bpy):
    """Open the exact existing image source; callers perform no source writes."""
    if getattr(image, "is_dirty", False):
        raise UnsupportedGraph("image has unsaved pixel changes; save it first")
    packed = getattr(image, "packed_file", None)
    if packed is not None:
        import io
        return io.BytesIO(packed.data)
    raw = getattr(image, "filepath", "")
    if not raw:
        raise UnsupportedGraph("image has no saved or packed source")
    src = Path(bpy.path.abspath(raw, library=getattr(image, "library", None)))
    if not src.is_file():
        raise UnsupportedGraph("image source not found: " + image.name)
    return src.open("rb")


def _image_header(source, image):
    """Check the same payload signature during dry-run admission and export."""
    header = source.read(32)
    ext = ".png" if header.startswith(b"\x89PNG\r\n\x1a\n") else (
        ".jpg" if header.startswith(b"\xff\xd8\xff") else None)
    if ext is None:
        raise UnsupportedGraph("only PNG/JPEG images are supported; convert " + image.name)
    return ext, header


def _write_image(image, staging, bpy):
    """Export supported image payloads without leaking source paths."""
    source = _image_source(image, bpy)
    temp = None
    try:
        root = staging / "textures"
        root.mkdir(exist_ok=True)
        sha = hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=root, prefix="writing-", delete=False) as f:
            temp = Path(f.name)
            ext, header = _image_header(source, image)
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


def _selection_contract(context):
    """Shared strict preflight/export selection admission."""
    if context.mode != "OBJECT":
        raise ValueError("Switch to Object Mode before exporting")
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
    return objects, meshes, armatures, mesh_type


def _material_owners(meshes):
    """Shared exact material slot and first UV owner checks."""
    # Verify the same first UV layer convention for all owners of each material.
    owners = {}
    owner_meshes = {}
    mats = {}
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
    return mats, owners, owner_meshes


def _apply_surface_profile(record, profile):
    """Artist-selected target policy. Never infer a mask from fractional alpha."""
    import math
    if not isinstance(profile, dict):
        raise ValueError("Surface profile must be an object")
    mode = profile.get("blend_mode")
    fields = {"blend_mode", "two_sided"} | ({"opacity_mask_clip"} if mode == "masked" else set())
    if mode not in ("opaque", "masked", "translucent") or set(profile) != fields or type(profile.get("two_sided")) is not bool:
        raise ValueError("Invalid explicit surface profile")
    alpha = "opacity" in record["textures"] or record["opacity"] < 1.0
    if (mode == "opaque" and alpha) or (mode in ("masked", "translucent") and not alpha):
        raise ValueError("Surface profile conflicts with admitted alpha input")
    if mode == "masked":
        clip = profile["opacity_mask_clip"]
        if type(clip) not in (int, float) or not math.isfinite(clip) or not 0 < clip < 1:
            raise ValueError("Mask cutoff must be finite and strictly between 0 and 1")
    record["surface_profile"] = dict(profile)


def export_bundle(context, output_dir, strict=True, bake_procedural=False, bake_resolution=64,
                  export_animation=False, export_morphs=False, scene_metadata=False,
                  surface_profiles=None):
    """Export into a *new* directory. Returns a manifest dict on success.

    For scripts: import blender_ue_bridge; export_bundle(bpy.context, new_dir).
    Select every desired mesh and any controlling armature before export.
    Opt in to bounded UV0 channel snapshots with bake_procedural=True.
    Character animation/morphs are explicit opt-ins for one selected skeletal
    mesh and its armature. Scene metadata is a source-space snapshot only.
    surface_profiles maps exact material names to explicit target blend/culling policies.
    """
    import bpy
    from .bake_channels import ChannelBaker, validate_bake_request
    if bake_procedural and not strict:
        raise ValueError("Procedural baking requires strict validation")
    if bpy.app.version[:2] < (4, 2):
        raise ValueError("Blender 4.2 or newer required")
    objects, meshes, armatures, mesh_type = _selection_contract(context)
    output = Path(output_dir).expanduser().absolute()
    if os.path.lexists(output):
        raise FileExistsError("Choose a new bundle name; existing bundles are never overwritten")
    if not output.parent.is_dir():
        raise ValueError("Choose an existing parent directory")
    character = scene_info = None
    if export_animation or export_morphs:
        from .character_transfer import character_record
        character = character_record(context.scene, meshes, armatures, export_animation, export_morphs)
    if scene_metadata:
        from .character_transfer import scene_record
        scene_info = scene_record(context.scene, objects)
    mats, owners, owner_meshes = _material_owners(meshes)
    surface_profiles = {} if surface_profiles is None else surface_profiles
    if not isinstance(surface_profiles, dict) or not set(surface_profiles) <= {m.name for m in mats.values()}:
        raise ValueError("Surface profiles must reference exact selected material names")
    if surface_profiles and not strict:
        raise ValueError("Explicit surface profiles require strict material admission")
    bundle_warnings = []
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
                # Compare the exact retained bytes, avoiding a source/path
                # mismatch if the underlying file changes during export.
                path = staging / save_image(image)
                gray_cache[key] = _prove_grayscale(image, path)
            return gray_cache[key]

        materials = []
        baker = ChannelBaker(context, staging, bake_resolution) if bake_procedural else None

        def bake_texture(material, socket, role, uv_layers):
            key = material.name.casefold()
            validate_bake_request(socket, role, uv_layers, owner_meshes[key])
            return baker(material, socket, role, uv_layers)

        if baker:
            bake_texture.resolution = baker.resolution

        for key in sorted(mats):
            entry, notes = analyse_material(mats[key], owners[key], save_image, strict=strict,
                                            grayscale_proof=grayscale_proof,
                                            bake_texture=bake_texture if baker else None)
            if entry["name"] in surface_profiles:
                _apply_surface_profile(entry, surface_profiles[entry["name"]])
                notes.append(entry["name"] + ": explicit target surface profile; source renderer equivalence is not asserted")
            materials.append(entry)
            bundle_warnings.extend(notes)
        # A grayscale candidate can be staged before its proof fails, and a
        # non-strict material or opt-in bake may then choose another texture.
        # Keep only referenced payloads in this newly created temporary tree.
        referenced = {desc["path"] for mat in materials for desc in mat["textures"].values()}
        texture_dir = staging / "textures"
        if texture_dir.is_dir():
            for candidate in texture_dir.iterdir():
                if candidate.is_file() and candidate.relative_to(staging).as_posix() not in referenced:
                    candidate.unlink()
        fbx = staging / "scene.fbx"
        fbx_options = dict(filepath=str(fbx), use_selection=True, object_types={"MESH", "ARMATURE"},
                           use_mesh_modifiers=False, add_leaf_bones=False, bake_anim=bool(export_animation),
                           mesh_smooth_type="FACE", axis_forward="-Z", axis_up="Y", path_mode="STRIP",
                           embed_textures=False)
        if export_animation:
            clip = character["animation"]
            scene = context.scene
            original = (scene.frame_start, scene.frame_end, scene.frame_current, scene.frame_subframe)
            def frame_span(start, end):
                scene.frame_start = min(scene.frame_start, start)
                scene.frame_end = max(scene.frame_end, end)
                scene.frame_start, scene.frame_end = start, end
            try:
                frame_span(clip["frame_start"], clip["frame_end"])
                fbx_options.update(bake_anim_use_all_bones=True, bake_anim_use_nla_strips=False,
                                   bake_anim_use_all_actions=False, bake_anim_force_startend_keying=True,
                                   bake_anim_step=1.0, bake_anim_simplify_factor=0.0,
                                   use_armature_deform_only=False)
                result = bpy.ops.export_scene.fbx(**fbx_options)
            finally:
                frame_span(original[0], original[1])
                scene.frame_set(original[2], subframe=original[3])
        else:
            result = bpy.ops.export_scene.fbx(**fbx_options)
        if "FINISHED" not in result or not fbx.is_file() or not fbx.stat().st_size:
            raise RuntimeError("Native Blender FBX exporter did not produce a file")
        manifest = {"schema_version": 1, "fbx": fbx.name, "mesh_type": mesh_type,
                    "materials": materials, "warnings": bundle_warnings}
        if character is not None:
            manifest["character"] = character
        if scene_info is not None:
            manifest["scene"] = scene_info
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
        export_animation: BoolProperty(name="Export active bone animation", default=False,
                                      description="Transfer one active armature Action; supported same-armature constraints sampled within a bounded clip, no NLA or drivers")
        export_morphs: BoolProperty(name="Transfer relative morph targets", default=False,
                                    description="Declare neutral, Basis-relative, unanimated shape targets for one skeletal mesh")
        scene_metadata: BoolProperty(name="Record source scene metadata", default=False,
                                     description="Record Blender source units, frame rate and selected object world transforms; not reconstruction")

        def execute(self, context):
            try:
                manifest = export_bundle(context, self.filepath, strict=self.strict,
                                         bake_procedural=self.bake_procedural,
                                         bake_resolution=int(self.bake_resolution),
                                         export_animation=self.export_animation, export_morphs=self.export_morphs,
                                         scene_metadata=self.scene_metadata)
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
    try:
        from . import preflight
        preflight.register()
    except Exception:
        bpy.types.TOPBAR_MT_file_export.remove(_menu)
        bpy.utils.unregister_class(_operator)
        _operator = None
        raise


def unregister():
    import bpy
    global _operator
    from . import preflight
    preflight.unregister()
    bpy.types.TOPBAR_MT_file_export.remove(_menu)
    bpy.utils.unregister_class(_operator)
    _operator = None
