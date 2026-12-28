"""Pure UV-domain graph and byte encoding tests; actual Cycles bake is separate."""
from __future__ import annotations
import hashlib
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch
import zlib
from test_export_bundle import addon
from test_export_graph import image,s

# Imported under the same private package name as actual addon.
from test_bue_addon import bake_channels as bake
from test_bue_addon.pbr_export import UnsupportedGraph

UV=[("UVMap","UVMap")]
SIZE=32

def uv_noise():
    uv=N(type="TEX_COORD",inputs={})
    noise=N(type="TEX_NOISE",noise_dimensions="3D",inputs={"Vector":s(link=(uv,"UV"))})
    ramp=N(type="VALTORGB",inputs={"Fac":s(link=(noise,"Fac"))})
    return s(link=(ramp,"Color")),uv,noise,ramp

def pixels(r,g,b,a=1.):
    return [r,g,b,a]*(SIZE*SIZE)

def decode_png(blob):
    if not blob.startswith(b"\x89PNG\r\n\x1a\n"):
        raise AssertionError("bad signature")
    pos=8;chunks={};parts=[]
    while pos<len(blob):
        length=struct.unpack(">I",blob[pos:pos+4])[0];kind=blob[pos+4:pos+8]
        data=blob[pos+8:pos+8+length]
        crc=struct.unpack(">I",blob[pos+8+length:pos+12+length])[0]
        if zlib.crc32(kind+data)&0xffffffff!=crc:raise AssertionError("CRC mismatch")
        if kind==b"IDAT":parts.append(data)
        else:chunks[kind]=data
        pos+=12+length
    w,h,depth,type_,_,_,interlace=struct.unpack(">IIBBBBB",chunks[b"IHDR"])
    if (w,h,depth,type_,interlace)!=(SIZE,SIZE,8,6,0):raise AssertionError("unexpected IHDR")
    raw=zlib.decompress(b"".join(parts)); rows=[raw[i:i+4*SIZE+1] for i in range(0,len(raw),4*SIZE+1)]
    if any(r[0] for r in rows):raise AssertionError("not an unfiltered deterministic row")
    return chunks,[r[1:] for r in rows]


class BakeGraphTests(unittest.TestCase):
    def test_uv_noise_ramp_approved_and_nested_image_references_unique(self):
        output,uv,noise,ramp=uv_noise()
        self.assertEqual(bake.validate_source(output,UV),())
        img,out=image("Non-Color")
        blend=N(type="MATH",inputs={"Value0":s(link=(img,out)),"Value1":s(link=(img,out))})
        got=bake.validate_source(s(link=(blend,"Value")),UV)
        self.assertEqual(got,(img.image,))
    def test_generated_implicit_coordinates_arbitrary_nodes_and_cycles_rejected(self):
        output,uv,noise,ramp=uv_noise()
        for coordinate in ("Generated","Object","Normal"):
            noise.inputs["Vector"]=s(link=(uv,coordinate))
            with self.subTest(coordinate=coordinate),self.assertRaises(UnsupportedGraph):
                bake.validate_source(output,UV)
        noise.inputs["Vector"]=s()
        with self.assertRaises(UnsupportedGraph):bake.validate_source(output,UV)
        noise.inputs["Vector"]=s(link=(uv,"UV"));noise.noise_dimensions="4D"
        with self.assertRaises(UnsupportedGraph):bake.validate_source(output,UV)
        for kind in ("TEX_WAVE","GROUP","TEX_VORONOI","BUMP","NEW_GEOMETRY","MAPPING"):
            with self.subTest(kind=kind),self.assertRaises(UnsupportedGraph):
                bake.validate_source(s(link=(N(type=kind,inputs={}),"Color")),UV)
        node=N(type="MATH");node.inputs={"Value":s(link=(node,"Value"))}
        with self.assertRaises(UnsupportedGraph):bake.validate_source(s(link=(node,"Value")),UV)
    def test_uv_identity_domain_must_be_compatible(self):
        output,uv,noise,ramp=uv_noise()
        for layers in ([],[("UVMap","Wrong")],[("UVMap","UVMap"),("Other","Other")]):
            with self.subTest(layers=layers),self.assertRaises(UnsupportedGraph):bake.validate_source(output,layers)
        uv.type="UVMAP";uv.uv_map="Other"
        with self.assertRaises(UnsupportedGraph):bake.validate_source(output,UV)
    def test_mesh_domain_rejects_outside_nan_empty_uv(self):
        def mesh(points):
            return N(data=N(uv_layers=[N(data=[N(uv=p) for p in points])]))
        bake.validate_mesh_domain([mesh([(0,0),(1,1),(.3,.9)])])
        for pts in ([],[(-.001,.5)],[(1.00001,.9)],[(float("nan"),.9)]):
            with self.subTest(pts=pts),self.assertRaises(UnsupportedGraph):bake.validate_mesh_domain([mesh(pts)])
        with self.assertRaises(UnsupportedGraph):bake.validate_mesh_domain([])
    def test_texture_inputs_unsupported_file_colorspace_and_premul_rejected(self):
        tex,out=image("Non-Color")
        link=s(link=(tex,out))
        for obj,attr,bad in [
            (tex.image,"source","TILED"),(tex.image,"alpha_mode","PREMUL"),
            (tex.image.colorspace_settings,"name","Mystery"),(tex,"extension","CLIP"),(tex,"projection","BOX"),
        ]:
            with self.subTest(attr=attr,bad=bad):
                old=getattr(obj,attr);setattr(obj,attr,bad)
                with self.assertRaises(UnsupportedGraph):bake.validate_source(link,UV)
                setattr(obj,attr,old)


