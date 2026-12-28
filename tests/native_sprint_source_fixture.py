"""Generate a tiny original Blender source, rendered base-color/silhouette
oracle, and optional exact masked-card bridge manifest (no private media).
Run headless with auto-execution disabled. All rendering uses CPU Cycles."""
import sys, os, json, hashlib, math, struct, zlib, time
from pathlib import Path
import bpy
from mathutils import Vector

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def png(path,pixels,w,h):
    def chunk(name,data):return struct.pack(">I",len(data))+name+data+struct.pack(">I",zlib.crc32(name+data)&0xffffffff)
    raw=b"".join(b"\0"+bytes(v for px in pixels[y*w:(y+1)*w] for v in px) for y in range(h))
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",w,h,8,6,0,0,0))+chunk(b"IDAT",zlib.compress(raw))+chunk(b"IEND",b""))

def material(name,col):
    m=bpy.data.materials.new(name);m.use_nodes=True
    m.diffuse_color=(*col,1)
    bs=next(x for x in m.node_tree.nodes if x.type=="BSDF_PRINCIPLED")
    bs.inputs["Base Color"].default_value=(*col,1)
    bs.inputs["Roughness"].default_value=.57
    bs.inputs["Metallic"].default_value=0.
    return m,bs

def prism(verts,faces,face_mats,bounds,slot):
    xmin,xmax,zmin,zmax=bounds; ylo,yhi=-.035,.035; i=len(verts)
    verts.extend([(xmin,ylo,zmin),(xmax,ylo,zmin),(xmax,ylo,zmax),(xmin,ylo,zmax),
                  (xmin,yhi,zmin),(xmax,yhi,zmin),(xmax,yhi,zmax),(xmin,yhi,zmax)])
    faces.extend([tuple(i+n for n in q) for q in ((0,1,2,3),(7,6,5,4),(4,5,1,0),(3,2,6,7),(0,3,7,4),(5,6,2,1))]);face_mats.extend([slot]*6)

def export_chart(out,export_bundle):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene
    scene.unit_settings.system="METRIC";scene.unit_settings.scale_length=1.0
    boxes=[{"material":"RedTop","bounds":[-.4,.4,.40,.95],"color":[.75,.08,.035]},
           {"material":"GreenMiddle","bounds":[-.75,.75,-.18,.34],"color":[.045,.62,.075]},
           {"material":"BlueBottom","bounds":[-.55,.55,-.95,-.32],"color":[.035,.085,.70]}]
    verts=[];faces=[];slots=[]
    mats=[]
    for i,box in enumerate(boxes):
        prism(verts,faces,slots,box["bounds"],i);mats.append(material(box["material"],box["color"]))
    mesh=bpy.data.meshes.new("VisualChartGeometry");mesh.from_pydata(verts,[],faces);mesh.update()
    obj=bpy.data.objects.new("VisualChart",mesh);scene.collection.objects.link(obj)
    for mat,_ in mats:mesh.materials.append(mat)
    for poly,i in zip(mesh.polygons,slots):poly.material_index=i
    obj.select_set(True);bpy.context.view_layer.objects.active=obj
    fixture=out/"VisualChart.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(fixture))
    source_sha=sha(fixture)
    bundle=out/"VisualChart.uebridge"
    m=export_bundle(bpy.context,bundle,strict=True)
    assert m["mesh_type"]=="static" and set(x["name"] for x in m["materials"])=={x["material"] for x in boxes} and not m["warnings"]
    # Emission isolates the source authored base color. Geometry, camera,
    # slot assignments and graph constants remain from the actual source.
    # The source .blend stays untouched and is never re-saved after this.
    for mat,bs in mats:
        nt=mat.node_tree
        dest=next(n for n in nt.nodes if n.type=="OUTPUT_MATERIAL")
        emission=nt.nodes.new("ShaderNodeEmission")
        emission.inputs["Color"].default_value=bs.inputs["Base Color"].default_value
        emission.inputs["Strength"].default_value=1.
        nt.links.new(emission.outputs["Emission"],dest.inputs["Surface"])
    cam_data=bpy.data.cameras.new("SourceCamera")
    cam=bpy.data.objects.new("SourceCamera",cam_data);scene.collection.objects.link(cam)
    cam.location=(0,-4,0);cam.rotation_euler=(Vector((0,0,0))-cam.location).to_track_quat("-Z","Y").to_euler()
    cam_data.type="ORTHO";cam_data.ortho_scale=2.6;scene.camera=cam
    scene.render.engine="CYCLES"; scene.cycles.device="CPU";scene.cycles.samples=16
    scene.render.resolution_x=256;scene.render.resolution_y=256;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format="PNG";scene.render.image_settings.color_mode="RGBA"
    scene.render.image_settings.color_depth="8";scene.render.film_transparent=True
    scene.view_settings.view_transform="Standard";scene.view_settings.look="None"
    scene.view_settings.exposure=0.;scene.view_settings.gamma=1.
    scene.render.threads_mode="FIXED";scene.render.threads=4
    image=out/"visual-source.png";scene.render.filepath=str(image)
    bpy.ops.render.render(write_still=True)
    assert image.is_file() and sha(fixture)==source_sha
    return {"case":"Visual_Chart","source_scope":"whole","source_admitted":True,
            "manifest":str(bundle/"manifest.json"),"manifest_sha256":sha(bundle/"manifest.json"),
            "original_blend":str(fixture),"original_sha256":source_sha,"source_reference":str(image),"source_reference_sha256":sha(image),
            "mode":"base_color_visual","image_size":256,"orthographic_width_m":2.6,"expected_extents_cm":[150.,7.,190.],
            "source_colors":boxes,"source_render":"Blender Cycles CPU 16 spp source-base-color emission oracle; not shaded PBR",
            "scope_notes":["Horizontal mirror-invariant chart; no orientation parity claim","Both views isolate base color; no illumination/BRDF parity claim"]}

