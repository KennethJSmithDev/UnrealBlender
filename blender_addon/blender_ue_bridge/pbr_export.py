"""Bounded, read-only Principled BSDF graph analysis for bundle schema 1.

No Blender modules or scene operators are required here. Unsupported shading is
never presented as equivalent. Strict rejects; non-strict records approximations.
"""

import math


class UnsupportedGraph(ValueError):
    """A Blender shading operation cannot be represented by bundle schema 1."""


def _finite(x, low=0.0, high=None):
    f = float(x)
    if not math.isfinite(f) or f < low or (high is not None and f > high):
        raise UnsupportedGraph("a numeric parameter falls outside the supported range")
    return f


def _socket(node, *names):
    for name in names:
        s = node.inputs.get(name)
        if s is not None:
            return s
    raise UnsupportedGraph("input not exposed by this Blender version: " + names[0])


def _key(obj):
    return obj.as_pointer() if hasattr(obj, "as_pointer") else id(obj)


def _boundary_socket(collection, original):
    identifier = getattr(original, "identifier", None)
    if not identifier:
        raise UnsupportedGraph("group socket lacks a stable interface identifier")
    values = collection.values() if hasattr(collection, "values") else collection
    candidates = [s for s in values if getattr(s, "identifier", None) == identifier]
    if len(candidates) != 1:
        raise UnsupportedGraph("ambiguous or missing group interface socket")
    return candidates[0]


def _same_type(a, b):
    # Disallow typed coercions hidden inside a group: Blender may perform RGB
    # to luminance, scalar to vector etc. before reaching the outer graph.
    at, bt = getattr(a, "type", None), getattr(b, "type", None)
    if at and bt and at != bt:
        raise UnsupportedGraph("implicit socket conversion inside group requires baking")


def _resolve(socket, frames=(), *, source_socket=False, group_guard=None):
    """Follow an input through pass-through reroutes and group interfaces.

    Return (source node or None, output name or constant value, group frames).
    Group input defaults belong to the actual instance, not the shared group
    definition. We never flatten, edit, execute or evaluate arbitrary nodes.
    The bake guard can request the actual source socket rather than its name
    (Mix exposes duplicate names), with an additional static-group validator.
    """
    seen = set()
    while True:
        mark = (_key(socket), tuple(_key(node) for node in frames))
        if mark in seen or len(seen) >= 128 or len(frames) > 16:
            raise UnsupportedGraph("cyclic or overly deep group/reroute")
        seen.add(mark)
        if not socket.is_linked:
            return None, getattr(socket, "default_value", None), frames
        links = tuple(socket.links)
        if len(links) != 1 or not getattr(links[0], "is_valid", True) or getattr(links[0], "is_muted", False):
            raise UnsupportedGraph("expected one active valid link")
        node = links[0].from_node
        out = links[0].from_socket
        if getattr(node, "mute", False):
            raise UnsupportedGraph("muted nodes require baking")
        if node.type == "REROUTE":
            socket = node.inputs[0]
            if not socket.is_linked:
                raise UnsupportedGraph("disconnected reroute")
        elif node.type == "GROUP":
            _same_type(socket, out)
            tree = getattr(node, "node_tree", None)
            if tree is None or getattr(tree, "animation_data", None):
                raise UnsupportedGraph("unavailable or animated group requires baking")
            if any(_key(tree) == _key(parent.node_tree) for parent in frames):
                raise UnsupportedGraph("recursive shader group")
            if group_guard is not None:
                group_guard(tree)
            outputs = [n for n in tree.nodes if n.type == "GROUP_OUTPUT" and n.is_active_output]
            if len(outputs) != 1:
                raise UnsupportedGraph("requires exactly one active group output")
            socket = _boundary_socket(outputs[0].inputs, out)
            _same_type(socket, out)
            frames += (node,)
        elif node.type == "GROUP_INPUT":
            if not frames:
                raise UnsupportedGraph("group input without its actual instance")
            _same_type(socket, out)
            socket = _boundary_socket(frames[-1].inputs, out)
            _same_type(socket, out)
            frames = frames[:-1]
        else:
            if getattr(getattr(socket, "node", None), "type", "") in ("GROUP_OUTPUT", "GROUP"):
                _same_type(socket, out)
            if source_socket:
                return node, out, frames
            if node.type in ("VALUE", "RGB"):
                _same_type(socket, out)
                return None, out.default_value, frames
            return node, out.name, frames


