"""Offline inspection of graph wiring and repeat checks using Unreal API spies.

Spies record actual importer requests; they do not simulate rendering or a real
FBX import. Engine qualification is a separate gate.
"""
from pathlib import Path
import json
import sys
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch
from test_bridge_contract import material, manifest
import blender_ue_bridge as bridge

class UObject:
    next_id=0
    def __init__(self,path=None):
        UObject.next_id+=1
        self.path=path or f"/Mock/{type(self).__name__}_{UObject.next_id}"
        self.props={}
    def get_path_name(self): return self.path
    def set_editor_property(self,k,v): self.props[k]=v
    def get_editor_property(self,k):return self.props[k]

def fbx_ui():
    opt=UObject();opt.props.update(skeletal_mesh_import_data=UObject(),anim_sequence_import_data=UObject())
    return opt

class Constant(UObject):pass
class Vector(UObject):pass
class Sample(UObject):pass
class Multiply(UObject):pass
class Material(UObject):pass
class Texture(UObject):pass
class StaticMesh(UObject):pass
class SkeletalMesh(UObject):pass

class Lib:
    def __init__(self):self.assets={};self.saves=[];self.dirs=set()
    def save_loaded_asset(self,obj,only_if_is_dirty=False):
        self.assets[obj.path]=obj;self.saves.append(obj.path);return True
    def does_asset_exist(self,path):return path in self.assets
    def load_asset(self,path):return self.assets.get(path)
    def does_directory_exist(self,path):return path in self.dirs
    def make_directory(self,path):self.dirs.add(path);return True
    def list_assets(self,path,recursive=True,include_folder=False):return sorted(p for p in self.assets if p.startswith(path+'/'))

class Tools:
    def create_asset(self,name,folder,cls,factory):return cls(folder+"/"+name+"."+name)

class MEL:
    def __init__(self):self.created=[];self.connections=[];self.properties={};self.recompiled=[];self.material_usage_calls=[];self.events=[]
    def create_material_expression(self,mat,cls,x,y):
        e=cls();self.created.append(e);return e
    def connect_material_expressions(self,src,out,dst,inp):
        self.connections.append((src,out,dst,inp));return True
    def connect_material_property(self,node,port,prop):
        self.properties[prop]=(node,port);return True
    def get_material_property_input_node(self,mat,prop):return self.properties[prop][0]
    def recompile_material(self,mat):self.recompiled.append(mat);self.events.append(("compile",mat))
    def has_material_usage(self,mat,flag):return mat.props.get("used_with_skeletal_mesh",False)
    def set_base_material_usage(self,mat,flag,value):
        self.material_usage_calls.append((mat,flag,value));self.events.append(("usage",mat));mat.props["used_with_skeletal_mesh"]=value

