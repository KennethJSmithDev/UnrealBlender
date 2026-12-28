"""Render comparison from real source/native images: no warping, no best-fit
alignment or visual claim beyond source base color/silhouette.
Requires Pillow only for this private dev diagnostic, not install/runtime."""
from PIL import Image
import math, hashlib, statistics
from pathlib import Path
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def srgb8(v):
    v=max(0.,min(1.,float(v)))
    return int(round(255*(12.92*v if v<=.0031308 else 1.055*v**(1/2.4)-.055)))
def verify(source,native,plan):
    a=Image.open(source).convert("RGBA");b=Image.open(native).convert("RGBA")
    n=int(plan["image_size"])
    assert a.size==b.size==(n,n)
    aa=list(a.getdata());bb=list(b.getdata())
    # Native PNG alpha is independently constructed from the actual renderer's
    # foreground/background readback, not copied from Blender's alpha.
    m0={i for i,p in enumerate(aa) if p[3]>=128}
    m1={i for i,p in enumerate(bb) if p[3]>=128}
    union=len(m0|m1);common=len(m0&m1);assert union>0 and common>0
    intersection=common/union
    boxes=[]
    for spec in plan["source_colors"]:
        y=round(n*.5-((spec["bounds"][2]+spec["bounds"][3])*.5)/plan["orthographic_width_m"]*n)
        x=n//2;ids=[r*n+k for r in range(y-5,y+6) for k in range(x-5,x+6)]
        expected=[srgb8(v) for v in spec["color"]]
        p0=[int(statistics.median(aa[i][c] for i in ids)) for c in range(3)]
        p1=[int(statistics.median(bb[i][c] for i in ids)) for c in range(3)]
        mask0=sum(aa[i][3]>=128 for i in ids);mask1=sum(bb[i][3]>=128 for i in ids)
        e=max(abs(p0[c]-p1[c]) for c in range(3))
        boxes.append({"material":spec["material"],"coordinate_xy":[x,y],"source_rgb":p0,"native_rgb":p1,"analytic_rgb":expected,
                      "source_error_max":max(abs(p0[c]-expected[c]) for c in range(3)),"native_error_max":max(abs(p1[c]-expected[c]) for c in range(3)),
                      "comparison_error_max":e,"source_foreground_centercrop":mask0,"native_foreground_centercrop":mask1,"crop_pixels":len(ids)})
    passed=(intersection>=.95 and all(z["source_error_max"]<=5 and z["native_error_max"]<=10 and z["comparison_error_max"]<=10 and z["source_foreground_centercrop"]==z["crop_pixels"] and z["native_foreground_centercrop"]==z["crop_pixels"] for z in boxes))
    return {"passed":passed,"size":[n,n],"source_sha256":sha(source),"native_sha256":sha(native),"source_foreground_pixels":len(m0),"native_foreground_pixels":len(m1),"iou":intersection,"patches":boxes,"limits":{"min_iou":.95,"source_rgb8_error":5,"native_rgb8_error":10,"comparison_rgb8_error":10},
            "scope":"Fixed orthographic projection, no translation/rescale/rotation/registration; horizontal mirror invariant; base color and silhouette only, not full PBR (lighting, skin, reflections, or shading parity)."}
