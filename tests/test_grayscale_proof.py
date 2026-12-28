"""Exact encoded grayscale header and bounded native bulk pixel proof tests."""
from __future__ import annotations
from array import array
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch
import zlib
from test_export_bundle import addon
from test_bridge_contract import rgba_png


def chunk(kind,body):
    return struct.pack(">I",len(body))+kind+body+struct.pack(">I",zlib.crc32(kind+body)&0xffffffff)


def encoded_png(width=2,height=1,depth=8,mode=0,compression=0,filtering=0,interlace=0):
    """Synthetic PNG witness: exact IHDR, CRC, simple noninterlaced IDAT payload."""
    header=struct.pack(">IIBBBBB",width,height,depth,mode,compression,filtering,interlace)
    channels={0:1,4:2,2:3,6:4}.get(mode,1)
    row=b"\0"+b"\x80"*max(1,((width*channels*depth+7)//8))
    return b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",header)+chunk(b"IDAT",zlib.compress(row*height))+chunk(b"IEND",b"")


def gray_image(size=(2,1),**kw):
    img=N(size=size,source="FILE",is_dirty=False,alpha_mode="STRAIGHT",
          colorspace_settings=N(name="Non-Color"))
    vars(img).update(kw)
    return img


class BulkPixels:
    def __init__(self,count,channels=4,different_last=False,error=None):
        self.count=count;self.channels=channels;self.different_last=different_last
        self.calls=0;self.error=error
    def __len__(self):return self.count*self.channels
    def __getitem__(self,item):raise AssertionError("must use native foreach_get, never slice bpy pixels")
    def foreach_get(self,dest):
        self.calls+=1
        if self.error:raise self.error
        vals=[.25,.25,.25]+([.65] if self.channels==4 else [])
        dest[:]=array("f",vals)*self.count
        if self.different_last:dest[-self.channels+1]=.75


class GrayProofTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path=Path(t.name)/"staged.png"

    def proof(self,data,img=None):
        self.path.write_bytes(data)
        return addon._png_grayscale_source(img or gray_image(),self.path)

    def test_exact_grayscale_header_valid_color_type_and_depth(self):
        self.assertTrue(self.proof(encoded_png(mode=0,depth=8)))
        self.assertTrue(self.proof(encoded_png(mode=4,depth=16)))
        for depth in (1,2,4,16):
            with self.subTest(depth=depth):self.assertTrue(self.proof(encoded_png(mode=0,depth=depth)))
        self.assertTrue(self.proof(encoded_png(mode=0,depth=8,interlace=1)))
        self.assertTrue(self.proof(encoded_png(mode=4,depth=8),gray_image(alpha_mode="NONE")))
        # Fast proof needs no expensive decoded-pixel accessor or native bulk read.
        self.path.write_bytes(encoded_png())
        bulk=BulkPixels(2,different_last=True)
        self.assertTrue(addon._prove_grayscale(gray_image(pixels=bulk),self.path))
        self.assertEqual(bulk.calls,0)

    def test_corrupt_header_signature_crc_dimensions_depth_and_mode_fail(self):
        png=encoded_png()
        bad_crc=bytearray(png);bad_crc[32]^=1
        wrong_kind=bytearray(png);wrong_kind[12:16]=b"IDAT"
        for invalid in (b"not a PNG",png[:32],b"X"+png[1:],bytes(bad_crc),bytes(wrong_kind),
                        encoded_png(width=1),encoded_png(height=2),encoded_png(mode=2),
                        encoded_png(mode=3),encoded_png(mode=6),encoded_png(mode=4,depth=4),
                        encoded_png(mode=0,depth=3),encoded_png(compression=1),
                        encoded_png(filtering=1),encoded_png(interlace=2)):
            with self.subTest(header=invalid[:33]):self.assertFalse(self.proof(invalid))

    def test_fast_path_rejects_unsaved_untrusted_source_color_and_alpha_mode(self):
        data=encoded_png()
        for kw in (dict(source="GENERATED"),dict(source="TILED"),dict(is_dirty=True),
                   dict(alpha_mode="PREMUL"),dict(alpha_mode="CHANNEL_PACKED"),
                   dict(colorspace_settings=N(name="sRGB")),dict(size=(1,2))):
            with self.subTest(kw=kw):self.assertFalse(self.proof(data,gray_image(**kw)))
        self.assertFalse(addon._png_grayscale_source(gray_image(),None))
        self.assertFalse(addon._png_grayscale_source(gray_image(),self.path.parent/"missing.png"))

    def test_bulk_fallback_proves_all_pixels_in_single_native_call(self):
        self.path.write_bytes(rgba_png())
        for channels in (3,4):
            bulk=BulkPixels(33000,channels)
            img=gray_image(size=(33000,1),pixels=bulk)
            self.assertTrue(addon._prove_grayscale(img,self.path))
            self.assertEqual(bulk.calls,1)
            bad=BulkPixels(33000,channels,different_last=True)
            img.pixels=bad
            self.assertFalse(addon._prove_grayscale(img,self.path))
            self.assertEqual(bad.calls,1)

    def test_bulk_cap_invalid_count_error_dirty_and_sequence_compatibility(self):
        bulk=BulkPixels(100)
        img=gray_image(size=(100,1),pixels=bulk)
        with patch.object(addon,"_MAX_GRAY_BYTES",4*4*100-1):
            self.assertFalse(addon._prove_grayscale(img))
        self.assertEqual(bulk.calls,0)
        img.is_dirty=True
        self.assertFalse(addon._prove_grayscale(img))
        self.assertEqual(bulk.calls,0)
        invalid=BulkPixels(100,error=RuntimeError("pixel read failed"))
        img=gray_image(size=(100,1),pixels=invalid)
        self.assertFalse(addon._prove_grayscale(img));self.assertEqual(invalid.calls,1)
        self.assertFalse(addon._prove_grayscale(gray_image(size=(99,1),pixels=bulk)))
        self.assertEqual(bulk.calls,0)
        self.assertTrue(addon._prove_grayscale(gray_image(pixels=[.2,.2,.2,1.,.3,.3,.3,.7])))
        self.assertFalse(addon._prove_grayscale(gray_image(pixels=[.2,.2,.2,1.,.3,.4,.3,.7])))
        self.assertTrue(addon._prove_grayscale(gray_image(pixels=[.2,.8])))  # one sample/pixel


if __name__=="__main__":unittest.main()
