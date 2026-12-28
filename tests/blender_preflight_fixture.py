"""Real Blender add-on registration/inspection/JSON smoke test.

blender --background --factory-startup --disable-autoexec -t 2
  --python-exit-code 1 -P tests/blender_preflight_fixture.py -- <receipt.json>

Synthetic native objects only; no Blender file save, bake, screenshot or
Unreal run. Test the sidebar's export operator and JSON report in temp storage.
"""
import hashlib
import json
import sys
import tempfile
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "blender_addon"))
import blender_ue_bridge as addon
from blender_ue_bridge import preflight


def snapshot(mesh, material, rig=None):
    data = bpy.data
    keys = mesh.data.shape_keys
    return {"objects": sorted(x.name for x in data.objects), "meshes": sorted(x.name for x in data.meshes),
            "images": sorted(x.name for x in data.images), "materials": sorted(x.name for x in data.materials),
            "scenes": sorted(x.name for x in data.scenes), "actions": sorted(x.name for x in data.actions),
            "node_links": sorted((l.from_node.name, l.from_socket.name, l.to_node.name, l.to_socket.name)
                                 for l in material.node_tree.links),
            "node_names": sorted(n.name for n in material.node_tree.nodes),
            "selection": sorted(o.name for o in bpy.context.selected_objects),
            "mode": bpy.context.mode, "frame": bpy.context.scene.frame_current,
            "subframe": bpy.context.scene.frame_subframe,
            "frame_span": [bpy.context.scene.frame_start, bpy.context.scene.frame_end],
            "morph_values": [(k.name, k.value) for k in keys.key_blocks] if keys else [],
            "bone_locations": [(b.name, tuple(b.location)) for b in rig.pose.bones] if rig else []}


def select(objects):
    for obj in bpy.context.view_layer.objects:
        obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]


def run():
    addon.register()
    try:
        assert bpy.types.VIEW3D_PT_ue_bridge_preflight
        material = bpy.data.materials.new("FixtureMaterial")
        material.use_nodes = True
        material.node_tree.nodes.new("ShaderNodeTexImage")  # disconnected: not a required blocker
        data = bpy.data.meshes.new("FixtureMeshData")
        data.from_pydata([(0,0,0),(1,0,0),(0,1,0)], [], [(0,1,2)])
        data.update()
        data.uv_layers.new(name="UVMap")
        mesh = bpy.data.objects.new("FixtureMesh", data)
        bpy.context.collection.objects.link(mesh)
        mesh.data.materials.append(material)
        select([mesh])
        before = snapshot(mesh, material)
        assert bpy.ops.object.ue_bridge_preflight() == {"FINISHED"}
        report = preflight._last_report
        assert report["mesh_export_admission"] == "strict_direct", report
        assert report["counts"]["texture"]["missing"] == 1, report
        assert not report["export_blocked"], report
        assert snapshot(mesh, material) == before
        assert preflight._last_scope == preflight._scope(bpy.context)
        assert bpy.ops.export_scene.ue_material_bundle.get_rna_type().identifier == "EXPORT_SCENE_OT_ue_material_bundle"
        with tempfile.TemporaryDirectory(prefix="uebridge-preflight-export-") as tmp:
            # Same operator and explicit settings as the sidebar. Direct execution
            # tests the native writer, not the interactive file picker's appearance.
            bundle = Path(tmp) / "fixture.uebridge"
            op = bpy.ops.export_scene.ue_material_bundle
            settings = dict(filepath=str(bundle), strict=True, bake_procedural=False,
                            export_animation=False, export_morphs=False, scene_metadata=False)
            assert op(**settings) == {"FINISHED"}
            manifest_path = bundle / "manifest.json"
            saved = manifest_path.read_bytes()
            manifest = json.loads(saved.decode("utf-8"))
            assert manifest["mesh_type"] == "static" and len(manifest["materials"]) == 1
            assert (bundle / manifest["fbx"]).stat().st_size > 0
            try:
                assert op(**settings) == {"CANCELLED"}
            except RuntimeError as exc:
                assert "exist" in str(exc).lower(), str(exc)
            assert manifest_path.read_bytes() == saved
        assert snapshot(mesh, material) == before
        scene_report = preflight.inspect_selection(bpy.context, inspect_static_scene=True)
        assert scene_report["counts"]["scene"]["direct"] == 1, scene_report

        bpy.ops.object.armature_add(location=(0,0,0))
        rig = bpy.context.object
        rig.name = "FixtureRig"
        rig.data.bones[0].name = "FixtureBone"
        modifier = mesh.modifiers.new("Skin", "ARMATURE")
        modifier.object = rig
        vg = mesh.vertex_groups.new(name="FixtureBone")
        vg.add([0,1,2], 1.0, "REPLACE")
        basis = mesh.shape_key_add(name="Basis")
        target = mesh.shape_key_add(name="Expression")
        target.data[0].co.z += .1
        target.value = 0.0
        target.relative_key = basis
        target.mute = False
        target.vertex_group = ""
        bone = rig.pose.bones["FixtureBone"]
        bone.location = (0,0,0)
        bone.keyframe_insert(data_path="location", frame=1)
        bone.location = (.1,0,0)
        bone.keyframe_insert(data_path="location", frame=3)
        bpy.context.scene.frame_set(2)
        select([mesh, rig])
        assert preflight._last_scope != preflight._scope(bpy.context)
        before_rig = snapshot(mesh, material, rig)
        assert bpy.ops.object.ue_bridge_preflight() == {"FINISHED"}
        report = preflight._last_report
        assert report["counts"]["rig"]["direct"] == 1, report
        assert report["counts"]["animation"]["direct"] == 1, report
        assert report["counts"]["morph"]["direct"] == 1, report
        assert report["counts"]["material"]["direct"] == 1, report
        assert not report["required_blockers"], report
        assert snapshot(mesh, material, rig) == before_rig

        with tempfile.TemporaryDirectory(prefix="uebridge-preflight-fixture-") as tmp:
            path = Path(tmp) / "report.json"
            op = bpy.ops.export_scene.ue_bridge_preflight_json
            assert op(filepath=str(path)) == {"FINISHED"}
            receipt = json.loads(path.read_text(encoding="utf-8"))
            assert receipt == report
            original = path.read_bytes()
            try:
                assert op(filepath=str(path)) == {"CANCELLED"}
            except RuntimeError:
                # bpy.ops raises when the operator reports an ERROR.
                pass
            assert path.read_bytes() == original
            assert snapshot(mesh, material, rig) == before_rig
            report_hash = hashlib.sha256(original).hexdigest()
        return {"blender": bpy.app.version_string, "registered_via_full_addon": True,
                "static_scene_source_gate": True, "skeletal_action_morph_gate": True,
                "sidebar_operator_real_bundle": True, "repeat_export_preserved_manifest": True,
                "changed_selection_invalidated_prior_scope": True, "gui_file_picker_observed": False,
                "disconnected_missing_texture_not_required": True, "source_state_unchanged": True,
                "json_export_no_overwrite": True, "temporary_report_sha256": report_hash,
                "mesh_export_admission": report["mesh_export_admission"], "counts": report["counts"]}
    finally:
        addon.unregister()
        assert preflight._classes == ()


if __name__ == "__main__":
    receipt = Path(sys.argv[sys.argv.index("--")+1])
    try:
        result = run()
    except Exception:
        import traceback
        with receipt.open("x", encoding="utf-8") as stream:
            json.dump({"status": "failed", "traceback": traceback.format_exc()}, stream, indent=2)
        raise
    result["unregistered_via_full_addon"] = True
    with receipt.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
