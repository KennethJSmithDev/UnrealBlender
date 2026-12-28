"""Offline native glTF companion planning; no UE Editor or importer is invoked."""
from __future__ import annotations
from pathlib import Path
import copy
import json
import struct
import zlib
import tempfile
import unittest
from types import SimpleNamespace as N
from unittest.mock import patch
from test_import_adapter import UObject, Texture, Material, StaticMesh, Lib
from test_bridge_contract import contract, manifest, material, rgba_png
import bridge_native as native


class NativeCompanionPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.path=self.root/"manifest.json"
        self.doc=manifest()
        self.row=self.doc["materials"][0]
        (self.root/"scene.fbx").write_bytes(b"; offline planning fixture only")
        (self.root/"textures").mkdir()
        for name,color in [
            ("color.png",(128,32,231,112)),("packed.png",(1,60,201,255)),
            ("normal.png",(128,210,250,255)),("emission.png",(201,49,39,255)),
            ("separate.png",(11,91,22,199))]:
            (self.root/"textures"/name).write_bytes(rgba_png(color))
    def tex(self,role,name,channel,space,address=None):
        row=dict(path="textures/"+name,channel=channel,color_space=space)
        if address is not None:row["addressing"]=address
        self.row["textures"][role]=row
        return row
    def plan(self):
        self.path.write_text(json.dumps(self.doc),encoding="utf8")
        return native.plan_companion(contract.prepare_bundle(self.path))
    def reject(self):
        with self.assertRaises(native.UnsupportedCompanion):self.plan()
    def pbr(self,p):
        return p["document"]["materials"][0]["pbrMetallicRoughness"]
    def tex_sampler(self,p,index):
        d=p["document"];return d["samplers"][d["textures"][index]["sampler"]]
    def tex_uri(self,p,index):
        d=p["document"];return d["images"][d["textures"][index]["source"]]["uri"]

    def test_constant_material_opacity_owns_alpha_not_base_color_a(self):
        self.row.update(base_color=[.2,.4,.8,.01],opacity=.65,metallic=.23,roughness=.71,emissive_color=[.2,.3,.4],emissive_strength=.5)
        p=self.plan()
        self.assertEqual(self.pbr(p)["baseColorFactor"],[.2,.4,.8,.65])
        self.assertEqual(self.pbr(p)["metallicFactor"],.23)
        self.assertEqual(self.pbr(p)["roughnessFactor"],.71)
        m=p["document"]["materials"][0];self.assertEqual(m["alphaMode"],"BLEND")
        self.assertEqual(m["emissiveFactor"],[.2,.3,.4])
        self.assertEqual(m["extensions"]["KHR_materials_emissive_strength"]["emissiveStrength"],.5)
        self.assertIn("KHR_materials_emissive_strength",p["document"]["extensionsUsed"])
        self.assertEqual(len(p["materials"]),1)
        self.assertEqual(next(iter(p["materials"].values()))["name"],"Jacket")
        self.assertEqual(p["images"],{})
        p2=self.plan()
        self.assertEqual(p,p2)
        self.row["opacity"]=1.0
        opaque=self.plan()
        self.assertEqual(self.pbr(opaque)["baseColorFactor"],[.2,.4,.8,1.0])
        self.assertEqual(opaque["document"]["materials"][0].get("alphaMode","OPAQUE"),"OPAQUE")

    def test_packed_metallic_roughness_roles_same_native_texture_and_sampler(self):
        self.tex("roughness","packed.png","g","Linear","clamp")
        self.tex("metallic","packed.png","b","Linear","clamp")
        self.tex("base_color","color.png","rgb","sRGB")
        self.tex("normal","normal.png","rgb","Linear","clamp")
        p=self.plan();d=p["document"];pbr=self.pbr(p)
        packed=pbr["metallicRoughnessTexture"]["index"]
        color=pbr["baseColorTexture"]["index"]
        normal=d["materials"][0]["normalTexture"]["index"]
        for index,expected,linear,nmap in [(packed,33071,True,False),(color,10497,False,False),(normal,33071,True,True)]:
            sm=self.tex_sampler(p,index);self.assertEqual((sm["wrapS"],sm["wrapT"]),(expected,expected))
            image=p["images"][self.tex_uri(p,index)]
            self.assertEqual(image["srgb"],not linear);self.assertEqual(image["normal"],nmap)
            self.assertEqual(image["addressing"],"clamp" if expected==33071 else "wrap")
        self.assertEqual(len(p["images"]),3)
        self.assertEqual(len(d["textures"]),3)
        # Native glTF normal uses original +Y source. No pre-flipped bitmap.
        self.assertEqual(p["images"][self.tex_uri(p,normal)]["source"].read_bytes(),(self.root/"textures"/"normal.png").read_bytes())

    def test_invalid_roughness_or_metal_channel_path_and_address_fall_back(self):
        r=self.tex("roughness","packed.png","g","Linear")
        m=self.tex("metallic","packed.png","b","Linear")
        self.plan()
        for key,bad in [("channel","r"),("path","textures/separate.png"),("addressing","clamp"),("color_space","sRGB")]:
            with self.subTest(key=key,bad=bad):
                old=dict(m);m[key]=bad
                self.reject()
                m.clear();m.update(old)
        del self.row["textures"]["metallic"]
        self.reject()

    def test_incompatible_alpha_falls_back_before_mutation(self):
        self.tex("base_color","color.png","rgb","sRGB")
        t=self.tex("opacity","color.png","a","Linear")
        self.row["opacity"]=.6
        p=self.plan()
        self.assertEqual(p["document"]["materials"][0]["alphaMode"],"BLEND")
        self.assertEqual(self.pbr(p)["baseColorFactor"][3],.6)
        for key,bad in [("channel","r"),("path","textures/separate.png"),("addressing","clamp")]:
            with self.subTest(key=key,bad=bad):
                old=dict(t);t[key]=bad
                self.reject()
                t.clear();t.update(old)
        del self.row["textures"]["base_color"]
        self.reject()

    def test_native_alpha_admission_distinguishes_rgb_and_rgba_png(self):
        # Opaque RGB-only PNG may safely receive constant opacity; RGBA alpha is
        # semantically independent in our manifest unless declared explicitly.
        path=self.root/"textures"/"color.png"
        self.tex("base_color","color.png","rgb","sRGB")
        self.row["opacity"]=.65
        rgba=path.read_bytes()
        self.reject()
        def chunk(kind,data):
            return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)
        rgb=b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",1,1,8,2,0,0,0))
        tail=chunk(b"IDAT",zlib.compress(b"\0"+bytes([128,32,231])))+chunk(b"IEND",b"")
        path.write_bytes(rgb+tail)
        self.assertEqual(self.pbr(self.plan())["baseColorFactor"][3],.65)
        path.write_bytes(rgb+chunk(b"tRNS",struct.pack(">HHH",128,32,231))+tail)
        self.reject()
        path.write_bytes(b"not an actual PNG")
        self.reject()
        path.write_bytes(rgba)
        self.tex("opacity","color.png","a","Linear")
        self.plan()

    def test_unsupported_color_space_channels_and_emissive_range_fall_back(self):
        tex=self.tex("base_color","color.png","rgb","Linear")
        self.reject()
        tex.update(color_space="sRGB",channel="r")
        self.reject()
        self.row["textures"].clear()
        self.row.update(emissive_color=[2.,0.,0.],emissive_strength=1.)
        # A glTF emissive factor outside its allowed range must never be clipped.
        self.reject()

    def test_optional_dielectric_specular_native_extension_is_unqualified(self):
        self.plan()
        self.row["dielectric_specular"]={"ior":1.45,"level":.37}
        self.reject()

    def test_two_material_names_remain_distinct_deterministically(self):
        self.doc["materials"]=[material("A & B"),material("A / B")]
        p=self.plan()
        self.assertEqual(set(x["name"] for x in p["materials"].values()),{"A & B","A / B"})
        self.assertEqual(len(p["materials"]),2)
        self.assertEqual(p,self.plan())

    def test_companion_writer_preserves_exact_bytes_and_never_overwrites(self):
        self.tex("normal","normal.png","rgb","Linear")
        p=self.plan();target=self.root/"companion"
        gltf=native.write_companion(p,target)
        self.assertEqual(json.loads(gltf.read_text()),p["document"])
        uri=next(iter(p["images"]))
        self.assertEqual((target/uri).read_bytes(),(self.root/"textures"/"normal.png").read_bytes())
        (target/"artist.txt").write_bytes(b"untouched")
        with self.assertRaises(FileExistsError):native.write_companion(p,target)
        self.assertEqual((target/"artist.txt").read_bytes(),b"untouched")
        self.assertEqual((target/uri).read_bytes(),(self.root/"textures"/"normal.png").read_bytes())

    def test_native_setup_explicitly_disables_geometry_animation_and_overwrite(self):
        self.row["opacity"]=.5
        plan=self.plan()
        generic=UObject()
        mesh,animation,mat,tex=UObject(),UObject(),UObject(),UObject()
        generic.props.update(mesh_pipeline=mesh,animation_pipeline=animation,material_pipeline=mat)
        mat.props["texture_pipeline"]=tex
        special=UObject();opts=UObject();manager=object()
        known_parent=native._parent("BLEND")
        u=N(SystemLibrary=N(get_console_variable_bool_value=lambda _:False),
            EditorAssetLibrary=N(does_asset_exist=lambda path:path==known_parent),
            InterchangeGenericAssetsPipeline=lambda:generic,
            InterchangeGLTFPipeline=lambda:special,ImportAssetParameters=lambda:opts,
            InterchangeMaterialImportOption=N(IMPORT_AS_MATERIAL_INSTANCES="instances"),
            SoftObjectPath=str,InterchangeManager=N(get_interchange_manager_scripted=lambda:manager))
        u.MaterialEditingLibrary=N()
        u.MaterialUsage=N(MATUSAGE_SKELETAL_MESH="skeletal")
        with self.assertRaises(native.UnsupportedCompanion):native.setup_interchange(u,plan,skeletal=True)
        actual=native.setup_interchange(u,plan)
        self.assertEqual(actual,(manager,opts,generic,special))
        self.assertTrue(all(value is False for value in mesh.props.values()))
        self.assertEqual(set(mesh.props),{"import_static_meshes","import_skeletal_meshes","import_geometry_caches","import_morph_targets"})
        self.assertFalse(animation.props["import_animations"])
        self.assertTrue(mat.props["import_materials"]);self.assertTrue(tex.props["import_textures"])
        self.assertFalse(mat.props["reuse_existing_materials"])
        self.assertFalse(opts.props["replace_existing"])
        self.assertEqual(opts.props["override_pipelines"],[generic.path,special.path])
        # Engine plugin assets may not yet appear in registry. Direct load must
        # resolve the exact stock MaterialInterface, never a fabricated parent.
        u.EditorAssetLibrary.does_asset_exist=lambda _:False
        u.MaterialInterface=UObject
        lookups=[]
        def load_object(owner,path):
            lookups.append((owner,path));return UObject(path)
        u.load_object=load_object
        self.assertEqual(native.setup_interchange(u,plan),actual)
        self.assertEqual(lookups,[(None,known_parent)])
        u.load_object=lambda _,path:UObject("/Game/User/Fake.Fake")
        with self.assertRaises(native.UnsupportedCompanion):native.setup_interchange(u,plan)
        u.load_object=lambda _,path:None
        with self.assertRaises(native.UnsupportedCompanion):native.setup_interchange(u,plan)
        u.SystemLibrary.get_console_variable_bool_value=lambda _:True
        with self.assertRaises(native.UnsupportedCompanion):native.setup_interchange(u,plan)

    def test_companion_plan_does_not_mutate_or_export_geometry(self):
        before={str(f.relative_to(self.root)):f.read_bytes() for f in self.root.rglob("*") if f.is_file()}
        p=self.plan()
        after={str(f.relative_to(self.root)):f.read_bytes() for f in self.root.rglob("*") if f.is_file() and f!=self.path}
        self.assertEqual(before,after)
        self.assertFalse(p["document"].get("meshes"))
        self.assertFalse(p["document"].get("skins"))
        self.assertFalse(p["document"].get("animations"))


