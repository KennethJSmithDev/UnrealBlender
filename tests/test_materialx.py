"""Offline MaterialX USDShade normalization planner tests (no engine required)."""
from __future__ import annotations
import copy
import hashlib
import importlib.util
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_bridge_contract import rgba_png
import bridge_materialx as mx

GRAPH="/root/Materials/Skin/Graph"

def prim(name):
    return GRAPH+"/"+name

def output(name):
    return GRAPH+".outputs:"+name

def shader_output(name):
    return prim(name)+".outputs:out"


class SharedSourcePlannerTests(unittest.TestCase):
    def setUp(self):
        self.outputs={
            output("C"):{"source":shader_output("C"),"type":"vector3f"},
            output("A"):{"source":shader_output("A"),"type":"float"},
            output("D"):{"source":shader_output("D"),"type":"color3f"},
            output("B"):{"source":shader_output("B"),"type":"color3f"},
        }
        self.upstream={prim("D"):[],prim("A"):[],prim("B"):[prim("A")],prim("C"):[prim("B")]}
    def plan(self):
        return mx.plan_output_wrappers(GRAPH,self.outputs,self.upstream)
    def test_only_duplicate_transitive_output_sources_are_wrapped(self):
        before=(copy.deepcopy(self.outputs),copy.deepcopy(self.upstream))
        actual=self.plan()
        self.assertEqual([x["graph_output"] for x in actual],[output("A"),output("B")])
        expected={
            output("A"):(shader_output("A"),"ND_dot_float","float"),
            output("B"):(shader_output("B"),"ND_dot_color3","color3f"),
        }
        for c in actual:
            src,definition,kind=expected[c["graph_output"]]
            self.assertEqual((c["old_source"],c["node_def"],c["type"]),(src,definition,kind))
            self.assertTrue(c["identity_node"].startswith(GRAPH+"/"))
            self.assertEqual(c["new_source"],c["identity_node"]+".outputs:out")
        self.assertEqual(len({c["identity_node"] for c in actual}),2)
        self.assertEqual((self.outputs,self.upstream),before)
        self.assertEqual(actual,mx.plan_output_wrappers(GRAPH,dict(reversed(list(self.outputs.items()))),
                                                         dict(reversed(list(self.upstream.items())))))
    def test_wrapper_type_vector3_float3_is_exact_and_no_change_for_independent_outputs(self):
        for typ in ("float3","vector3f"):
            with self.subTest(typ=typ):
                self.outputs[output("A")]["type"]=typ
                c=self.plan()[0]
                self.assertEqual(c["node_def"],"ND_dot_vector3");self.assertEqual(c["type"],typ)
        self.upstream={p:[] for p in self.upstream}
        self.assertEqual(self.plan(),[])
    def test_multiple_outputs_with_same_node_source_each_get_own_identity(self):
        self.outputs={output("First"):{"source":shader_output("A"),"type":"float"},
                      output("Second"):{"source":shader_output("A"),"type":"float"}}
        self.upstream={prim("A"):[]}
        plan=self.plan()
        self.assertEqual(len(plan),2)
        self.assertEqual({c["old_source"] for c in plan},{shader_output("A")})
        self.assertEqual(len({c["identity_node"] for c in plan}),2)
    def test_collision_is_rejected_not_overwritten(self):
        collision=self.plan()[0]["identity_node"]
        with self.assertRaises(ValueError):
            mx.plan_output_wrappers(GRAPH,self.outputs,self.upstream,[collision])
    def test_foreign_dangling_cycle_and_malformed_output_reject(self):
        valid=copy.deepcopy(self.upstream)
        for p,deps in [
            (prim("A"),[prim("A")]),(prim("A"),[prim("C")]),
            (prim("B"),[prim("Missing")]),(prim("B"),["/SomeOther/Graph/Shader"])]:
            with self.subTest(deps=deps):
                self.upstream=copy.deepcopy(valid);self.upstream[p]=deps
                with self.assertRaises(ValueError):self.plan()
        self.upstream=valid
        original=copy.deepcopy(self.outputs)
        for bad in ("/header/Other.out","/Other/Graph/A.outputs:out",prim("Missing")+".outputs:out",None):
            with self.subTest(bad=bad):
                self.outputs=copy.deepcopy(original);self.outputs[output("A")]["source"]=bad
                with self.assertRaises(ValueError):self.plan()
        self.outputs=original
        self.outputs["/Other/Graph.outputs:Foreign"]={"source":shader_output("A"),"type":"float"}
        with self.assertRaises(ValueError):self.plan()
    def test_unsupported_affected_type_fails_instead_of_approximating(self):
        self.outputs[output("D")]["type"]="unsupported_unaffected"
        self.assertEqual(len(self.plan()),2)
        self.outputs[output("A")]["type"]="matrix4d"
        with self.assertRaises(ValueError):self.plan()


