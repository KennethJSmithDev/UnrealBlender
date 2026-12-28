"""Offline tests of the actual importer preflight and Blender-side manifest contract.

Run: python -B -m unittest discover -s tests -v
These tests do not instantiate Unreal or claim graphical/runtime qualification.
"""
from __future__ import annotations
import copy
import importlib.util
import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
UE_PY = ROOT/"unreal_plugin"/"BlenderUEBridge"/"Content"/"Python"
sys.path.insert(0, str(UE_PY))
import bridge_contract as contract


def rgba_png(rgba=(128, 64, 192, 255)):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind+data)&0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB",1,1,8,6,0,0,0))
            + chunk(b"IDAT",zlib.compress(b"\0"+bytes(rgba))) + chunk(b"IEND",b""))


def material(name="Jacket"):
    return dict(name=name,base_color=[.18,.4,.9,1],roughness=.35,metallic=.1,
                emissive_color=[0,0,0],emissive_strength=0,opacity=1,textures={})


def manifest():
    return dict(schema_version=1,fbx="scene.fbx",mesh_type="static",materials=[material()],warnings=[])


class BundleFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="buemb-tests-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.bundle=self.base/"bundle"
        self.bundle.mkdir()
        (self.bundle/"scene.fbx").write_bytes(b"; FBX 7.4.0 project file\n; stub for non-rendering preflight only\n")
        (self.bundle/"textures").mkdir()
        (self.bundle/"textures"/"jacket.png").write_bytes(rgba_png())
        (self.base/"outside.png").write_bytes(rgba_png((255,0,0,255)))
        (self.base/"outside.fbx").write_bytes((self.bundle/"scene.fbx").read_bytes())
        self.path=self.bundle/"manifest.json"
        self.doc=manifest()
    def check(self,doc=None):
        self.path.write_text(json.dumps(self.doc if doc is None else doc),encoding="utf-8")
        return contract.prepare_bundle(self.path)
    def assert_invalid(self,doc=None):
        with self.assertRaises(ValueError):
            self.check(doc)
    def tex(self, prop="base_color", path="textures/jacket.png", chan="rgb", space="sRGB"):
        self.doc["materials"][0]["textures"][prop]={"path":path,"channel":chan,"color_space":space}

    def test_constants_roundtrip_without_color_conversion(self):
        got=self.check()
        self.assertEqual(got["manifest"]["materials"][0],self.doc["materials"][0])
        self.assertEqual(Path(got["files"]["scene.fbx"]).resolve(),(self.bundle/"scene.fbx").resolve())
        self.assertRegex(got["digest"],r"^[0-9a-f]{64}$")

    def test_texture_bytes_and_material_parameters_identify_repeat(self):
        self.tex()
        first=self.check()["digest"]
        self.assertEqual(first,self.check()["digest"])
        (self.bundle/"textures"/"jacket.png").write_bytes(rgba_png((129,64,192,255)))
        changed=self.check()["digest"]
        self.assertNotEqual(first,changed)
        self.doc["materials"][0]["roughness"]=.43
        self.assertNotEqual(changed,self.check()["digest"])

    def test_mesh_bytes_participate_in_identity(self):
        before=self.check()["digest"]
        with (self.bundle/"scene.fbx").open("ab") as f: f.write(b"\n; changed\n")
        self.assertNotEqual(before,self.check()["digest"])

    def test_supported_channels_and_source_color_semantics(self):
        self.tex()
        self.tex("roughness",chan="g",space="Linear")
        self.tex("metallic",chan="b",space="Linear")
        self.tex("normal",chan="rgb",space="Linear")
        self.tex("emissive",chan="rgb",space="sRGB")
        self.tex("opacity",chan="a",space="Linear")
        out=self.check()["manifest"]["materials"][0]["textures"]
        self.assertEqual(out["base_color"]["color_space"],"sRGB")
        self.assertEqual(out["roughness"]["channel"],"g")
        self.assertEqual(out["normal"]["color_space"],"Linear")

    def test_surface_profile_semantics(self):
        self.tex("opacity",chan="a",space="Linear")
        rec=self.doc["materials"][0]
        rec["surface_profile"]={"blend_mode":"masked","two_sided":True,"opacity_mask_clip":.4}
        self.assertEqual(self.check()["manifest"]["materials"][0]["surface_profile"],rec["surface_profile"])
        for bad in (
            {"blend_mode":"opaque","two_sided":True},
            {"blend_mode":"masked","two_sided":True},
            {"blend_mode":"masked","two_sided":True,"opacity_mask_clip":0},
            {"blend_mode":"masked","two_sided":1,"opacity_mask_clip":.4},
            {"blend_mode":"translucent","two_sided":False,"opacity_mask_clip":.3},
            {"blend_mode":"unknown","two_sided":True},
        ):
            with self.subTest(bad=bad):
                rec["surface_profile"]=bad
                self.assert_invalid()
        rec["surface_profile"]={"blend_mode":"translucent","two_sided":False}
        self.check()
        del rec["textures"]["opacity"]
        self.assert_invalid()

    def test_evaluated_animation_extension_is_bounded(self):
        d=self.doc
        d["mesh_type"]="skeletal"
        d["character"]={"armature":"Rig","mesh":"Hero","bones":["Root","Child"],"morph_targets":[],
            "animation":{"source_action":"Clip","frame_start":0,"frame_end":24,"fps":24,"expected_duration_seconds":1,
                         "evaluation":{"mode":"sampled_same_armature_constraints","changing_bones":["Child"]}}}
        self.check()
        d["character"]["animation"]["evaluation"]["changing_bones"]=["Other"]
        self.assert_invalid()
        d["character"]["animation"]["evaluation"]["changing_bones"]=["Root","root"]
        self.assert_invalid()
        d["character"]["animation"]["evaluation"]["changing_bones"]=["Root"]
        d["character"]["animation"]["frame_end"]=624
        d["character"]["animation"]["expected_duration_seconds"]=26
        self.assert_invalid()

    def test_missing_inputs(self):
        for key in ("schema_version","fbx","mesh_type","materials","warnings"):
            with self.subTest(key=key):
                d=copy.deepcopy(self.doc); del d[key]; self.assert_invalid(d)
        self.doc["fbx"]="missing.fbx"; self.assert_invalid()

    def test_reject_bad_json(self):
        self.path.write_text("{invalid",encoding="utf-8")
        with self.assertRaises(ValueError): contract.prepare_bundle(self.path)

    def test_mesh_type_explicit_and_identity_bound(self):
        before=self.check()["digest"]
        self.assertEqual(self.check()["manifest"]["mesh_type"],"static")
        self.doc["mesh_type"]="skeletal"
        self.assertEqual(self.check()["manifest"]["mesh_type"],"skeletal")
        self.assertNotEqual(before,self.check()["digest"])
        for value in ("auto","Skeletal","",None,True,1,[],{}):
            with self.subTest(value=value):
                d=copy.deepcopy(self.doc);d["mesh_type"]=value; self.assert_invalid(d)

    def test_reject_versions_and_top_level_types(self):
        for value in (True,"1",0,2,None):
            with self.subTest(value=value):
                d=copy.deepcopy(self.doc);d["schema_version"]=value; self.assert_invalid(d)
        for value in ([],None,42):
            with self.subTest(value=value):
                self.path.write_text(json.dumps(value),encoding="utf-8")
                with self.assertRaises(ValueError): contract.prepare_bundle(self.path)

    def test_fbx_outside_bundle_is_never_admitted(self):
        for p in ("../outside.fbx",str((self.base/"outside.fbx").resolve()),"C:/private/scene.fbx","//host/share/scene.fbx"):
            with self.subTest(path=p):
                self.doc["fbx"]=p; self.assert_invalid()

    def test_texture_outside_bundle_is_never_admitted(self):
        for p in ("../outside.png","textures/../../outside.png",str((self.base/"outside.png").resolve())):
            with self.subTest(path=p):
                self.tex(path=p);self.assert_invalid()

    def test_texture_addressing_is_optional_wrap_or_explicit_clamp(self):
        self.tex()
        previous=self.check()
        entry=previous["manifest"]["materials"][0]["textures"]["base_color"]
        self.assertEqual(entry.get("addressing","wrap"),"wrap")
        self.doc["materials"][0]["textures"]["base_color"]["addressing"]="clamp"
        clamped=self.check()
        self.assertEqual(clamped["manifest"]["materials"][0]["textures"]["base_color"]["addressing"],"clamp")
        self.assertNotEqual(previous["digest"],clamped["digest"])
        self.doc["materials"][0]["textures"]["base_color"]["addressing"]="wrap"
        self.assertEqual(self.check()["manifest"]["materials"][0]["textures"]["base_color"]["addressing"],"wrap")
        for invalid in ("mirror","repeat","CLAMP",True,None,2,[]):
            with self.subTest(invalid=invalid):
                self.doc["materials"][0]["textures"]["base_color"]["addressing"]=invalid
                self.assert_invalid()
    def test_texture_absent(self):
        self.tex(path="textures/missing.png");self.assert_invalid()

    def test_invalid_texture_descriptors(self):
        for field,bad in (("color_space","guess"),("channel","hue"),("path",None)):
            with self.subTest(field=field):
                self.tex();self.doc["materials"][0]["textures"]["base_color"][field]=bad;self.assert_invalid()
        self.doc=manifest();self.tex(prop="unrecognized");self.assert_invalid()

    def test_material_number_types_and_limits(self):
        for field,bad in (("roughness",1.01),("metallic",-.01),("opacity",True),("emissive_strength",-1),
                          ("emissive_strength",float("nan")),("roughness",float("inf")),("metallic","1")):
            with self.subTest(field=field,bad=bad):
                d=copy.deepcopy(self.doc);d["materials"][0][field]=bad;self.assert_invalid(d)

    def test_optional_dielectric_specular_preserves_exact_formula_and_identity(self):
        before=self.check()
        self.assertNotIn("dielectric_specular",before["manifest"]["materials"][0])
        for ior in (1.45,1.5):
            for level in (0.,.25,.5,1.):
                with self.subTest(ior=ior,level=level):
                    desc={"ior":ior,"level":level}
                    self.doc["materials"][0]["dielectric_specular"]=desc
                    after=self.check()
                    self.assertEqual(after["manifest"]["materials"][0]["dielectric_specular"],desc)
                    self.assertNotEqual(before["digest"],after["digest"])
                    expected=((ior-1)/(ior+1))**2*2*level/.08
                    self.assertAlmostEqual(contract.dielectric_specular_to_ue(desc),expected,places=10)
    def test_dielectric_specular_invalid_values_fail_preflight(self):
        for bad in (None,{},{"ior":1.45},{"level":.5},
                    {"ior":1.33,"level":.5},{"ior":1.6,"level":.5},
                    {"ior":"1.45","level":.5},{"ior":True,"level":.5},
                    {"ior":float("nan"),"level":.5},{"ior":1.45,"level":float("inf")},
                    {"ior":1.45,"level":-.01},{"ior":1.5,"level":1.01},
                    {"ior":1.5,"level":True},{"ior":1.5000001,"level":1.0},{"ior":1.45,"level":.5,"tint":[1.,0.,0.]}):
            with self.subTest(bad=bad):
                self.doc["materials"][0]["dielectric_specular"]=bad
                self.assert_invalid()
    def test_color_shapes_and_material_set(self):
        for value in ([],[0,1,0],[-.1,1,1,1],[1,1,1,2],[None,1,1,1]):
            with self.subTest(value=value):
                d=copy.deepcopy(self.doc);d["materials"][0]["base_color"]=value;self.assert_invalid(d)
        for mats in ([],[material(),material()]):
            with self.subTest(mats=mats):
                d=copy.deepcopy(self.doc);d["materials"]=mats;self.assert_invalid(d)

    def test_source_alias_collisions_are_rejected_before_native_import(self):
        for names in (["Gear 2","Gear_2"],["Gear 2","gear_2"],["Gear  2","Gear__2"]):
            with self.subTest(names=names):
                d=copy.deepcopy(self.doc);d["materials"]=[material(n) for n in names]
                self.assert_invalid(d)
    def character_scene(self):
        doc=copy.deepcopy(self.doc);doc["mesh_type"]="skeletal"
        doc["character"]={"armature":"MotionRig","mesh":"MotionVest","bones":["Root","Upper"],
            "morph_targets":["RaiseTip"],"animation":{"source_action":"UpperWave","frame_start":1,"frame_end":25,
                "fps":24.,"expected_duration_seconds":1.}}
        matrix=[1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.]
        doc["scene"]={"unit_system":"METRIC","scale_length":1.,"fps":24.,
            "objects":[{"name":"MotionRig","type":"ARMATURE","parent":None,"matrix_world":matrix},
                       {"name":"MotionVest","type":"MESH","parent":"MotionRig","matrix_world":matrix}]}
        return doc
    def test_character_scene_optional_metadata_roundtrips_and_is_identity_bound(self):
        before=self.check()
        self.assertNotIn("character",before["manifest"]);self.assertNotIn("scene",before["manifest"])
        doc=self.character_scene();actual=self.check(doc)
        self.assertEqual(actual["manifest"],doc)
        self.assertNotEqual(before["digest"],actual["digest"])
        doc["character"]["animation"]["source_action"]="OtherWave"
        self.assertNotEqual(self.check(doc)["digest"],actual["digest"])
        doc["character"]["animation"]=None
        self.assertEqual(self.check(doc)["manifest"]["character"]["morph_targets"],["RaiseTip"])
        static=copy.deepcopy(self.doc);static["scene"]=doc["scene"]
        static["scene"]["objects"]=[{"name":"Stage","type":"MESH","parent":None,
                                      "matrix_world":doc["scene"]["objects"][0]["matrix_world"]}]
        self.assertEqual(self.check(static)["manifest"],static)
    def test_character_malformed_descriptor_rejected_before_import(self):
        doc=self.character_scene()
        for key,bad in [("armature",""),("mesh",None),("bones",[]),("bones",["Root","root"]),
                        ("morph_targets",["RaiseTip","raisetip"]),("morph_targets",["Bad Target"]),
                        ("animation",{}),("animation",True),("unknown_field",True)]:
            with self.subTest(key=key,bad=bad):
                d=copy.deepcopy(doc);d["character"][key]=bad
                self.assert_invalid(d)
        for key in doc["character"]:
            with self.subTest(missing=key):
                d=copy.deepcopy(doc);del d["character"][key];self.assert_invalid(d)
        doc["mesh_type"]="static";self.assert_invalid(doc)
    def test_animation_invalid_range_fps_or_duration_rejected(self):
        doc=self.character_scene()
        for key,bad in [("source_action",""),("frame_start",-1),("frame_start",1.1),("frame_start",True),
                        ("frame_end",1),("frame_end",10001),("fps",0),("fps",241),("fps",29.97),
                        ("fps",float("nan")),("expected_duration_seconds",0),("expected_duration_seconds",1.5)]:
            with self.subTest(key=key,bad=bad):
                d=copy.deepcopy(doc);clip=d["character"]["animation"];clip[key]=bad
                if (key!="expected_duration_seconds" and type(clip["frame_start"]) in (int,float)
                        and type(clip["frame_end"]) in (int,float) and type(clip["fps"]) in (int,float)
                        and clip["fps"]>0):
                    delta=(clip["frame_end"]-clip["frame_start"])/clip["fps"]
                    clip["expected_duration_seconds"]=delta
                self.assert_invalid(d)
    def test_scene_invalid_names_and_transform_values_rejected(self):
        doc=self.character_scene()
        for key,bad in [("unit_system","UNKNOWN"),("scale_length",0),("scale_length",float("inf")),
                        ("fps",0),("fps",float("nan")),("objects",[]),("unknown_field",True)]:
            with self.subTest(key=key,bad=bad):
                d=copy.deepcopy(doc);d["scene"][key]=bad;self.assert_invalid(d)
        for key,bad in [("name","MotionRig"),("name","Other"),("type","LIGHT"),("parent",True),
                        ("matrix_world",[1.]*15),("matrix_world",[1.]*15+[float("inf")]),
                        ("matrix_world",[1.]*15+[True]),("unrecognized",{})]:
            with self.subTest(key=key,bad=bad):
                d=copy.deepcopy(doc);d["scene"]["objects"][1][key]=bad;self.assert_invalid(d)
    def test_directory_link_cannot_escape_bundle(self):
        link=self.bundle/"linked-assets"
        try: link.symlink_to(self.base,target_is_directory=True)
        except OSError as e: self.skipTest("directory symlink unavailable: "+str(e))
        self.tex(path="linked-assets/outside.png");self.assert_invalid()