class NamedTexture(Texture):
    def get_name(self):return self.path.rsplit("/",1)[-1].split(".")[0]

class MI(UObject):
    def get_name(self):return self.path.rsplit("/",1)[-1].split(".")[0]


class NativeReadbackTests(unittest.TestCase):
    def setUp(self):
        self.root="/Game/Bridge/B_123/Materials";self.lib=Lib()
        self.lib.save_asset=lambda path,only_if_is_dirty=False: (self.lib.saves.append(path) or True)
        self.plan={"materials":{"M_Jacket":{"name":"Jacket","alpha_mode":"BLEND","base_color":[.2,.5,.7,.4],
                        "metallic":.1,"roughness":.3,"emissive_color":[.1,.2,.3],"emissive_strength":2.0,
                        "textures":{"NormalTexture":"textures/T_Normal.png","BaseColorTexture":"textures/T_Base.png"}}},
                   "images":{"textures/T_Normal.png":{"normal":True,"srgb":False,"addressing":"clamp"},
                             "textures/T_Base.png":{"normal":False,"srgb":True,"addressing":"wrap"}}}
        self.mi=MI(self.root+"/M_Jacket.M_Jacket")
        self.mi.props["parent"]=UObject(native._parent("BLEND"))
        self.normal=NamedTexture(self.root+"/T_Normal.T_Normal")
        self.normal.props.update(srgb=False,flip_green_channel=True,compression_settings="normal",address_x="clamp",address_y="clamp")
        self.base=NamedTexture(self.root+"/T_Base.T_Base")
        self.base.props.update(srgb=True,flip_green_channel=False,compression_settings="default",address_x="wrap",address_y="wrap")
        self.lib.assets.update({self.mi.path:self.mi,self.normal.path:self.normal,self.base.path:self.base})
        self.scalar={"MetallicFactor":.1,"RoughnessFactor":.3,"EmissiveStrength":2.0,"NormalScale":1.}
        self.vec={"BaseColorFactor":N(r=.2,g=.5,b=.7,a=.4),"EmissiveFactor":N(r=.1,g=.2,b=.3,a=1.),
                  "NormalTexture_TilingMethod":N(r=1.,g=1.,b=0.,a=0.),
                  "BaseColorTexture_TilingMethod":N(r=0.,g=0.,b=0.,a=0.)}
        self.switch={"bHasNormalTexture":True,"bHasBaseColorTexture":True,"bHasEmissiveTexture":False,"bHasMetallicRoughnessTexture":False}
        self.bound={"NormalTexture":self.normal,"BaseColorTexture":self.base}
        mel=N(get_material_instance_scalar_parameter_value=lambda obj,key:self.scalar[key],
            get_material_instance_vector_parameter_value=lambda obj,key:self.vec[key],
            get_material_instance_static_switch_parameter_value=lambda obj,key:self.switch[key],
            get_material_instance_texture_parameter_value=lambda obj,key:self.bound[key])
        self.usage_calls=[]
        mel.has_material_usage=lambda obj,flag:obj.props.get("skeletal_usage",False)
        def usage_override(obj,flag,enabled,value):
            self.usage_calls.append((obj,flag,enabled,value));obj.props["skeletal_usage"]=value
        mel.set_material_usage_override=usage_override
        self.u=N(EditorAssetLibrary=self.lib,InterchangeManager=N(create_source_data=str),MaterialInstanceConstant=MI,Material=Material,
            MaterialUsage=N(MATUSAGE_SKELETAL_MESH="skeletal"),
            Texture2D=NamedTexture,MaterialEditingLibrary=mel,
            TextureCompressionSettings=N(TC_NORMALMAP="normal",TC_DEFAULT="default"),
            TextureAddress=N(TA_WRAP="wrap",TA_CLAMP="clamp"))
        self.calls=[]
        def do_import(out,source,opts):self.calls.append((out,source,opts));return True
        self.setup=(N(import_asset=do_import),object(),None,None)
    def run_import(self,skeletal=False):
        return native.import_companion(self.u,self.plan,self.setup,Path("materials.gltf"),self.root,skeletal=skeletal)
    def test_exact_readback_preserves_distinct_normal_and_color_textures(self):
        mats,textures=self.run_import()
        self.assertEqual(mats,{"Jacket":self.mi})
        self.assertEqual(set(x.path for x in textures),{self.normal.path,self.base.path})
        self.assertEqual(len(self.calls),1)
        self.assertEqual(set(self.lib.saves),set(self.lib.assets))
    def test_skeletal_instance_usage_override_modifies_child_not_stock_parent(self):
        parent=self.mi.props["parent"]
        self.run_import(skeletal=True)
        self.assertEqual(self.usage_calls,[(self.mi,"skeletal",True,True)])
        self.assertTrue(self.mi.props["skeletal_usage"])
        self.assertEqual(parent.props,{})
        self.mi.props["skeletal_usage"]=False
        self.u.MaterialEditingLibrary.set_material_usage_override=lambda *a:None
        self.lib.saves.clear()
        with self.assertRaisesRegex(RuntimeError,"usage flag did not persist"):self.run_import(skeletal=True)
        self.assertEqual(self.lib.saves,[])
        self.assertEqual(parent.props,{})

    def test_reject_duplicate_geometry_and_wrong_normal_handedness(self):
        mesh=StaticMesh(self.root+"/Model.Model");self.lib.assets[mesh.path]=mesh
        with self.assertRaisesRegex(RuntimeError,"no geometry"):self.run_import()
        del self.lib.assets[mesh.path]
        self.normal.props["flip_green_channel"]=False
        with self.assertRaisesRegex(RuntimeError,"normal convention"):self.run_import()
        self.assertFalse(self.lib.saves)
    def test_reject_incorrect_tiling_alpha_switch_and_foreign_texture(self):
        self.vec["NormalTexture_TilingMethod"].r=0.
        with self.assertRaisesRegex(RuntimeError,"TilingMethod"):self.run_import()
        self.vec["NormalTexture_TilingMethod"].r=1.
        self.vec["BaseColorFactor"].a=1.
        with self.assertRaisesRegex(RuntimeError,"BaseColorFactor"):self.run_import()
        self.vec["BaseColorFactor"].a=.4
        self.switch["bHasNormalTexture"]=False
        with self.assertRaisesRegex(RuntimeError,"switch"):self.run_import()
        self.switch["bHasNormalTexture"]=True
        self.bound["BaseColorTexture"]=NamedTexture("/Game/User/External.External")
        with self.assertRaisesRegex(RuntimeError,"Wrong native texture"):self.run_import()
        self.assertFalse(self.lib.saves)


if __name__=="__main__":unittest.main()