class MaterialDiagnosticsTests(unittest.TestCase):
    def test_explicit_color_space_aliases_and_unknowns_are_not_guessed(self):
        for value in ("srgb_texture","sRGB","srgb"):
            self.assertEqual(mx.classify_texture_space(value),"sRGB")
        for value in ("lin_rec709","raw","none","Linear","linear"):
            self.assertEqual(mx.classify_texture_space(value),"Linear")
        for value in (None,"","ACEScg","scene_linear","normal.png","Gamma22","sRGB approximate"):
            with self.subTest(value=value):self.assertIsNone(mx.classify_texture_space(value))
    def test_texture_plan_retains_conflicting_unknown_and_explicit_transform_states(self):
        rows=[
            {"asset":"textures/a.png","node":"A","declared_space":"srgb_texture"},
            {"asset":"textures/a.png","node":"B","declared_space":"sRGB"},
            {"asset":"textures/normal.png","node":"C","declared_space":None},
            {"asset":"textures/mixed.png","node":"D","declared_space":"lin_rec709"},
            {"asset":"textures/mixed.png","node":"E","declared_space":"sRGB"},
            {"asset":"textures/explicit.png","node":"F","declared_space":"sRGB","explicit_transform":True},
        ]
        before=copy.deepcopy(rows);actual=mx.plan_texture_spaces(rows)
        self.assertEqual(actual["textures/a.png"],{"state":"declared","expected_space":"sRGB","nodes":["A","B"]})
        self.assertEqual(actual["textures/normal.png"]["state"],"unknown_or_mixed_source_space")
        self.assertEqual(actual["textures/mixed.png"]["state"],"conflicting_source_space")
        self.assertEqual(actual["textures/explicit.png"]["state"],"explicit_color_transform_unqualified")
        for key in ("textures/normal.png","textures/mixed.png","textures/explicit.png"):
            self.assertIsNone(actual[key]["expected_space"])
        self.assertEqual(rows,before)
    def test_inactive_and_multiple_lobes_are_diagnostics_only(self):
        weights={"transmission_weight":0.,"subsurface_weight":.3,"coat_weight":.4,"fuzz_weight":0.}
        con={"transmission_color","coat_weight"}
        before=(copy.deepcopy(weights),set(con));got=mx.diagnose_openpbr(weights,con)
        self.assertEqual({r["code"] for r in got},{"inactive_transmission_color_binding","multiple_active_or_dynamic_lobes"})
        multi=next(r for r in got if r["code"]=="multiple_active_or_dynamic_lobes")
        self.assertEqual(set(multi["lobes"]),{"subsurface_weight","coat_weight"})
        self.assertEqual((weights,con),before)
        self.assertEqual(mx.diagnose_openpbr({"transmission_weight":0., "coat_weight":0.},set()),[])
        dynamic=mx.diagnose_openpbr({"transmission_weight":0., "coat_weight":.4},
                  {"transmission_weight","transmission_color"})
        self.assertNotIn("inactive_transmission_color_binding",{r["code"] for r in dynamic})
        self.assertEqual(dynamic[0]["code"],"multiple_active_or_dynamic_lobes")

    def test_safe_relative_texture_references_not_external_or_unsupported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();(root/"textures").mkdir()
            good=root/"textures"/"Sample.png";good.write_bytes(rgba_png())
            (root/"textures"/"empty.png").write_bytes(b"")
            (root/"textures"/"bad.usda").write_bytes(b"#usda 1.0")
            p,src=mx._safe_asset(root,"textures/Sample.png")
            self.assertEqual(p.as_posix(),"textures/Sample.png");self.assertEqual(src,good)
            for invalid in ("../outside.png","textures/../../outside.png",str(good), "C:/outside.png",
                            "//host/share/file.png","textures\\Sample.png","textures/missing.png",
                            "textures/empty.png","textures/bad.usda","textures/Sample.png:stream"):
                with self.subTest(invalid=invalid),self.assertRaises((ValueError,OSError)):
                    mx._safe_asset(root,invalid)


class OptionalUSDRoundtripTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.source=self.root/"source.usda"
        self.out=self.root/"derivative"
        self.usda = """#usda 1.0
def Scope "root" {
    def Scope "Materials" {
        def Material "Skin" {
            def NodeGraph "Graph" {
                float outputs:A.connect = </root/Materials/Skin/Graph/A.outputs:out>
                float outputs:B.connect = </root/Materials/Skin/Graph/B.outputs:out>
                def Shader "A" {
                    uniform token info:id = "ND_constant_float"
                    float inputs:value = 0.2
                    float outputs:out
                }
                def Shader "B" {
                    uniform token info:id = "ND_add_float"
                    float inputs:in1.connect = </root/Materials/Skin/Graph/A.outputs:out>
                    float inputs:in2 = 0.3
                    float outputs:out
                }
                def Shader "Texture" {
                    uniform token info:id = "ND_image_color3"
                    asset inputs:file = @textures/sample.png@
                    color3f outputs:out
                }
            }
        }
    }
}
"""
        self.source.write_text(self.usda,encoding="utf8")
        (self.root/"textures").mkdir()
        self.texture=self.root/"textures"/"sample.png"
        self.texture.write_bytes(rgba_png())

    def test_optional_dependency_fails_before_destination_or_source_mutation(self):
        before=self.source.read_bytes()
        with patch.dict(sys.modules,{"pxr":None}):
            with self.assertRaises((RuntimeError,ImportError,ValueError)):
                mx.normalize_usda(self.source,self.out)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.source.read_bytes(),before)

    @unittest.skipUnless(importlib.util.find_spec("pxr"),"optional USD pxr runtime is not installed")
    def test_actual_usd_derivative_one_wrapper_unaffected_values_and_texture_bytes(self):
        from pxr import Usd
        before=self.source.read_bytes();texture=self.texture.read_bytes()
        result=mx.normalize_usda(self.source,self.out)
        self.assertEqual(result["state"],"normalized_usda_private_candidate")
        self.assertEqual(result["native_import"],"not_run")
        self.assertEqual(result["source_sha256"],hashlib.sha256(before).hexdigest())
        self.assertEqual(len(result["changes"]),1)
        self.assertEqual(result["textures"]["textures/sample.png"],hashlib.sha256(texture).hexdigest())
        self.assertEqual(self.source.read_bytes(),before)
        self.assertEqual(self.texture.read_bytes(),texture)
        derivatives=list(self.out.glob("*.usda"))
        self.assertEqual(len(derivatives),1)
        self.assertEqual((self.out/"textures"/"sample.png").read_bytes(),texture)
        old=Usd.Stage.Open(str(self.source));new=Usd.Stage.Open(str(derivatives[0]))
        old_a=old.GetAttributeAtPath(output("A")).GetConnections()
        new_a=new.GetAttributeAtPath(output("A")).GetConnections()
        self.assertEqual(len(new_a),1)
        self.assertNotEqual(new_a,old_a)
        expected_node=str(new_a[0].GetPrimPath())
        self.assertEqual(new.GetAttributeAtPath(expected_node+".inputs:in").GetConnections(),old_a)
        for path in (output("B"),prim("B")+".inputs:in1"):
            self.assertEqual(new.GetAttributeAtPath(path).GetConnections(),old.GetAttributeAtPath(path).GetConnections())
        self.assertEqual(new.GetAttributeAtPath(prim("A")+".inputs:value").Get(),old.GetAttributeAtPath(prim("A")+".inputs:value").Get())
        artifact=derivatives[0].read_bytes()
        with self.assertRaises((FileExistsError,RuntimeError,ValueError)):
            mx.normalize_usda(self.source,self.out)
        self.assertEqual(derivatives[0].read_bytes(),artifact)

    @unittest.skipUnless(importlib.util.find_spec("pxr"),"optional USD pxr runtime is not installed")
    def test_unsafe_texture_reference_fails_without_publishing_derivative(self):
        self.source.write_text(self.usda.replace("@textures/sample.png@","@../outside.png@"),encoding="utf8")
        before=self.source.read_bytes()
        with self.assertRaises((ValueError,RuntimeError,OSError)):
            mx.normalize_usda(self.source,self.out)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.source.read_bytes(),before)


if __name__=="__main__":unittest.main()
