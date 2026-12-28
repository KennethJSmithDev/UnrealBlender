"""Pure graph tests for the real exporter with deliberately synthetic node doubles.

These check exporter decisions, not a claim of Blender/Unreal rendering fidelity.
"""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as N
from test_bridge_contract import ROOT, rgba_png, contract

spec=importlib.util.spec_from_file_location("tested_bridge_pbr",ROOT/"blender_addon"/"blender_ue_bridge"/"pbr_export.py")
pbr=importlib.util.module_from_spec(spec)
spec.loader.exec_module(pbr)


def s(value=None, link=None):
    return N(default_value=value,is_linked=link is not None,
             links=[] if link is None else [N(from_node=link[0],from_socket=N(name=link[1]),is_valid=True)])


def scene():
    source=N(type="BSDF_PRINCIPLED",inputs={
        "Base Color":s([.18,.34,.7,1]),"Roughness":s(.28),"Metallic":s(.6),"Alpha":s(.95),
        "Emission Color":s([.5,.25,.125,1]),"Emission Strength":s(2.25),"Normal":s(),
    })
    out=N(type="OUTPUT_MATERIAL",is_active_output=True,inputs={"Surface":s(link=(source,"BSDF"))})
    mat=N(name="Jacket",node_tree=N(nodes=[out,source]))
    return mat,source,out


def image(space="sRGB",output="Color",**kwargs):
    img=N(name="JacketTex",source="FILE",colorspace_settings=N(name=space),alpha_mode="STRAIGHT",filepath="//jacket.png")
    n=N(type="TEX_IMAGE",image=img,projection="FLAT",extension="REPEAT",interpolation="Linear",inputs={"Vector":s()})
    vars(n).update(kwargs)
    return n,output


