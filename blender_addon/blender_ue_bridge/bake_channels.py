"""Opt-in, bounded native Blender UV0 channel baking.

Only texture-independent UV coordinate graphs from the explicit supported
node set may use the temporary UV proxy. This deliberately does not bake
lighting, complete BSDF shading, geometry-dependent coordinates, deformation,
animation or arbitrary group internals.
"""

import hashlib
import math
import struct
import zlib

from .pbr_export import UnsupportedGraph, _canon_uv, _image_link, _resolve


RESOLUTIONS = (32, 64, 128, 256)
MAX_CHANNELS = 16
_ROLES = {"base_color", "emissive", "roughness", "metallic", "opacity"}
_COLOR = {"base_color", "emissive"}
_NODES = {"TEX_COORD", "UVMAP", "TEX_NOISE", "TEX_IMAGE", "VALTORGB",
          "MATH", "VALUE", "RGB", "REROUTE", "SEPARATE_COLOR", "SEPRGB", "MAPPING", "MIX"}


def _resolution(size):
    if type(size) is not int or size not in RESOLUTIONS:
        raise ValueError("Bake resolution must be 32, 64, 128 or 256 pixels")
    return size


def _key(a):
    return a.as_pointer() if hasattr(a, "as_pointer") else id(a)


def _inspect_source(socket, uv_layers):
    """Prove a static, UV0-only linked channel is in the bake subset.

    Return referenced images for the caller's file/load validation. Unsupported
    node classes, animated groups, implicit Generated coordinates and failed
    interface assumptions reject rather than pretending the proxy is equivalent.
    """
    _canon_uv(uv_layers)
    if len({first for first, _ in uv_layers}) != 1:
        raise UnsupportedGraph("baking requires the same UV0 name on every material owner")
    if not socket.is_linked:
        raise UnsupportedGraph("baking applies only to a linked procedural channel")
    visited, active, images, image_keys = set(), set(), [], set()
    checked_groups, active_groups = set(), set()
    group_node_count = 0

    def validate_group(tree):
        """Inspect every node in a referenced group, not just the used output.

        No arbitrary/custom shader node or animated/recursive tree is passed to
        Cycles by this extension. Nested groups remain independent datablocks;
        only the copied outer material is edited during the actual bake.
        """
        nonlocal group_node_count
        if tree is None or getattr(tree, "animation_data", None):
            raise UnsupportedGraph("unavailable or animated procedural group")
        key = _key(tree)
        if key in active_groups or len(active_groups) >= 16:
            raise UnsupportedGraph("recursive or overly deep procedural group")
        if key in checked_groups:
            return
        active_groups.add(key)
        nodes = tuple(tree.nodes)
        group_node_count += len(nodes)
        if group_node_count > 128:
            raise UnsupportedGraph("procedural group contents exceed the node budget")
        if sum(n.type == "GROUP_OUTPUT" and n.is_active_output for n in nodes) != 1:
            raise UnsupportedGraph("procedural group requires one active output")
        for node in nodes:
            if (node.type not in _NODES | {"GROUP", "GROUP_INPUT", "GROUP_OUTPUT", "FRAME"}
                    or getattr(node, "mute", False)):
                raise UnsupportedGraph("unsupported procedural group node: " + node.type)
            if node.type == "GROUP":
                validate_group(getattr(node, "node_tree", None))
        active_groups.remove(key)
        checked_groups.add(key)

    def source_link(inp, frames):
        return _resolve(inp, frames, source_socket=True, group_guard=validate_group)

    def visit_input(inp, depth, frames=()):
        if not inp.is_linked:
            return
        if depth > 32:
            raise UnsupportedGraph("bake graph is too deep")
        node, output, frames = source_link(inp, frames)
        if node is None:
            # A linked Group Input may resolve to the actual instance's
            # unlinked numeric default. Never treat an opaque object as a
            # constant shader parameter.
            try:
                values = (output,) if isinstance(output, (float, int)) else tuple(output)
                if not 1 <= len(values) <= 4 or any(not math.isfinite(x) for x in values):
                    raise ValueError()
            except (TypeError, ValueError):
                raise UnsupportedGraph("procedural group requires a finite numeric instance default")
            return
        mark = (_key(node), getattr(output, "identifier", output.name), tuple(_key(f) for f in frames))
        if mark in active or len(visited) + len(active) >= 128:
            raise UnsupportedGraph("cyclic or overly large bake graph")
        if mark in visited:
            return
        if node.type not in _NODES or getattr(node, "mute", False):
            raise UnsupportedGraph("unsupported procedural bake node: " + node.type)
        active.add(mark)
        inputs = getattr(node, "inputs", ())
        children = tuple(inputs.values() if hasattr(inputs, "values") else inputs)
        if node.type in ("TEX_COORD", "UVMAP"):
            if output.name != "UV" or getattr(node, "from_instancer", False):
                raise UnsupportedGraph("baking only supports first-layer UV coordinates")
            if node.type == "UVMAP":
                _canon_uv(uv_layers, getattr(node, "uv_map", "") or None)
        elif node.type == "MAPPING":
            # Retain Blender's transform order in Cycles. A plain point transform
            # of UV0 can be sampled on the same proxy; object/instancer vectors
            # and linked transform parameters are outside this bounded subset.
            if getattr(node, "vector_type", None) != "POINT" or output.name != "Vector":
                raise UnsupportedGraph("baking supports only a POINT Mapping Vector output")
            vector = node.inputs.get("Vector")
            v_node, v_output, _ = source_link(vector, frames) if vector is not None and vector.is_linked else (None, None, ())
            if (v_node is None or v_node.type not in ("TEX_COORD", "UVMAP") or v_output.name != "UV"):
                raise UnsupportedGraph("Mapping requires a direct UV0 coordinate link")
            for field in ("Location", "Rotation", "Scale"):
                param = node.inputs.get(field)
                if param is None or param.is_linked:
                    raise UnsupportedGraph("Mapping requires unlinked static transform parameters")
                values = tuple(param.default_value)
                if len(values) != 3 or not all(math.isfinite(v) for v in values):
                    raise UnsupportedGraph("Mapping transform must contain finite XYZ values")
        elif node.type == "MIX":
            # Use Blender's actual color interpolation. The multi-type Mix
            # node exposes duplicate socket names; identify the active RGBA
            # interface exactly and reject any linked inactive alternatives.
            if (getattr(node, "data_type", None) != "RGBA" or getattr(node, "blend_type", None) != "MIX"
                    or getattr(node, "factor_mode", None) != "UNIFORM"
                    or getattr(output, "identifier", None) != "Result_Color"
                    or getattr(output, "type", None) != "RGBA"):
                raise UnsupportedGraph("baking supports only uniform RGBA Mix color interpolation")
            required = {"Factor_Float": "VALUE", "A_Color": "RGBA", "B_Color": "RGBA"}
            selected = {}
            for child in children:
                ident = getattr(child, "identifier", None)
                if ident in required:
                    if ident in selected or getattr(child, "type", None) != required[ident] or not getattr(child, "enabled", False):
                        raise UnsupportedGraph("unsupported RGBA Mix socket interface")
                    selected[ident] = child
                elif child.is_linked:
                    raise UnsupportedGraph("RGBA Mix has linked inactive alternatives")
            if set(selected) != set(required):
                raise UnsupportedGraph("unavailable RGBA Mix socket interface")
            fac = selected["Factor_Float"]
            if fac.is_linked or not math.isfinite(fac.default_value) or not 0 <= fac.default_value <= 1:
                raise UnsupportedGraph("RGBA Mix factor must be an unlinked finite value in [0,1]")
            for name in ("A_Color", "B_Color"):
                arg = selected[name]
                if arg.is_linked:
                    arg_links = tuple(arg.links)
                    if len(arg_links) != 1 or getattr(arg_links[0].from_socket, "type", None) != "RGBA":
                        raise UnsupportedGraph("RGBA Mix requires color inputs; implicit conversion is not admitted")
                else:
                    rgba = tuple(arg.default_value)
                    if len(rgba) != 4 or any(not math.isfinite(v) or not 0 <= v <= 1 for v in rgba):
                        raise UnsupportedGraph("RGBA Mix constants must be finite RGBA in [0,1]")
            children = tuple(selected.values())
        elif node.type == "TEX_NOISE":
            vector = node.inputs.get("Vector")
            if getattr(node, "noise_dimensions", "3D") not in ("2D", "3D") or vector is None or not vector.is_linked:
                raise UnsupportedGraph("Noise requires explicit UV vector input and 2D/3D dimensions")
        elif node.type == "TEX_IMAGE":
            image = getattr(node, "image", None)
            if (image is None or image.source != "FILE" or getattr(image, "is_dirty", False)
                    or node.projection != "FLAT" or node.interpolation != "Linear"
                    or node.extension != "REPEAT"
                    or getattr(image, "alpha_mode", "STRAIGHT") == "PREMUL"):
                raise UnsupportedGraph("bake image requires saved flat linear-filtered repeating straight-alpha file")
            if image.colorspace_settings.name not in ("sRGB", "Non-Color", "Raw", "Linear",
                                                       "Linear Rec.709", "Utility - Raw", "Utility - sRGB - Texture"):
                raise UnsupportedGraph("unsupported bake image color space")
            if _key(image) not in image_keys:
                images.append(image)
                image_keys.add(_key(image))
        elif node.type in ("SEPARATE_COLOR", "SEPRGB") and getattr(node, "mode", "RGB") != "RGB":
            raise UnsupportedGraph("only RGB component separation is supported in baking")
        # Traversing every linked input is intentionally conservative, including
        # linked but inactive alternatives exposed by a shader node.
        for child in children:
            visit_input(child, depth + 1, frames)
        active.remove(mark)
        visited.add(mark)

    visit_input(socket, 0)
    return tuple(images), bool(checked_groups)