def _linked(socket, frames=()):
    node, output, source_frames = _resolve(socket, frames)
    if node is None:
        raise UnsupportedGraph("expected a linked node")
    return node, output, source_frames


def _canon_uv(uv_layers, named=None):
    if not uv_layers or any(
        not first or (named or active) != first for first, active in uv_layers
    ):
        raise UnsupportedGraph("texture must use the first exported UV layer on every mesh")


def _image_link(socket, role, uv_layers, grayscale_proof=None, frames=()):
    node, output, frames = _linked(socket, frames)
    swizzle = None
    if role == "normal":
        if node.type != "NORMAL_MAP" or output != "Normal" or node.space != "TANGENT":
            raise UnsupportedGraph("requires a tangent-space Normal Map node")
        strength_node, strength, _ = _resolve(_socket(node, "Strength"), frames)
        if strength_node is not None or abs(float(strength) - 1.0) > 1e-6:
            raise UnsupportedGraph("non-unit normal strength requires baking")
        _canon_uv(uv_layers, getattr(node, "uv_map", "") or None)
        node, output, frames = _linked(_socket(node, "Color"), frames)
    if node.type in ("SEPARATE_COLOR", "SEPRGB"):
        if role not in ("roughness", "metallic", "opacity"):
            raise UnsupportedGraph("color-channel splitting is only supported for scalar maps")
        if getattr(node, "mode", "RGB") != "RGB":
            raise UnsupportedGraph("only RGB component separation is supported")
        swizzle = {"Red": "r", "Green": "g", "Blue": "b", "R": "r", "G": "g", "B": "b"}.get(output)
        if not swizzle:
            raise UnsupportedGraph("unsupported split component")
        node, output, frames = _linked(_socket(node, "Color", "Image"), frames)
        if output != "Color":
            raise UnsupportedGraph("RGB separation requires the image Color output")
    if node.type != "TEX_IMAGE" or node.image is None:
        raise UnsupportedGraph("requires a direct Image Texture; bake the graph or supply a texture")
    if node.projection != "FLAT" or node.extension != "REPEAT" or node.interpolation != "Linear":
        raise UnsupportedGraph("only flat, repeating, linearly filtered image textures are supported")
    if node.image.source != "FILE":
        raise UnsupportedGraph("UDIMs, sequences, movies and unsaved/generated images are not exported")
    v = _socket(node, "Vector")
    named = None
    if v.is_linked:
        coords, uv_out, coord_frames = _linked(v, frames)
        if coords.type == "MAPPING":
            # An exact, static POINT identity does not transform texture UVs.
            # This retains the original image sampling and tangent basis; do
            # not approximate near-identity or evaluate any linked parameters.
            if getattr(coords, "vector_type", None) != "POINT" or uv_out != "Vector":
                raise UnsupportedGraph("only exact identity POINT Mapping can preserve native UV sampling")
            for name, identity in (("Location", (0., 0., 0.)), ("Rotation", (0., 0., 0.)),
                                   ("Scale", (1., 1., 1.))):
                param = _socket(coords, name)
                if param.is_linked or tuple(param.default_value) != identity:
                    raise UnsupportedGraph("non-identity or linked Mapping parameters require baking")
            vector = _socket(coords, "Vector")
            if not vector.is_linked:
                raise UnsupportedGraph("identity Mapping requires an explicit UV coordinate link")
            coords, uv_out, _ = _linked(vector, coord_frames)
        if coords.type == "UVMAP" and uv_out == "UV" and not getattr(coords, "from_instancer", False):
            named = coords.uv_map or None
        elif coords.type != "TEX_COORD" or uv_out != "UV" or getattr(coords, "from_instancer", False):
            raise UnsupportedGraph("mapped, generated or transformed coordinates require baking")
    _canon_uv(uv_layers, named)
    mode = node.image.colorspace_settings.name
    if mode in ("sRGB", "Utility - sRGB - Texture"):
        space = "sRGB"
    elif mode in ("Non-Color", "Raw", "Linear", "Linear Rec.709", "Utility - Raw"):
        space = "Linear"
    else:
        raise UnsupportedGraph("unsupported input color space: " + mode)
    if getattr(node.image, "alpha_mode", "STRAIGHT") == "PREMUL":
        raise UnsupportedGraph("premultiplied alpha requires conversion to straight alpha")
    if output not in ("Alpha", "Color"):
        raise UnsupportedGraph("only Color and Alpha image outputs are supported")
    if role in ("normal", "emissive", "base_color"):
        if output != "Color":
            raise UnsupportedGraph("color or normal property requires image RGB")
        component = "rgb"
    elif swizzle:
        component = swizzle
    elif output == "Alpha":
        component = "a"
    elif grayscale_proof is not None and grayscale_proof(node.image):
        # With identical R, G and B the luminance equals that component.
        component = "r"
    else:
        raise UnsupportedGraph("image Color to scalar is luminance, not R: use a verified grayscale map, Separate Color (R/G/B), or image Alpha")
    if role == "normal" and space != "Linear":
        raise UnsupportedGraph("normal maps require a non-color/linear image")
    if role in ("roughness", "metallic", "opacity") and space != "Linear" and component != "a":
        raise UnsupportedGraph("packed scalar maps require a non-color/linear image")
    return node.image, component, ("Linear" if component == "a" else space)