class ExportGraphTests(unittest.TestCase):
    def setUp(self):
        self.mat,self.shader,self.out=scene()
        self.saved=[]
    def analyse(self,strict=True,uv=None):
        def save(img):
            self.saved.append(img.name)
            return "textures/jacket.png"
        return pbr.analyse_material(self.mat,[("UVMap","UVMap")] if uv is None else uv,save,strict=strict)
    def test_constants_remain_linear(self):
        result,warnings=self.analyse()
        self.assertEqual(warnings,[])
        self.assertEqual(result["base_color"],[.18,.34,.7,1])
        self.assertEqual(result["emissive_color"],[.5,.25,.125])
        self.assertEqual(result["emissive_strength"],2.25)
        self.assertEqual(result["opacity"],.95)
        self.assertEqual(result["textures"],{})
    def test_replaces_unused_socket_constant_with_neutral_texture_factor(self):
        self.shader.inputs["Base Color"]=s(value=[.01,.02,.03,1],link=image())
        actual,warning=self.analyse()
        self.assertFalse(warning)
        self.assertEqual(actual["base_color"],[1,1,1,1])
        self.assertEqual(actual["textures"]["base_color"],{"channel":"rgb","color_space":"sRGB","path":"textures/jacket.png"})
        self.assertEqual(self.saved,["JacketTex"])
    def test_packed_roughness_uses_exact_green(self):
        separate=N(type="SEPARATE_COLOR",mode="RGB",inputs={"Color":s(link=image("Non-Color"))})
        self.shader.inputs["Roughness"]=s(link=(separate,"Green"))
        record,w=self.analyse()
        self.assertFalse(w)
        self.assertEqual(record["textures"]["roughness"]["channel"],"g")
        self.assertEqual(record["roughness"],1.)
    def test_alpha_is_linear_even_on_srgb_source(self):
        self.shader.inputs["Alpha"]=s(link=image("sRGB","Alpha"))
        r,_=self.analyse()
        self.assertEqual(r["textures"]["opacity"]["color_space"],"Linear")
        self.assertEqual(r["textures"]["opacity"]["channel"],"a")
    def test_tangent_normal_valid(self):
        normal=N(type="NORMAL_MAP",space="TANGENT",inputs={"Color":s(link=image("Non-Color")),"Strength":s(1.)})
        self.shader.inputs["Normal"]=s(link=(normal,"Normal"))
        r,_=self.analyse()
        self.assertEqual(r["textures"]["normal"],{"color_space":"Linear","channel":"rgb","path":"textures/jacket.png"})
    def test_identity_mapping_preserves_native_normal_and_original_repeat_sampling(self):
        coord=N(type="UVMAP",uv_map="UVMap",inputs={})
        mapping=N(type="MAPPING",vector_type="POINT",inputs={
            "Vector":s(link=(coord,"UV")), "Location":s((0.,0.,0.)),
            "Rotation":s((0.,0.,0.)), "Scale":s((1.,1.,1.)),
        })
        normal_tex,out=image("Non-Color")
        normal_tex.inputs["Vector"]=s(link=(mapping,"Vector"))
        normal=N(type="NORMAL_MAP",space="TANGENT",inputs={
            "Color":s(link=(normal_tex,out)), "Strength":s(1.),
        })
        self.shader.inputs["Normal"]=s(link=(normal,"Normal"))
        base_tex,out=image()
        base_tex.inputs["Vector"]=s(link=(mapping,"Vector"))
        self.shader.inputs["Base Color"]=s(link=(base_tex,out))
        record,warnings=self.analyse()
        self.assertEqual(warnings,[])
        self.assertEqual(record["textures"]["normal"],{"color_space":"Linear","channel":"rgb","path":"textures/jacket.png"})
        self.assertEqual(record["textures"]["base_color"],{"color_space":"sRGB","channel":"rgb","path":"textures/jacket.png"})
        # Both native paths retain their default repeating sampler, not a
        # finite clamp-to-domain bake, even when UV0 coordinates tile.
        self.assertEqual(len(self.saved),2)
        mapping.inputs["Vector"]=s(link=(N(type="TEX_COORD",inputs={}),"UV"))
        self.assertFalse(self.analyse()[1])
    def test_identity_mapping_does_not_relax_normal_coordinate_or_scalar_rules(self):
        coord=N(type="UVMAP",uv_map="UVMap",inputs={})
        params={"Vector":s(link=(coord,"UV")), "Location":s((0.,0.,0.)),
                "Rotation":s((0.,0.,0.)), "Scale":s((1.,1.,1.))}
        mapping=N(type="MAPPING",vector_type="POINT",inputs=params)
        img,out=image("Non-Color");img.inputs["Vector"]=s(link=(mapping,"Vector"))
        normal=N(type="NORMAL_MAP",space="TANGENT",inputs={"Color":s(link=(img,out)),"Strength":s(1.)})
        self.shader.inputs["Normal"]=s(link=(normal,"Normal"))
        for field,val in (("Location",s((1e-8,0,0))),("Rotation",s((0,0,float("nan")))),
                          ("Scale",s((1.00000001,1,1))),("Scale",s(link=(coord,"UV"))),
                          ("Vector",s()),("Vector",s(link=(coord,"Generated"))),
                          ("Vector",s(link=(mapping,"Vector")))):
            original=params[field];params[field]=val
            try:
                with self.subTest(field=field),self.assertRaises(pbr.UnsupportedGraph):
                    self.analyse()
            finally: params[field]=original
        for item,field,val in ((mapping,"vector_type","TEXTURE"),(coord,"uv_map","UV1"),
                               (normal,"space","OBJECT"),(img.image.colorspace_settings,"name","sRGB")):
            original=getattr(item,field);setattr(item,field,val)
            try:
                with self.subTest(field=field),self.assertRaises(pbr.UnsupportedGraph):
                    self.analyse()
            finally: setattr(item,field,original)
        coord.from_instancer=True
        with self.assertRaises(pbr.UnsupportedGraph):self.analyse()
        coord.from_instancer=False
        normal.inputs["Strength"]=s(.75)
        with self.assertRaises(pbr.UnsupportedGraph):self.analyse()
        normal.inputs["Strength"]=s(1.)
        self.shader.inputs["Roughness"]=s(link=(img,"Color"))
        with self.assertRaisesRegex(pbr.UnsupportedGraph,"luminance"):self.analyse()
    def test_wrong_colorspace_normal_rejected(self):
        normal=N(type="NORMAL_MAP",space="TANGENT",inputs={"Color":s(link=image()),"Strength":s(1.)})
        self.shader.inputs["Normal"]=s(link=(normal,"Normal"))
        with self.assertRaises(ValueError):self.analyse()
    def test_procedural_graph_is_not_reported_as_equivalent(self):
        self.shader.inputs["Base Color"]=s(link=(N(type="TEX_NOISE"),"Color"))
        with self.assertRaises(ValueError):self.analyse(strict=True)
        r,w=self.analyse(strict=False)
        self.assertTrue(w)
        self.assertNotIn("base_color",r["textures"])
    def test_wrong_uv_channel_rejected(self):
        self.shader.inputs["Base Color"]=s(link=image())
        with self.assertRaises(ValueError):self.analyse(uv=[("UVMap","SecondUV")])
    def test_nonunit_normal_strength_rejected(self):
        normal=N(type="NORMAL_MAP",space="TANGENT",inputs={"Color":s(link=image("Non-Color")),"Strength":s(.1)})
        self.shader.inputs["Normal"]=s(link=(normal,"Normal"))
        with self.assertRaises(ValueError):self.analyse()
    def test_dielectric_specular_default_omitted_nondefault_values_preserved(self):
        pure,_=self.analyse()
        self.assertNotIn("dielectric_specular",pure)
        self.shader.inputs.update({"IOR":s(1.5),"Specular IOR Level":s(.5),"Specular Tint":s([1.,1.,1.,1.])})
        pure,_=self.analyse()
        self.assertNotIn("dielectric_specular",pure)
        self.shader.inputs["IOR"]=s(1.4500000476837158)
        actual,w=self.analyse()
        self.assertEqual(w,[])
        self.assertAlmostEqual(actual["dielectric_specular"]["ior"],1.45,places=6)
        self.assertEqual(actual["dielectric_specular"]["level"],.5)
        self.shader.inputs["Specular IOR Level"]=s(.25)
        actual,w=self.analyse()
        self.assertEqual(w,[])
        self.assertEqual(actual["dielectric_specular"]["level"],.25)
        self.shader.inputs["IOR"]=s(1.5)
        actual,w=self.analyse()
        self.assertEqual(actual["dielectric_specular"],{"ior":1.5,"level":.25})
    def test_dielectric_specular_invalid_nonwhite_or_linked_reject_before_bake(self):
        self.shader.inputs.update({"IOR":s(1.5),"Specular IOR Level":s(.5),"Specular Tint":s([1.,1.,1.,1.])})
        for key,bad in [("IOR",s(1.3)),("Specular IOR Level",s(-.01)),("Specular IOR Level",s(1.01)),
                        ("Specular Tint",s([1.,.7,1.,1.])),("IOR",s(link=(N(type="TEX_NOISE"),"Fac"))),
                        ("Specular IOR Level",s(link=(N(type="TEX_NOISE"),"Fac"))),
                        ("Specular IOR Level",s(link=(N(type="VALUE"),"Value"))) ]:
            prior=self.shader.inputs[key]
            with self.subTest(key=key),self.assertRaises(ValueError):
                self.shader.inputs[key]=bad
                pbr.analyse_material(self.mat,[("UVMap","UVMap")],lambda _:self.fail("unexpected save"),
                    bake_texture=lambda *a:self.fail("specular rejection must precede bake"))
            self.shader.inputs[key]=prior

    def test_nonzero_coat_rejected(self):
        self.shader.inputs["Coat Weight"]=s(.3)
        with self.assertRaises(ValueError):self.analyse()
    def test_displacement_is_not_silent(self):
        self.out.inputs["Displacement"]=s(link=(N(type="DISPLACEMENT"),"Displacement"))
        with self.assertRaises(ValueError):self.analyse()
    def _group_passthrough(self, outer, socket_type):
        group_in=N(type="GROUP_INPUT")
        port=N(name="Input",identifier="ingress",type=socket_type)
        internal=s(link=(group_in,"Input"));internal.identifier="egress";internal.type=socket_type
        internal.links[0].from_socket=port
        group_out=N(type="GROUP_OUTPUT",is_active_output=True,inputs={"OtherDisplayName":internal})
        instance=s(outer.default_value)
        instance.is_linked=outer.is_linked;instance.links=outer.links
        instance.identifier="ingress";instance.type=socket_type
        group=N(type="GROUP",inputs={"DifferentInputDisplayName":instance},node_tree=N(nodes=[group_in,group_out],animation_data=None))
        link=s(link=(group,"Output"));link.type=socket_type
        link.links[0].from_socket=N(name="Output",identifier="egress",type=socket_type)
        return group,link
    def test_group_passthrough_uses_actual_instance_socket_default(self):
        group,link=self._group_passthrough(s(.71),"VALUE")
        self.shader.inputs["Roughness"]=link
        result,w=self.analyse()
        self.assertEqual(result["roughness"],.71)
        self.assertEqual(w,[])
    def test_nested_group_image_uses_outer_link_and_exact_ids(self):
        tex,out=image()
        external=s(link=(tex,out))
        external.links[0].from_socket.type="RGBA"
        _,inner=self._group_passthrough(external,"RGBA")
        _,outer=self._group_passthrough(inner,"RGBA")
        self.shader.inputs["Base Color"]=outer
        r,w=self.analyse()
        self.assertFalse(w)
        self.assertEqual(r["textures"]["base_color"]["channel"],"rgb")
        self.assertEqual(self.saved,["JacketTex"])
    def test_animated_group_or_socket_coercion_fails_strict(self):
        group,link=self._group_passthrough(s(.8),"VALUE")
        self.shader.inputs["Roughness"]=link
        group.node_tree.animation_data=N(action="Animated")
        with self.assertRaisesRegex(ValueError,"animated"): self.analyse()
        group.node_tree.animation_data=None
        link.type="RGBA"
        with self.assertRaisesRegex(ValueError,"implicit socket conversion"): self.analyse()
    def test_opt_in_bake_fallback_and_neutral_factor(self):
        self.shader.inputs["Base Color"]=s(value=[.12,.2,.4,1],link=(N(type="TEX_NOISE"),"Color"))
        baked={"path":"textures/baked.png","channel":"rgb","color_space":"sRGB","addressing":"clamp"}
        calls=[]
        def bake(*args):calls.append(args);return dict(baked)
        r,w=pbr.analyse_material(self.mat,[("UVMap","UVMap")],lambda image:self.fail("attempted to save procedural directly"),bake_texture=bake)
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0][0],self.mat)
        self.assertEqual(calls[0][2],"base_color")
        self.assertEqual(r["base_color"],[1.,1.,1.,1.])
        self.assertEqual(r["textures"]["base_color"],baked)
        self.assertRegex(" ".join(w),r"UV0 texture snapshot")
    def test_bake_never_replaces_supported_direct_texture(self):
        calls=[]
        self.shader.inputs["Base Color"]=s(link=image())
        r,w=pbr.analyse_material(self.mat,[("UVMap","UVMap")],lambda image:"textures/direct.png",
            bake_texture=lambda *a: calls.append(a))
        self.assertEqual(calls,[])
        self.assertEqual(r["textures"]["base_color"]["path"],"textures/direct.png")
        self.assertEqual(w,[])
    def test_bake_advanced_shader_normal_and_nonstrict_fail_closed(self):
        self.shader.inputs["Base Color"]=s(link=(N(type="TEX_NOISE"),"Color"))
        def bake(*a):self.fail("unsupported material should fail before requesting a bake")
        self.shader.inputs["Coat Weight"]=s(.3)
        with self.assertRaises(ValueError):
            pbr.analyse_material(self.mat,[("UVMap","UVMap")],lambda i:"textures/direct.png",bake_texture=bake)
        del self.shader.inputs["Coat Weight"]
        with self.assertRaisesRegex(ValueError,"strict"):
            pbr.analyse_material(self.mat,[("UVMap","UVMap")],lambda i:"textures/direct.png",strict=False,bake_texture=bake)
        self.shader.inputs["Base Color"]=s([.12,.2,.4,1])
        self.shader.inputs["Normal"]=s(link=(N(type="TEX_NOISE"),"Color"))
        with self.assertRaises(ValueError):
            pbr.analyse_material(self.mat,[("UVMap","UVMap")],lambda i:"textures/direct.png",bake_texture=bake)
    def test_importer_admits_actual_exporter_record(self):
        self.shader.inputs["Base Color"]=s(link=image())
        record,warnings=self.analyse()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"textures").mkdir()
            (root/"textures"/"jacket.png").write_bytes(rgba_png())
            (root/"scene.fbx").write_text("; offline graph-contract fixture")
            doc=dict(schema_version=1,mesh_type="static",materials=[record],warnings=warnings,fbx="scene.fbx")
            path=root/"manifest.json";path.write_text(json.dumps(doc),encoding="utf-8")
            result=contract.prepare_bundle(path)
            self.assertEqual(result["manifest"]["materials"],[record])


if __name__=="__main__":
    unittest.main()