class SchemaSyncTests(unittest.TestCase):
    def test_optional_character_and_scene_schema_match_emitted_record_shape(self):
        schema=json.loads((ROOT/"manifest.schema.json").read_text(encoding="utf8"))
        self.assertNotIn("character",schema["required"]);self.assertNotIn("scene",schema["required"])
        self.assertEqual(schema["properties"]["character"]["$ref"],"#/$defs/character")
        self.assertEqual(schema["properties"]["scene"]["$ref"],"#/$defs/scene")
        defs=schema["$defs"]
        for record,wanted in (("character",{"armature","mesh","bones","morph_targets","animation"}),
                              ("animation",{"source_action","frame_start","frame_end","fps","expected_duration_seconds"}),
                              ("scene",{"unit_system","scale_length","fps","objects"}),
                              ("scene_object",{"name","type","parent","matrix_world"})):
            self.assertEqual(set(defs[record]["properties"]),wanted | ({"evaluation"} if record=="animation" else set()))
            self.assertEqual(set(defs[record]["required"]),wanted)
            self.assertIs(defs[record]["additionalProperties"],False)
        self.assertEqual(schema["allOf"][0]["if"]["required"],["character"])
        self.assertEqual(schema["allOf"][0]["then"]["properties"]["mesh_type"]["const"],"skeletal")
        self.assertEqual(defs["animation"]["properties"]["fps"]["maximum"],240)
        self.assertEqual(defs["native_identifier"]["pattern"],"^[A-Za-z0-9_]+$")
        self.assertEqual(defs["scene_object"]["properties"]["matrix_world"]["minItems"],16)
        self.assertEqual(defs["scene_object"]["properties"]["matrix_world"]["maxItems"],16)