def validate_source(socket, uv_layers):
    """Return validated source image references; never evaluate shader nodes."""
    return _inspect_source(socket, uv_layers)[0]


def _repeat_scalar(socket, role, uv_layers, validated_images, grouped=False):
    """Conservatively prove a direct image-to-luminance map is UV0-periodic.

    Reuse strict direct color-image admission (including identity Mapping,
    first-layer UV semantics and REPEAT filtering), as well as the independent
    procedural source guard. Do not infer periodicity from arbitrary UV math,
    groups, noise, color mixes or transformed coordinates. Cycles evaluates
    Blender's implicit color-to-float conversion in scene-linear space.
    """
    if grouped or role not in ("roughness", "metallic"):
        return False
    try:
        image, component, _space = _image_link(socket, "base_color", uv_layers)
        return (component == "rgb" and len(validated_images) == 1
                and _key(validated_images[0]) == _key(image))
    except (UnsupportedGraph, AttributeError, TypeError, ValueError, RuntimeError):
        return False


def can_repeat_scalar(socket, role, uv_layers):
    """Return false unless both the bake source and periodicity are proven."""
    try:
        refs, grouped = _inspect_source(socket, uv_layers)
        return _repeat_scalar(socket, role, uv_layers, refs, grouped)
    except (UnsupportedGraph, AttributeError, TypeError, ValueError, RuntimeError):
        return False