class PNGEncodingTests(unittest.TestCase):
    def test_linear_scalar_and_srgb_color_encode_different_exact_samples(self):
        data=pixels(.18,.18,.18)
        # Blender gives bottom-up. Distinguish top and bottom origin.
        data[:4]=[1.,1.,1.,1.]
        a=bake.encode_png(data,SIZE,False);b=bake.encode_png(data,SIZE,True)
        ca,ra=decode_png(a);cb,rb=decode_png(b)
        self.assertNotIn(b"sRGB",ca);self.assertEqual(cb[b"sRGB"],b"\0")
        self.assertEqual(ra[0][:4],bytes([46,46,46,255]))
        self.assertEqual(rb[0][:4],bytes([118,118,118,255]))
        self.assertEqual(ra[-1][:4],b"\xff"*4)
        self.assertEqual(rb[-1][:4],b"\xff"*4)
        self.assertEqual(a,bake.encode_png(data,SIZE,False))
        self.assertNotEqual(a,b)
    def test_resolution_coverage_finite_and_scalar_gray_guards(self):
        for val in (0,16,33,257,.5,True):
            with self.subTest(resolution=val),self.assertRaises(ValueError):
                bake.encode_png([],val,False)
        for val in (pixels(.2,.3,.2),pixels(.1,.1,.1,.1),pixels(2.,2.,2.),pixels(float("nan"),0,0),[]):
            with self.subTest(length=len(val)),self.assertRaises(UnsupportedGraph):
                bake.encode_png(val,SIZE,False)
    def test_channel_budget_addressing_hash_and_no_unrelated_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"artist.txt").write_bytes(b"preserve")
            channel,_,_,_=uv_noise()
            baker=bake.ChannelBaker(None,root,SIZE)
            with patch.object(baker,"_bake",return_value=pixels(.4,.4,.4)) as call:
                first=baker(N(name="Mat"),channel,"roughness",UV)
                self.assertEqual(first,{"path":first["path"],"channel":"r","color_space":"Linear","addressing":"clamp"})
                dest=root/first["path"]
                self.assertEqual(dest.name,hashlib.sha256(dest.read_bytes()).hexdigest()+".png")
                color=baker(N(name="Mat"),channel,"base_color",UV)
                self.assertEqual((color["channel"],color["color_space"],color["addressing"]),("rgb","sRGB","clamp"))
                self.assertNotEqual(first["path"],color["path"])
                for _ in range(bake.MAX_CHANNELS-2):
                    self.assertEqual(first,baker(N(name="Mat"),channel,"roughness",UV))
                with self.assertRaisesRegex(UnsupportedGraph,"budget"):baker(N(name="Mat"),channel,"roughness",UV)
                self.assertEqual(call.call_count,bake.MAX_CHANNELS)
                self.assertEqual(len(list((root/"textures").iterdir())),2)
                self.assertEqual((root/"artist.txt").read_bytes(),b"preserve")


if __name__=="__main__":unittest.main()
