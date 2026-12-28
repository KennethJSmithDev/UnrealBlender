"""Offline preflight tests using the same synthetic graph doubles as exporter.

Run separately from the Blender host fixture; neither exercises Unreal import.
"""
import importlib.util
import importlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch

from test_bridge_contract import ROOT, rgba_png
from test_export_graph import scene, s, image

package = ROOT / "blender_addon" / "blender_ue_bridge"
spec = importlib.util.spec_from_file_location("test_preflight_addon", package / "__init__.py",
                                              submodule_search_locations=[str(package)])
addon = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = addon
spec.loader.exec_module(addon)
preflight = importlib.import_module(spec.name + ".preflight")


def mesh(material, *, name="Mesh", rig=None):
    uv = N(name="UVMap", active_render=True, data=[N(uv=(0.2, 0.8)), N(uv=(1., 0.))])
    return N(name=name, type="MESH", data=N(vertices=[None]*3, polygons=[None], uv_layers=[uv], shape_keys=None),
             material_slots=[N(material=material)], modifiers=[], particle_systems=[], find_armature=lambda: rig)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.material, self.shader, self.output = scene()
        self.mesh = mesh(self.material)
        self.context = N(mode="OBJECT", selected_objects=[self.mesh], scene=N())
        self.bpy = N(app=N(version=(5, 3, 1)), path=N(abspath=lambda p, library=None: p))

    def run_report(self, **kwargs):
        with patch.dict(sys.modules, {"bpy": self.bpy}):
            return preflight.inspect_selection(self.context, bpy_module=self.bpy, **kwargs)

    def row(self, report, domain):
        rows = [row for row in report["rows"] if row["domain"] == domain]
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def attach_image(self, input_name, *, filepath="//source.png", packed=True, space="sRGB"):
        node, out = image(space=space)
        node.name = "Image"
        node.image.filepath = filepath
        node.image.packed_file = N(data=rgba_png()) if packed else None
        node.image.is_dirty = False
        node.image.size = (1, 1)
        node.image.pixels = [0.5, 0.25, 0.75, 1.0]  # Not grayscale.
        self.material.node_tree.nodes.append(node)
        self.shader.inputs[input_name] = s(link=(node, out))
        return node.image

    def test_direct_constant_material_no_file_writes_or_scene_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            before = list(Path(tmp).iterdir())
            items_before = list(self.context.selected_objects)
            graph_before = list(self.material.node_tree.nodes)
            report = self.run_report()
            self.assertEqual(self.context.selected_objects, items_before)
            self.assertEqual(self.material.node_tree.nodes, graph_before)
            self.assertEqual(list(Path(tmp).iterdir()), before)
        self.assertEqual(self.row(report, "selection")["status"], "direct")
        self.assertEqual(self.row(report, "geometry")["details"]["mesh_type"], "static")
        self.assertEqual(self.row(report, "material")["status"], "direct")
        self.assertEqual(report["counts"]["material"]["direct_percent"], 100.0)
        self.assertIsNone(report["counts"]["texture"]["direct_percent"])
        self.assertFalse(report["export_blocked"])
        self.assertEqual(report["mesh_export_admission"], "strict_direct")

    def test_missing_image_path_omitted_default_and_preserved_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = str(Path(tmp) / "not-there-secret.png")
            self.attach_image("Base Color", filepath=source, packed=False)
            report = self.run_report()
            self.assertEqual(self.row(report, "texture")["status"], "missing")
            self.assertEqual(self.row(report, "material")["status"], "missing")
            self.assertNotIn(source, json.dumps(report))
            self.assertNotIn("source_path", self.row(report, "texture")["details"])
            self.assertEqual(self.row(self.run_report(include_source_paths=True), "texture")["details"]["source_path"], source)

    def test_valid_packed_texture_direct_and_shared_role_evidence(self):
        self.attach_image("Base Color")
        report = self.run_report()
        self.assertEqual(self.row(report, "texture")["status"], "direct")
        self.assertEqual(self.row(report, "material")["details"]["direct_texture_roles"], ["base_color"])
        self.assertEqual(report["unique_referenced_images"], 1)
        self.assertEqual(report["reference_nodes"], 1)

    def test_non_grey_scalar_is_bounded_bake_candidate_not_direct(self):
        self.attach_image("Roughness")
        report = self.run_report()
        material = self.row(report, "material")
        self.assertEqual(material["status"], "bake", material)
        self.assertEqual(material["details"]["bake_texture_roles"], ["roughness"])
        self.assertEqual(report["bounded_bake_requests"], 1)
        self.assertEqual(report["counts"]["material"]["direct"], 0)
        self.assertTrue(report["export_blocked"])
        self.assertFalse(report["bounded_bake_opt_in_blocked"])
        self.assertEqual(report["mesh_export_admission"], "direct_with_bake_opt_in")

    def test_disconnected_missing_texture_not_an_export_blocker(self):
        self.material.node_tree.nodes.append(N(name="Unused", type="TEX_IMAGE", image=None))
        report = self.run_report()
        self.assertEqual(self.row(report, "texture")["status"], "missing")
        self.assertEqual(self.row(report, "material")["status"], "direct")
        self.assertFalse(report["export_blocked"])
        self.assertEqual(report["required_blockers"], [])

    def test_empty_slot_is_reported_without_promoting_other_scope(self):
        self.mesh.material_slots.append(N(material=None))
        report = self.run_report()
        self.assertEqual(report["counts"]["selection"]["missing"], 1)
        self.assertEqual(report["counts"]["material"]["missing"], 1)
        self.assertEqual(report["counts"]["material"]["separate"], 1)
        self.assertEqual(report["counts"]["material"]["direct"], 0)

    def test_groom_and_unapplied_modifiers_not_mesh_admission(self):
        self.mesh.modifiers.append(N(type="NODES", show_viewport=True, show_render=True))
        self.context.selected_objects.append(N(name="Hair", type="CURVES"))
        report = self.run_report()
        self.assertEqual(self.row(report, "geometry")["status"], "separate")
        self.assertEqual(self.row(report, "groom")["status"], "separate")

    def test_explicit_target_policy_validated_by_exporter(self):
        self.shader.inputs["Alpha"] = s(.4)
        valid = {self.material.name: {"blend_mode": "masked", "two_sided": True, "opacity_mask_clip": .3}}
        result = self.row(self.run_report(surface_profiles=valid), "material")
        self.assertEqual(result["status"], "direct")
        self.assertEqual(result["details"]["target_surface_profile"], valid[self.material.name])
        invalid = {self.material.name: {"blend_mode": "opaque", "two_sided": True}}
        result = self.row(self.run_report(surface_profiles=invalid), "material")
        self.assertEqual(result["status"], "unsupported")
        self.assertIn("conflicts", result["reason"])

    def test_empty_selection_does_not_invent_percentages(self):
        self.context.selected_objects = []
        report = self.run_report()
        self.assertEqual(self.row(report, "selection")["status"], "missing")
        self.assertEqual(report["mesh_count"], 0)
        for domain in ("geometry", "rig", "material", "texture", "animation", "morph"):
            self.assertEqual(report["counts"][domain]["inspected"], 0)
            self.assertIsNone(report["counts"][domain]["direct_percent"])

    def _panel(self, *, expanded=False):
        """Record controls, not screenshots or proof of host rendering."""
        class Layout:
            def __init__(self):
                self.labels, self.panels, self.ops = [], [], {}
            def operator(self, name, **kwargs):
                op = N(**kwargs)
                self.ops[name] = op
                return op
            def label(self, text, **kwargs):
                self.labels.append(text)
            def box(self):
                return self
            def row(self, **kwargs):
                return self
            def panel(self, ident, *, default_closed):
                self.panels.append((ident, default_closed))
                return self, self if expanded else None
        layout = Layout()
        self.context.region = N(width=280)
        self.context.preferences = N(system=N(ui_scale=1.0))
        preflight._draw_panel(layout, self.context)
        return layout

    def _inspect(self):
        self.addCleanup(preflight._remember, None, None)
        report = self.run_report()
        preflight._remember(self.context, report)
        return report

    def test_compact_view_shows_one_export_without_reinspection_or_mutation(self):
        self.material.node_tree.nodes.append(N(name="Unused", type="TEX_IMAGE", image=None))
        self._inspect()
        with patch.object(preflight, "inspect_selection", side_effect=AssertionError("redraw inspected")):
            layout = self._panel()
        self.assertIn("Ready for strict mesh export", layout.labels)
        self.assertNotIn("Other findings (not mesh blockers): 1", layout.labels)
        self.assertTrue(all(closed for _, closed in layout.panels))
        self.assertLess(len(layout.labels), 8)
        op = layout.ops["export_scene.ue_material_bundle"]
        self.assertTrue(op.strict)
        self.assertFalse(op.bake_procedural or op.export_animation or op.export_morphs or op.scene_metadata)
        self.assertEqual(layout.operator_context, "INVOKE_DEFAULT")
        self.assertEqual(len(preflight._last_view["advisory"]), 1)
        self.assertIn("Other findings (not mesh blockers): 1", self._panel(expanded=True).labels)

    def test_hard_block_cannot_launch_export_from_panel(self):
        self.attach_image("Base Color", packed=False, filepath="//intentionally-missing-base.png")
        self._inspect()
        layout = self._panel()
        self.assertIn("Mesh export blocked", layout.labels)
        self.assertIn(self.material.name, layout.labels)
        self.assertNotIn("export_scene.ue_material_bundle", layout.ops)
        self.assertIn("export_scene.ue_bridge_preflight_json", layout.ops)
        self.assertGreater(len(preflight._last_view["hard"]), 0)

    def test_bake_route_is_explicit_and_optional_rig_flags_stay_off(self):
        self.attach_image("Roughness")
        self._inspect()
        layout = self._panel()
        op = layout.ops["export_scene.ue_material_bundle"]
        self.assertIn("UV0 bake needed", layout.labels)
        self.assertIn("with UV0 baking", op.text)
        self.assertTrue(op.strict and op.bake_procedural)
        self.assertFalse(op.export_animation or op.export_morphs)

    def test_selection_mode_or_scene_change_hides_old_admission(self):
        self._inspect()
        for field, replacement in (("selected_objects", []), ("mode", "EDIT_MESH"), ("scene", N())):
            with self.subTest(field=field), patch.object(self.context, field, replacement):
                layout = self._panel()
                self.assertIn("Selection changed. Inspect again.", layout.labels)
                self.assertNotIn("export_scene.ue_material_bundle", layout.ops)


if __name__ == "__main__":
    unittest.main()