def validate_mesh_domain(meshes, repeat=False):
    """Only a proven period-one channel may use UV0 outside the unit square."""
    if not meshes:
        raise UnsupportedGraph("bake has no source mesh owners")
    for mesh_obj in meshes:
        layers = mesh_obj.data.uv_layers
        if not len(layers) or not len(layers[0].data):
            raise UnsupportedGraph("baking requires UV0 coordinates")
        if any(not math.isfinite(x) or (not repeat and (x < 0.0 or x > 1.0))
               for loop in layers[0].data for x in loop.uv[:2]):
            raise UnsupportedGraph("repeating bake requires finite source UV0s"
                                   if repeat else "baking requires all source UV0s in the [0,1] square")


def validate_bake_request(socket, role, uv_layers, meshes):
    """Shared read-only export/preflight admission; return the wrap policy.

    The caller still needs to confirm external-file availability and the
    actual Cycles result. This guard never loads or evaluates a source file.
    """
    if role not in _ROLES:
        raise UnsupportedGraph("unsupported bake role " + role)
    refs, grouped = _inspect_source(socket, uv_layers)
    repeat = _repeat_scalar(socket, role, uv_layers, refs, grouped)
    validate_mesh_domain(meshes, repeat=repeat)
    return repeat


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)


def _srgb(value):
    return 12.92 * value if value <= .0031308 else 1.055 * value ** (1 / 2.4) - .055


