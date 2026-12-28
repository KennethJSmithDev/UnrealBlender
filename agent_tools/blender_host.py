"""Run a request inside an already authorized Blender Python host."""
import importlib.util
from pathlib import Path

from .protocol import (Blocked, blocked, dependency_path, failed, local_path, manifest_identity,
                       report_summary, require, result, safe_text, validate_request)


def _source_contract():
    # The existing pure Unreal manifest contract from this trusted checkout.
    # Never load a module from an agent-provided path.
    path = Path(__file__).resolve().parents[1] / "unreal_plugin" / "BlenderUEBridge" / "Content" / "Python" / "bridge_contract.py"
    spec = importlib.util.spec_from_file_location("_agent_bridge_contract", path)
    contract = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(contract)
    return contract


def _check_source_dependencies(bpy_module, context, allowed_roots, active_path, image_refs):
    """Inspect dependent paths before any exporter/inspector texture read.

    Deliberately conservative agent policy: linked libraries are not admitted
    by this wrapper; the ordinary human-facing exporter is unchanged.
    """
    require(not list(getattr(bpy_module.data, "libraries", ())),
            "linked_libraries_unapproved", "Use a local independently authorized source without linked libraries")
    materials = {}
    for obj in context.selected_objects:
        for data in (obj, getattr(obj, "data", None)):
            require(not getattr(data, "library", None), "linked_libraries_unapproved", "Use a local source")
        for slot in getattr(obj, "material_slots", ()):
            mat = getattr(slot, "material", None)
            if mat is not None:
                materials[id(mat)] = mat
    for mat in materials.values():
        require(not getattr(mat, "library", None), "linked_libraries_unapproved", "Use local source materials")
        for _, image in image_refs(mat):
            if image is None:
                continue
            require(not getattr(image, "library", None), "linked_libraries_unapproved", "Use local image data")
            if getattr(image, "packed_file", None):
                continue
            raw = getattr(image, "filepath", "")
            if not raw:
                continue
            require(getattr(image, "source", None) == "FILE", "external_multifile_dependency_unapproved",
                    "Separately authorize or pack the exact external image sequence/tile set")
            # Blender's // notation is a saved-file-relative path, not a URL.
            # Do not normalize UNC, URIs, tilde or environment placeholders.
            require(not raw.startswith(("\\", "~")) and "://" not in raw and "%" not in raw and "$" not in raw
                    and (not raw.startswith("//") or bool(active_path)),
                    "dependency_path_unapproved", "Use a named local path under the approved source roots")
            resolved = str(bpy_module.path.abspath(raw, library=None))
            dependency_path(resolved, allowed_roots)


def run(request, *, allowed_roots, bpy_module=None, bridge_module=None, inspect_function=None,
        contract_module=None, image_refs_function=None):
    """Host-only arguments are set by the trusted caller/provider, not JSON.

    Never opens Blender files, changes scene/selection, saves a .blend, invokes
    arbitrary scripts or silently downgrades strict admission.
    """
    stage = "request"
    try:
        req = validate_request(request)
        require(req["operation"] in ("inspect_selected", "export_selected"),
                "wrong_host", "Use the Blender host only for selected-source operations")
        if bpy_module is None:
            import bpy as bpy_module
        if bridge_module is None:
            import blender_ue_bridge as bridge_module
        if inspect_function is None:
            from blender_ue_bridge.preflight import inspect_selection as inspect_function
        if image_refs_function is None:
            from blender_ue_bridge.preflight import _image_refs as image_refs_function
        context = bpy_module.context
        stage = "source_identity"
        expected = req["blend_path"]
        active = getattr(bpy_module.data, "filepath", "")
        if expected is None:
            require(not active, "active_source_mismatch", "Explicitly name the currently open saved .blend")
        else:
            p = local_path(expected, allowed_roots, "blend")
            require(bool(active), "active_source_mismatch", "Open the exact named source yourself before the operation")
            require(local_path(active, allowed_roots, "blend") == p,
                    "active_source_mismatch", "Open the exact named source yourself before the operation")
        require(context.scene.name == req["scene_name"], "active_scene_mismatch", "Activate the exact named Blender scene")
        current = sorted(obj.name for obj in context.selected_objects)
        require(current == sorted(req["selected_objects"]), "active_selection_mismatch",
                "Select exactly the named source objects; the adapter does not change selection")
        dirty = bool(getattr(bpy_module.data, "is_dirty", False))
        if req["operation"] == "export_selected":
            require(not dirty or req.get("allow_dirty", False),
                    "dirty_source_not_approved", "Explicitly approve export from the current unsaved in-memory state")
            stage = "destination"
            output = local_path(req["output_directory"], allowed_roots, "new_bundle")
        options = req.get("options", {})
        stage = "dependency_scope"
        _check_source_dependencies(bpy_module, context, allowed_roots, active, image_refs_function)
        stage = "source_preflight"
        report = inspect_function(context, include_source_paths=False,
                                  surface_profiles=options.get("surface_profiles"),
                                  inspect_static_scene=bool(options.get("inspect_static_scene", False)))
        summary = report_summary(report)
        if req["operation"] == "inspect_selected":
            return result(req, "inspected", selected_count=len(current), source_dirty=dirty, inspection=summary)
        admitted = report["mesh_export_admission"]
        require(admitted in ("strict_direct", "direct_with_bake_opt_in", "blocked"),
                "unknown_source_admission", "Use matching inspector and exporter versions")
        if admitted == "blocked" or (admitted == "direct_with_bake_opt_in" and not options.get("bake_procedural")):
            return result(req, "blocked", stage=stage,
                          blocker={"code": "source_preflight_blocked", "action": "Resolve inspected blockers or explicitly opt into admitted baking"},
                          inspection=summary)
        # Recheck active scope immediately before host mutation. Underlying
        # normal exporter repeats its strict admission and uses exclusive output.
        stage = "export"
        require(context.scene.name == req["scene_name"]
                and sorted(o.name for o in context.selected_objects) == sorted(req["selected_objects"])
                and getattr(bpy_module.data, "filepath", "") == active,
                "active_source_changed", "Restore exact approved source and selection")
        output = local_path(req["output_directory"], allowed_roots, "new_bundle")
        _check_source_dependencies(bpy_module, context, allowed_roots, active, image_refs_function)
        manifest = bridge_module.export_bundle(context, output, strict=True, **options)
        stage = "bundle_identity"
        contract = contract_module if contract_module is not None else _source_contract()
        exact, digest, checked = manifest_identity(output / "manifest.json", contract.prepare_bundle)
        require(checked["manifest"] == manifest, "export_manifest_disagrees", "Inspect the completed output locally before handoff")
        return result(req, "exported", manifest_sha256=exact, bundle_digest=digest,
                      selected_count=len(current), mesh_type=manifest.get("mesh_type"),
                      materials=len(manifest["materials"]), payload_files=len(checked["files"]),
                      warnings=[safe_text(w) for w in manifest["warnings"]],
                      scope="strict Blender bundle emitted and identity verified; Unreal not yet imported")
    except Blocked as exc:
        return blocked(request, exc, stage)
    except Exception as exc:
        return failed(request, stage, exc)