def analyse_material(material, uv_layers, save_image, strict=True, grayscale_proof=None,
                     bake_texture=None):
    """Return (manifest material, warning strings); save_image returns bundle path."""
    warnings = []
    name = material.name
    if not name:
        raise UnsupportedGraph("empty material name")

    def report(msg):
        if strict:
            raise UnsupportedGraph(name + ": " + msg.split("; using ", 1)[0])
        warnings.append(name + ": " + msg)

    record = dict(name=name, base_color=[0.8, 0.8, 0.8, 1.0], metallic=0.0,
                  roughness=0.5, emissive_color=[0.0, 0.0, 0.0],
                  emissive_strength=0.0, opacity=1.0, textures={})
    tree = getattr(material, "node_tree", None)
    if tree is None:
        report("no Principled BSDF node tree; using viewport material values")
        record.update(base_color=[_finite(v, high=1) for v in material.diffuse_color],
                      roughness=_finite(material.roughness, high=1), metallic=_finite(material.metallic, high=1))
        return record, warnings
    if getattr(tree, "animation_data", None) or getattr(material, "animation_data", None):
        report("animated material parameters are not represented; snapshot only")
    outs = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output]
    # Do not select a renderer-specific graph on the artist's behalf.
    if len(outs) != 1 or getattr(outs[0], "target", "ALL") != "ALL":
        report("requires one active all-renderers Material Output; using neutral fallback")
        return record, warnings
    out = outs[0]
    for opt in ("Displacement", "Volume", "Thickness"):
        s = out.inputs.get(opt)
        if s is not None and s.is_linked:
            report("linked " + opt + " is not transferred")
    try:
        shader, shader_out, frames = _linked(_socket(out, "Surface"))
        if shader.type != "BSDF_PRINCIPLED" or shader_out != "BSDF":
            raise UnsupportedGraph("surface must resolve to Principled BSDF without shader mixing")
    except UnsupportedGraph as exc:
        report(str(exc) + "; using neutral fallback")
        return record, warnings

    # Validate unsupported BSDF parameters before spending time in an optional
    # bake. Keep the baseline path's original diagnostic ordering unchanged.
    def constant_default(socket, predicate):
        if socket is None:
            return True
        try:
            linked_node, value, _ = _resolve(socket, frames)
            return linked_node is None and predicate(value)
        except (UnsupportedGraph, TypeError, ValueError, AttributeError):
            return False

    def check_advanced():
        for key in ("Transmission Weight", "Subsurface Weight", "Coat Weight", "Sheen Weight",
                    "Anisotropic IOR Level", "Thin Film Thickness", "Diffuse Roughness"):
            if not constant_default(shader.inputs.get(key), lambda v: abs(float(v)) <= 1e-6):
                report(key + " is not transferred")
        # Stock Unreal's Default Lit dielectric Specular maps 0..1 to
        # normal-incidence reflectance F0=0..0.08. Blender's white-tint
        # single-lobe dielectric uses F0=((ior-1)/(ior+1))^2 * (2*level).
        # This bounded field preserves the native constant, not linked,
        # tinted, multi-lobe or arbitrary-IOR shader behavior.
        try:
            def unlinked(key, default):
                socket = shader.inputs.get(key)
                if socket is None:
                    return default
                if socket.is_linked:
                    raise UnsupportedGraph("linked " + key + " is not transferred")
                return socket.default_value

            raw_ior = _finite(unlinked("IOR", 1.5))
            ior = next((x for x in (1.45, 1.5) if abs(raw_ior - x) <= 1e-6), None)
            if ior is None:
                raise UnsupportedGraph("IOR must be 1.45 or 1.5 for bounded dielectric specular")
            level = _finite(unlinked("Specular IOR Level", 0.5), high=1.0)
            tint = unlinked("Specular Tint", (1., 1., 1., 1.))
            if len(tint) < 3 or any(not math.isfinite(c) or abs(c - 1.0) > 1e-5 for c in tint[:3]):
                raise UnsupportedGraph("non-white Specular Tint is not transferred")
            # Algebraically F0/.08; evaluating the exact discrete factors
            # avoids a floating-point overshoot at the legal 1.5/1 endpoint.
            mapped = level if ior == 1.5 else (2025.0 / 2401.0) * level
            if mapped < 0.0 or mapped > 1.0:
                raise UnsupportedGraph("dielectric specular is outside Unreal's supported range")
            if ior != 1.5 or level != 0.5:
                record["dielectric_specular"] = {"ior": ior, "level": level}
        except (UnsupportedGraph, ValueError, TypeError, AttributeError) as exc:
            report(str(exc) + "; using default dielectric specular")

    if bake_texture is not None:
        if not strict:
            raise ValueError("Procedural bake mode requires strict validation")
        check_advanced()
    for field, srcs, dims in (
        ("base_color", ("Base Color",), 4), ("metallic", ("Metallic",), 0),
        ("roughness", ("Roughness",), 0), ("opacity", ("Alpha",), 0),
        ("emissive_color", ("Emission Color", "Emission"), 3),
        ("emissive_strength", ("Emission Strength",), 0), ("normal", ("Normal",), -1)
    ):
        role = "emissive" if field == "emissive_color" else field
        try:
            inp = _socket(shader, *srcs)
            source_node, value, _ = _resolve(inp, frames)
            if source_node is not None:
                if field == "emissive_strength":
                    raise UnsupportedGraph("only constant emission strength is supported")
                try:
                    img, component, color_space = _image_link(inp, role, uv_layers, grayscale_proof, frames)
                except UnsupportedGraph:
                    if bake_texture is None or frames or role not in (
                            "base_color", "roughness", "metallic", "emissive", "opacity"):
                        raise
                    descriptor = bake_texture(material, inp, role, uv_layers)
                    record["textures"][role] = descriptor
                    n = getattr(bake_texture, "resolution", None)
                    dimensions = f" {n}x{n}" if n else ""
                    boundary = ("periodic scene-linear luminance with repeating sampler; "
                                if descriptor.get("addressing") == "wrap" else "")
                    warnings.append(name + ": " + field + " baked as a" + dimensions + " UV0 texture snapshot; "
                                    + boundary + "procedural graph not transferred")
                else:
                    # Direct texture representative replaces the socket default
                    # rather than multiplying by Blender's unused stored default.
                    path = save_image(img)
                    record["textures"][role] = dict(path=path, channel=component, color_space=color_space)
                if dims != -1:
                    record[field] = [1.0] * dims if dims else 1.0
            elif dims != -1:
                hi = None if field.startswith("emissive") else 1.0
                record[field] = ([_finite(c, high=hi) for c in value[:dims]]
                                 if dims else _finite(value, high=hi))
            elif inp.is_linked:
                raise UnsupportedGraph("linked constant Normal is not the geometric shading normal")
        except (UnsupportedGraph, OSError, TypeError, AttributeError, ValueError) as exc:
            report(f"{field}: {exc}; using fallback for this input")
    if bake_texture is None:
        check_advanced()
    return record, warnings