class SlotMatchingTests(unittest.TestCase):
    def test_imported_names_not_array_order(self):
        out=contract.match_slots(["Skin","Jacket"],[("Jacket","Slot0"),("Skin","Slot1")])
        self.assertEqual(out,["Jacket","Skin"])

    def test_unmatched_never_positional(self):
        with self.assertRaises(ValueError):
            contract.match_slots(["Skin","Jacket"],[("Missing","Unrelated"),("Skin","Skin")])

    def test_unique_observed_spaces_to_underscores_alias_is_directional(self):
        names=["Gear 2","Body","Skin Layer 1"]
        slots=[("Gear_2","Gear_2"),("Body","Slot3"),("","Skin_Layer_1")]
        self.assertEqual(contract.match_slots(names,slots),["Gear 2","Body","Skin Layer 1"])
        self.assertEqual(contract.match_slots(["Gear 2"],[("Gear 2","Gear_2")]),["Gear 2"])
        self.assertEqual(contract.match_slots(["Gear 2"],[("Gear_2","Gear 2")]),["Gear 2"])
        self.assertEqual(contract.match_slots(["Gear  2"],[("Gear__2","")]),["Gear  2"])
        with self.assertRaises(ValueError):
            contract.match_slots(["Gear_2"],[("Gear 2","")])
    def test_source_name_alias_collisions_never_choose_exact_underscore(self):
        for names in (["Gear 2","Gear_2"],["Gear_2","Gear 2"],["Gear 2","gear_2"]):
            with self.subTest(names=names),self.assertRaises(ValueError):
                contract.match_slots(names,[("Gear_2","Gear_2")])
        with self.assertRaises(ValueError):
            contract.match_slots(["Outer  Shell","Outer__Shell","Body"],[("Outer__Shell","")])
        with self.assertRaises(ValueError):
            contract.match_slots(["Gear 2","Gear_2"],[("Gear 2","Other")])
    def test_both_slot_fields_must_not_disagree_on_original_binding(self):
        for slots in ([("Gear_2","Skin")],[("Skin","Gear_2")],[("Gear 2","Skin")]):
            with self.subTest(slots=slots),self.assertRaises(ValueError):
                contract.match_slots(["Gear 2","Skin"],slots)
        with self.assertRaises(ValueError):
            contract.match_slots(["Gear 2","Outer Shell"],[("Gear_2","Outer_Shell")])
    def test_alias_never_guesses_case_punctuation_or_spacing(self):
        for alias in ("gear_2","GEAR_2","Gear-2","Gear.2","Gear2","Gear__2"," Gear_2","Gear_2 "):
            with self.subTest(alias=alias),self.assertRaises(ValueError):
                contract.match_slots(["Gear 2"],[(alias,"Unrelated")])
    def test_completely_blank_slots_rejected(self):
        with self.assertRaises(ValueError): contract.match_slots(["Skin"],[("","")])


if __name__=="__main__":
    unittest.main()