class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tools=Tools();self.lib=Lib();self.mel=MEL()
        self.u=N(EditorAssetLibrary=self.lib,MaterialEditingLibrary=self.mel,Material=Material,MaterialFactoryNew=object,
            MaterialExpressionConstant=Constant,MaterialExpressionConstant3Vector=Vector,MaterialExpressionTextureSample=Sample,
            MaterialExpressionMultiply=Multiply,MaterialProperty=N(**{s:s for s in ['MP_BASE_COLOR','MP_OPACITY','MP_OPACITY_MASK','MP_NORMAL','MP_EMISSIVE_COLOR','MP_ROUGHNESS','MP_METALLIC','MP_SPECULAR']}),
            MaterialSamplerType=N(SAMPLERTYPE_COLOR="color",SAMPLERTYPE_LINEAR_COLOR="linear",SAMPLERTYPE_NORMAL="normal"),
            Texture2D=Texture,TextureAddress=N(TA_WRAP="wrap",TA_CLAMP="clamp"),TextureCompressionSettings=N(TC_NORMALMAP="normalmap",TC_DEFAULT="default",TC_MASKS="masks"),
            BlendMode=N(BLEND_TRANSLUCENT="translucent",BLEND_MASKED="masked",BLEND_OPAQUE="opaque"),
            TranslucencyLightingMode=N(TLM_SURFACE_PER_PIXEL_LIGHTING="surface"),LinearColor=lambda *c:tuple(c),
            StaticMesh=StaticMesh,SkeletalMesh=SkeletalMesh,
            MaterialUsage=N(MATUSAGE_SKELETAL_MESH="skeletal"))
        self.root="/Game/Bridge/B_012345"
    def native(self,u,tools,source,out,options=None):return [Texture(out+"/Tex.Tex")]

    def test_linear_constant_graph_and_emissive_strength(self):
        r=material();r["emissive_color"]=[.2,.4,.8];r["emissive_strength"]=2.5
        m=bridge._build_material(self.u,self.tools,self.root,r,{}, {})
        self.assertEqual(self.mel.properties["MP_BASE_COLOR"][0].props["constant"],(.18,.4,.9,1.))
        self.assertEqual(self.mel.properties["MP_EMISSIVE_COLOR"][0].props["constant"],(.5,1.,2.,1.))
        self.assertNotIn("MP_OPACITY",self.mel.properties)
        self.assertEqual(self.mel.recompiled,[m])

    def test_dielectric_specular_graph_uses_named_ue_property_and_exact_scalar(self):
        r=material()
        m=bridge._build_material(self.u,self.tools,self.root,r,{}, {})
        self.assertNotIn("MP_SPECULAR",self.mel.properties)
        r["dielectric_specular"]={"ior":1.45,"level":.37}
        m=bridge._build_material(self.u,self.tools,self.root,r,{}, {})
        expr,port=self.mel.properties["MP_SPECULAR"]
        self.assertIsInstance(expr,Constant)
        self.assertEqual(port,"")
        expected=((1.45-1)/(1.45+1))**2*2*.37/.08
        self.assertAlmostEqual(expr.props["r"],expected,places=10)

    def test_skeletal_usage_enabled_before_compile_and_verified_repeat(self):
        m=bridge._build_material(self.u,self.tools,self.root,material(),{}, {},skeletal=True)
        self.assertEqual(self.mel.material_usage_calls,[(m,"skeletal",True)])
        self.assertEqual(self.mel.events,[("usage",m),("compile",m)])
        # A material whose enable API did nothing cannot claim preparation.
        self.mel.set_base_material_usage=lambda *a:None
        with self.assertRaisesRegex(RuntimeError,"usage flag did not persist"):
            bridge._build_material(self.u,self.tools,self.root,material(),{}, {},skeletal=True)
        self.assertEqual(self.lib.saves,[m.path])
    def test_skeletal_usage_legacy_graph_api_never_changes_parent(self):
        # Old stock graph-only route can use the Material property; absent MO
        # capability must not create false-positive usage on an instance.
        from bridge_usage import enable_skeletal_usage
        m=Material();m.props["used_with_skeletal_mesh"]=False
        old=N(Material=Material,MaterialEditingLibrary=N())
        enable_skeletal_usage(old,m)
        self.assertTrue(m.props["used_with_skeletal_mesh"])

    def test_shader_compile_error_stops_before_save(self):
        self.mel.recompile_material=lambda mat:["mock shader error"]
        with self.assertRaisesRegex(RuntimeError,"(?i)compil"):
            bridge._build_material(self.u,self.tools,self.root,material(),{}, {})
        self.assertEqual(self.lib.saves,[])
    def test_srgb_color_noncolor_channels_and_tangent_handedness(self):
        r=material();r.update(base_color=[1]*4,roughness=1.,metallic=1.,opacity=1.)
        uri="textures/shared.png"; files={uri:Path("shared.png")}
        r["textures"]={role:dict(path=uri,channel=chan,color_space=space) for role,chan,space in [
            ("base_color","rgb","sRGB"),("roughness","g","Linear"),("metallic","b","Linear"),("opacity","a","Linear"),("normal","rgb","Linear")]}
        cache={}
        with patch.object(bridge,"_native_import",side_effect=self.native) as imp:
            m=bridge._build_material(self.u,self.tools,self.root,r,files,cache)
        self.assertEqual(m.props["blend_mode"],"translucent")
        # Same physical bytes but three distinct Unreal texture regimes.
        self.assertEqual(imp.call_count,3)
        pin=self.mel.properties
        for key,role,channel in [("MP_BASE_COLOR","color","RGB"),("MP_ROUGHNESS","linear","G"),("MP_METALLIC","linear","B"),
                                  ("MP_OPACITY","linear","A"),("MP_NORMAL","normal","RGB")]:
            expr,port=pin[key];self.assertIsInstance(expr,Sample)
            self.assertEqual(port,channel)
            self.assertEqual(expr.props["sampler_type"],role)
            tex=expr.props["texture"]
            self.assertEqual(tex.props["srgb"],role=="color")
            if role=="normal":
                self.assertTrue(tex.props["flip_green_channel"]);self.assertEqual(tex.props["compression_settings"],"normalmap")

    def test_explicit_masked_two_sided_graph_readback(self):
        r=material();r["opacity"]=.75
        r["surface_profile"]={"blend_mode":"masked","two_sided":True,"opacity_mask_clip":.4}
        r["textures"]={"opacity":{"path":"textures/a.png","channel":"a","color_space":"Linear"}}
        with patch.object(bridge,"_native_import",side_effect=self.native):
            m=bridge._build_material(self.u,self.tools,self.root,r,{"textures/a.png":Path("a.png")},{})
        self.assertEqual(m.props["blend_mode"],"masked")
        self.assertTrue(m.props["two_sided"])
        self.assertAlmostEqual(m.props["opacity_mask_clip_value"],.4)
        self.assertIsInstance(self.mel.properties["MP_OPACITY_MASK"][0],Multiply)
        self.assertNotIn("MP_OPACITY",self.mel.properties)
        self.assertNotIn("translucency_lighting_mode",m.props)
        bridge._verify_surface_profile(self.u,m,r["surface_profile"])
        m.props["two_sided"]=False
        with self.assertRaisesRegex(RuntimeError,"two-sided"):
            bridge._verify_surface_profile(self.u,m,r["surface_profile"])

    def test_addressing_separates_texture_cache_and_preserves_native_settings(self):
        r=material();r.update(base_color=[1]*4,roughness=1.,metallic=1.)
        uri="textures/shared.png";files={uri:Path("shared.png")}
        r["textures"]={
            "roughness":{"path":uri,"channel":"g","color_space":"Linear"},
            "metallic":{"path":uri,"channel":"b","color_space":"Linear","addressing":"wrap"},
            "normal":{"path":uri,"channel":"rgb","color_space":"Linear","addressing":"clamp"},
        }
        cache={}
        with patch.object(bridge,"_native_import",side_effect=self.native) as imp:
            bridge._build_material(self.u,self.tools,self.root,r,files,cache)
            repeat=dict(r);repeat["textures"]=dict(r["textures"])
            repeat["textures"]["metallic"]=dict(repeat["textures"]["metallic"],addressing="clamp")
            bridge._build_material(self.u,self.tools,self.root,repeat,files,cache)
        self.assertEqual(imp.call_count,3)  # wrap packed, clamp normal, clamp linear
        for prop,expected in [("MP_ROUGHNESS","wrap"),("MP_METALLIC","clamp"),("MP_NORMAL","clamp")]:
            tex=self.mel.properties[prop][0].props["texture"]
            self.assertEqual(tex.props["address_x"],expected)
            self.assertEqual(tex.props["address_y"],expected)
        self.assertTrue(self.mel.properties["MP_NORMAL"][0].props["texture"].props["flip_green_channel"])
        self.assertNotIn("flip_green_channel",self.mel.properties["MP_METALLIC"][0].props["texture"].props)

    def test_repeat_refuses_missing_asset_and_changed_slot_assignment(self):
        mat=Material(self.root+"/Materials/Jacket.Jacket")
        mesh=SkeletalMesh(self.root+"/Geometry/Char.Char")
        row=UObject();row.props=dict(imported_material_slot_name="Jacket",material_slot_name="Jacket",material_interface=mat)
        mesh.props["materials"]=[row];mesh.props["skeleton"]=UObject()
        self.lib.assets.update({mesh.path:mesh,mat.path:mat})
        receipt=dict(state="imported",asset_root=self.root,digest="0"*64,materials={"Jacket":mat.path},
                     assets=[mat.path,mesh.path],mesh_slots={mesh.path:["Jacket"]},mesh_type="skeletal")
        result=bridge._verify_repeat(self.u,receipt,self.root,"0"*64,["Jacket"],"skeletal")
        self.assertEqual(result["state"],"already_imported");self.assertFalse(self.lib.saves)
        receipt["skeletal_material_usage"]=True
        with self.assertRaisesRegex(RuntimeError,"Skeletal material usage changed"):
            bridge._verify_repeat(self.u,receipt,self.root,"0"*64,["Jacket"],"skeletal")
        mat.props["used_with_skeletal_mesh"]=True
        self.assertEqual(bridge._verify_repeat(self.u,receipt,self.root,"0"*64,["Jacket"],"skeletal")["state"],"already_imported")
        row.props["material_interface"]=Material("/Game/User/HandEdited.HandEdited")
        with self.assertRaises(RuntimeError):bridge._verify_repeat(self.u,receipt,self.root,"0"*64,["Jacket"],"skeletal")
        row.props["material_interface"]=mat
        del self.lib.assets[mat.path]
        with self.assertRaises(RuntimeError):bridge._verify_repeat(self.u,receipt,self.root,"0"*64,["Jacket"],"skeletal")

    def test_repeat_refuses_class_or_skeleton_changes(self):
        mat=Material(self.root+"/Materials/Jacket.Jacket")
        mesh=SkeletalMesh(self.root+"/Geometry/Char.Char")
        row=UObject();row.props=dict(imported_material_slot_name="Jacket",material_slot_name="Jacket",material_interface=mat)
        mesh.props["materials"]=[row];mesh.props["skeleton"]=UObject()
        self.lib.assets.update({mesh.path:mesh,mat.path:mat})
        receipt=dict(state="imported",asset_root=self.root,digest="0"*64,materials={"Jacket":mat.path},
                     assets=[mat.path,mesh.path],mesh_slots={mesh.path:["Jacket"]},mesh_type="skeletal")
        with self.assertRaises(RuntimeError):bridge._verify_repeat(self.u,receipt,self.root,"0"*64,["Jacket"],"static")
        mesh.props["skeleton"]=None
        with self.assertRaises(RuntimeError):bridge._verify_repeat(self.u,receipt,self.root,"0"*64,["Jacket"],"skeletal")
        changed=StaticMesh(mesh.path);changed.props["static_materials"]=[row]
        self.lib.assets[mesh.path]=changed
        with self.assertRaises(RuntimeError):bridge._verify_repeat(self.u,receipt,self.root,"0"*64,["Jacket"],"skeletal")

    def _simulate_import(self, declared, native_class, has_skeleton=True):
        # Host boundary spy: confirms native FBX flags and post-import safeguards.
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"manifest.json"
            doc=manifest(); doc["mesh_type"]=declared
            path.write_text(json.dumps(doc),encoding="utf8")
            (path.parent/"scene.fbx").write_bytes(b"offline native-call stub")
            self.u.Paths=N(convert_relative_path_to_full=lambda x:x,project_saved_dir=lambda:tmp+"/Saved")
            self.u.AssetToolsHelpers=N(get_asset_tools=lambda:self.tools)
            self.u.FbxImportUI=fbx_ui
            self.u.FBXImportType=N(FBXIT_STATIC_MESH="static",FBXIT_SKELETAL_MESH="skeletal")
            self.u.log=self.u.log_warning=self.u.log_error=lambda _:None
            self.native_flags=None
            def actual(u,tools,source,out,options=None):
                self.native_flags=dict(options.props)
                mesh=native_class(out+"/Model.Model")
                row=UObject();row.props.update(imported_material_slot_name="Jacket",material_slot_name="Jacket",material_interface=None)
                if native_class is SkeletalMesh:
                    mesh.props.update(materials=[row],skeleton=UObject() if has_skeleton else None)
                else: mesh.props["static_materials"]=[row]
                self.lib.assets[mesh.path]=mesh
                return [mesh]
            with patch.dict(sys.modules,{"unreal":self.u}), patch.object(bridge,"_native_import",side_effect=actual):
                return bridge.import_bundle(path)

    def test_skeletal_import_flags_and_class_mismatch_fail_closed(self):
        with self.assertRaisesRegex(RuntimeError,"mesh type"):self._simulate_import("skeletal",StaticMesh)
        self.assertEqual(self.native_flags["mesh_type_to_import"],"skeletal")
        self.assertTrue(self.native_flags["import_as_skeletal"])
        self.assertFalse(self.native_flags["automated_import_should_detect_type"])
        self.assertEqual(self.lib.saves,[])

    def test_missing_skeleton_fails_before_material_assignment(self):
        with self.assertRaisesRegex(RuntimeError,"skeleton"):self._simulate_import("skeletal",SkeletalMesh,False)
        self.assertEqual(self.lib.saves,[])

    def test_static_import_declares_static_and_records_receipt(self):
        receipt=self._simulate_import("static",StaticMesh)
        self.assertFalse(self.native_flags["import_as_skeletal"])
        self.assertEqual(self.native_flags["mesh_type_to_import"],"static")
        self.assertEqual(receipt["mesh_type"],"static")
        self.assertEqual(receipt["state"],"imported")
        self.assertFalse(receipt["skeletal_material_usage"])
        self.assertEqual(self.mel.material_usage_calls,[])

    def test_skeletal_import_declares_skeletal_and_records_receipt(self):
        receipt=self._simulate_import("skeletal",SkeletalMesh)
        self.assertTrue(self.native_flags["import_as_skeletal"])
        self.assertEqual(self.native_flags["mesh_type_to_import"],"skeletal")
        self.assertEqual(receipt["mesh_type"],"skeletal")
        self.assertEqual(receipt["state"],"imported")

    def _backend_fixture(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)/"manifest.json"
        path.write_text(json.dumps(manifest()),encoding="utf8")
        (path.parent/"scene.fbx").write_bytes(b"; offline FBX orchestration spy")
        self.u.Paths=N(convert_relative_path_to_full=lambda x:x,project_saved_dir=lambda:tmp.name+"/Saved")
        self.u.AssetToolsHelpers=N(get_asset_tools=lambda:self.tools)
        self.u.FbxImportUI=fbx_ui
        self.u.FBXImportType=N(FBXIT_STATIC_MESH="static",FBXIT_SKELETAL_MESH="skeletal")
        self.u.log=self.u.log_warning=self.u.log_error=lambda _:None
        def actual(u,tools,source,out,options=None):
            mesh=StaticMesh(out+"/Model.Model")
            row=UObject();row.props.update(imported_material_slot_name="Jacket",material_slot_name="Jacket",material_interface=None)
            mesh.props["static_materials"]=[row]
            self.lib.assets[mesh.path]=mesh
            return [mesh]
        return path,actual

    def test_unsupported_native_backend_fallback_before_any_mutation(self):
        path,actual=self._backend_fixture()
        def preflight_fail(bundle):
            self.assertEqual(self.lib.dirs,set())
            self.assertEqual(self.lib.assets,{})
            self.assertFalse((path.parent/"Saved").exists())
            raise bridge.native.UnsupportedCompanion("incompatible channels")
        with patch.dict(sys.modules,{"unreal":self.u}),            patch.object(bridge,"_native_import",side_effect=actual) as fbx,            patch.object(bridge.native,"plan_companion",side_effect=preflight_fail),            patch.object(bridge.native,"import_companion",side_effect=AssertionError("native should not run")):
            got=bridge.import_bundle(path,material_backend="native_gltf")
            self.assertEqual(got["material_backend_requested"],"native_gltf")
            self.assertEqual(got["material_backend"],"graph")
            self.assertIn("before mutation",got["material_backend_note"])
            self.assertEqual(fbx.call_count,1)
            self.assertNotIn("native_source",got)
            again=bridge.import_bundle(path,material_backend="graph")
            self.assertEqual(again["state"],"already_imported")
            self.assertEqual(again["material_backend_requested"],"native_gltf")
            self.assertEqual(fbx.call_count,1)

    def test_native_optional_specular_falls_back_before_mutation(self):
        path,actual=self._backend_fixture()
        doc=manifest();doc["materials"][0]["dielectric_specular"]={"ior":1.45,"level":.6}
        path.write_text(json.dumps(doc),encoding="utf8")
        with patch.dict(sys.modules,{"unreal":self.u}),            patch.object(bridge,"_native_import",side_effect=actual) as fbx,            patch.object(bridge.native,"setup_interchange",side_effect=AssertionError("native preflight must reject unqualified extension before native setup")):
            out=bridge.import_bundle(path,material_backend="native_gltf")
        self.assertEqual(fbx.call_count,1)
        self.assertEqual(out["material_backend"],"graph")
        self.assertIn("before mutation",out["material_backend_note"])
        self.assertIn("MP_SPECULAR",self.mel.properties)
    def test_native_success_uses_one_fbx_and_retains_backend_on_repeat(self):
        path,actual=self._backend_fixture()
        def setup(u,plan,skeletal=False):
            self.assertFalse(self.lib.dirs)
            return object()
        def companion(u,plan,opts,source,out,skeletal=False):
            self.assertTrue(source.exists())
            self.assertTrue(any(p.startswith("/Game/BlenderUEBridge/") for p in self.lib.dirs))
            m=Material(out+"/M_Jacket.M_Jacket");self.lib.assets[m.path]=m
            return {"Jacket":m},[]
        with patch.dict(sys.modules,{"unreal":self.u}),            patch.object(bridge,"_native_import",side_effect=actual) as fbx,            patch.object(bridge.native,"setup_interchange",side_effect=setup),            patch.object(bridge.native,"import_companion",side_effect=companion) as native_call,            patch.object(bridge,"_build_material",side_effect=AssertionError("no graph material creation when accelerated")):
            got=bridge.import_bundle(path,material_backend="native_gltf")
            self.assertEqual(got["material_backend"],"native_gltf")
            self.assertEqual(got["material_backend_requested"],"native_gltf")
            self.assertTrue(Path(got["native_source"]).exists())
            self.assertEqual(got["state"],"imported")
            self.assertEqual(fbx.call_count,1)
            self.assertEqual(native_call.call_count,1)
            verify=bridge.import_bundle(path,material_backend="graph")
            self.assertEqual(verify["state"],"already_imported")
            self.assertEqual(verify["material_backend"],"native_gltf")
            self.assertEqual(fbx.call_count,1)
            self.assertEqual(native_call.call_count,1)

    def test_post_mutation_native_failure_never_falls_back_or_overwrites(self):
        path,actual=self._backend_fixture()
        with patch.dict(sys.modules,{"unreal":self.u}),            patch.object(bridge,"_native_import",side_effect=actual) as fbx,            patch.object(bridge.native,"setup_interchange",return_value=object()),            patch.object(bridge.native,"import_companion",side_effect=RuntimeError("native readback failed")),            patch.object(bridge,"_build_material",side_effect=AssertionError("must not fall back after mutation")):
            with self.assertRaisesRegex(RuntimeError,"native readback failed"):
                bridge.import_bundle(path,material_backend="native_gltf")
            self.assertTrue(self.lib.dirs)
            self.assertEqual(fbx.call_count,1)
            with self.assertRaisesRegex(RuntimeError,"without a completion receipt"):
                bridge.import_bundle(path,material_backend="graph")
            self.assertEqual(fbx.call_count,1)
    def test_distinct_mats_with_same_ue_safe_stem(self):
        a=bridge._asset_name("M_","Hair & Skin")
        b=bridge._asset_name("M_","Hair / Skin")
        self.assertNotEqual(a,b)
        self.assertEqual(a,bridge._asset_name("M_","Hair & Skin"))


if __name__=="__main__":unittest.main()