def encode_png(data, size, color):
    """Encode bottom-up, linear RGBA float bake pixels to PNG bytes.

    Color is stored using the explicit sRGB transfer function, scalar maps
    linearly. Reject incomplete coverage, HDR/out-of-range or invalid results.
    """
    _resolution(size)
    if len(data) != size * size * 4:
        raise UnsupportedGraph("bake returned an unexpected pixel count")
    rows = []
    for y in reversed(range(size)):
        row = bytearray()
        for x in range(size):
            i = 4 * (y * size + x)
            rgb = data[i:i + 3]
            a = data[i + 3]
            if not math.isfinite(a) or a < .99 or any(not math.isfinite(v) or v < 0 or v > 1 for v in rgb):
                raise UnsupportedGraph("bake output contains uncovered, nonfinite or out-of-range pixels")
            if not color and max(rgb) - min(rgb) > 1e-6:
                raise UnsupportedGraph("scalar bake did not return neutral grayscale")
            row.extend(round((_srgb(v) if color else v) * 255) for v in rgb)
            row.append(255)
        rows.append(b"\0" + row)
    data = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
    if color:
        data += _chunk(b"sRGB", b"\0")
    return data + _chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + _chunk(b"IEND", b"")


class ChannelBaker:
    """One bounded bake budget for a bundle. No source datablocks are modified."""
    def __init__(self, context, staging, resolution):
        self.context = context
        self.staging = staging
        self.resolution = _resolution(resolution)
        self.count = 0

    can_repeat_scalar = staticmethod(can_repeat_scalar)

    def __call__(self, material, socket, role, uv_layers):
        if role not in _ROLES:
            raise UnsupportedGraph("unsupported bake role " + role)
        if self.count >= MAX_CHANNELS:
            raise UnsupportedGraph("bundle exceeds the 16-channel bake budget")
        self.count += 1
        images, grouped = _inspect_source(socket, uv_layers)
        repeat = _repeat_scalar(socket, role, uv_layers, images, grouped)
        pixels = self._bake(material, socket, role, uv_layers[0][0], images)
        color = role in _COLOR
        data = encode_png(pixels, self.resolution, color)
        dest = self.staging / "textures" / (hashlib.sha256(data).hexdigest() + ".png")
        dest.parent.mkdir(exist_ok=True)
        if not dest.exists():
            dest.write_bytes(data)
        return {"path": dest.relative_to(self.staging).as_posix(),
                "channel": "rgb" if color else "r",
                "color_space": "sRGB" if color else "Linear", "addressing": "wrap" if repeat else "clamp"}

    def _bake(self, material, socket, role, uv_name, images):
        import bpy
        from pathlib import Path

        # Missing textures must be detected before Cycles can substitute pink.
        for image in images:
            source = getattr(image, "packed_file", None)
            if source is None and not Path(bpy.path.abspath(image.filepath, library=image.library)).is_file():
                raise UnsupportedGraph("missing source image: " + image.name)
            if not image.size[0] or not image.size[1]:
                raise UnsupportedGraph("unreadable source image: " + image.name)
        scene = mesh = obj = mat = target_image = None
        try:
            scene = bpy.data.scenes.new("UEBridgeTemporaryBakeScene")
            scene.render.engine = "CYCLES"
            scene.cycles.device = "CPU"
            scene.cycles.samples = 1
            scene.cycles.seed = 1
            scene.cycles.use_adaptive_sampling = False
            scene.render.threads_mode = "FIXED"
            scene.render.threads = 2
            layer = scene.view_layers[0]
            # UV-only channel semantics let an isolated [0,1] proxy represent
            # the complete sampling domain without editing a character mesh
            # or rendering its rig. No position/normal-dependent graph allowed.
            mesh = bpy.data.meshes.new("UEBridgeTemporaryUVProxy")
            mesh.from_pydata([(-1,-1,0), (1,-1,0), (1,1,0), (-1,1,0)], [], [(0,1,2,3)])
            mesh.update()
            uv = mesh.uv_layers.new(name=uv_name)
            uv.active_render = True
            for loop, value in zip(uv.data, ((0,0),(1,0),(1,1),(0,1))):
                loop.uv = value
            obj = bpy.data.objects.new("UEBridgeTemporaryBakeObject", mesh)
            scene.collection.objects.link(obj)
            mat = material.copy()
            mesh.materials.append(mat)
            tree = mat.node_tree
            nodes, links = tree.nodes, tree.links
            shader = nodes.get(socket.node.name)
            if shader is None:
                raise UnsupportedGraph("cannot locate material channel in copied tree")
            candidates = [value for value in shader.inputs if value.identifier == socket.identifier]
            if len(candidates) != 1 or not candidates[0].is_linked:
                raise UnsupportedGraph("cannot resolve copied channel by socket identifier")
            source = candidates[0].links[0].from_socket
            out = next(n for n in nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output)
            emission = nodes.new("ShaderNodeEmission")
            if role not in _COLOR:
                # Preserve Blender's implicit color→float conversion before
                # emitting it. Direct Color→Emission would encode RGB instead.
                scalar = nodes.new("ShaderNodeMath")
                scalar.operation = "MULTIPLY"
                scalar.inputs[1].default_value = 1.0
                links.new(source, scalar.inputs[0])
                source = scalar.outputs[0]
            links.new(source, emission.inputs["Color"])
            links.new(emission.outputs["Emission"], out.inputs["Surface"])
            image_node = nodes.new("ShaderNodeTexImage")
            target_image = bpy.data.images.new("UEBridgeTemporaryBakeImage", width=self.resolution,
                                               height=self.resolution, alpha=True, float_buffer=True, is_data=True)
            target_image.colorspace_settings.name = "Non-Color"
            image_node.image = target_image
            for node in nodes:
                node.select = False
            image_node.select = True
            nodes.active = image_node
            layer.update()
            obj.select_set(True, view_layer=layer)
            layer.objects.active = obj
            with self.context.temp_override(scene=scene, view_layer=layer, object=obj,
                                            active_object=obj, selected_objects=[obj],
                                            selected_editable_objects=[obj]):
                result = bpy.ops.object.bake(type="EMIT", use_selected_to_active=False, margin=0, use_clear=True)
            if "FINISHED" not in result:
                raise UnsupportedGraph("native Cycles channel bake failed")
            return list(target_image.pixels)
        except (RuntimeError, AttributeError, ValueError, StopIteration) as exc:
            if isinstance(exc, UnsupportedGraph):
                raise
            raise UnsupportedGraph("native Cycles channel bake unavailable: " + str(exc)) from exc
        finally:
            if obj is not None:
                bpy.data.objects.remove(obj, do_unlink=True)
            if mesh is not None:
                bpy.data.meshes.remove(mesh)
            if mat is not None:
                bpy.data.materials.remove(mat)
            if target_image is not None:
                bpy.data.images.remove(target_image)
            if scene is not None:
                bpy.data.scenes.remove(scene)