def export_mask(out,export_bundle):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene
    scene.unit_settings.system="METRIC";scene.unit_settings.scale_length=1.0
    bpy.ops.mesh.primitive_plane_add(size=1.0)
    obj=bpy.context.object;obj.name="MaskedCard"
    mat,bs=material("MaskedCard",(.7,.22,.04))
    obj.data.materials.append(mat)
    image_path=out/"mask-source.png"
    png(image_path,[(255,255,255,255 if x>=2 else 0) for y in range(4) for x in range(4)],4,4)
    source_image=bpy.data.images.load(str(image_path));source_image.colorspace_settings.name="Non-Color";source_image.pack()
    tex=mat.node_tree.nodes.new("ShaderNodeTexImage"); tex.image=source_image
    mat.node_tree.links.new(tex.outputs["Alpha"],bs.inputs["Alpha"])
    source=out/"MaskedCard.blend";bpy.ops.wm.save_as_mainfile(filepath=str(source));src_sha=sha(source)
    bundle=out/"MaskedCard.uebridge";profile={"blend_mode":"masked","two_sided":True,"opacity_mask_clip":.4}
    m=export_bundle(bpy.context,bundle,strict=True,surface_profiles={"MaskedCard":profile})
    # Verify the explicit source exporter API emitted the complete profile.
    mfile=bundle/"manifest.json";m=json.loads(mfile.read_text(encoding="utf8"));assert len(m["materials"])==1
    rec=m["materials"][0];desc=rec["textures"]["opacity"]
    assert desc["channel"]=="a" and rec["surface_profile"]==profile,rec
    assert sha(source)==src_sha
    image_path.unlink() # identical packed source in .blend and exported bundle; no extra retained image
    return {"case":"Masked_Surface_Profile","source_scope":"bounded","source_admitted":True,
            "manifest":str(mfile),"manifest_sha256":sha(mfile),"original_blend":str(source),"original_sha256":src_sha,
            "mode":"masked_surface","scope_notes":["Actual source mesh/alpha export; explicit surface_profiles API passed exact material name and target profile",
              "This does not qualify automatic detection of Blender Alpha Clip/dithered materials"]}

if __name__=="__main__":
    args=sys.argv[sys.argv.index("--")+1:]
    out=Path(args[0]).resolve()
    assert not out.exists() or not any(out.iterdir()),"Fresh output directory required"
    out.mkdir(parents=True,exist_ok=True)
    sys.path.insert(0,str(Path(args[1]).resolve()))
    from blender_ue_bridge import export_bundle
    t=time.perf_counter()
    chart=export_chart(out,export_bundle)
    mask=export_mask(out,export_bundle)
    (out/"source-ready.json").write_text(json.dumps({"blender":bpy.app.version_string,"elapsed_seconds":round(time.perf_counter()-t,3),"cases":[chart,mask]},indent=2),encoding="utf8")
