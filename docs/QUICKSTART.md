# Bring one Blender material into Unreal

**Development preview.** Start in a disposable Unreal project, not on the only copy of a production character. The bridge does not patch your existing character in place. It sends a native FBX plus a small description of the supported Blender materials into a separate Unreal content folder.

## One-time setup

- Install Blender (add-on declares 4.2 minimum) and Unreal Editor separately. No custom engine fork, cloud account, Python wheel or live Blender↔Unreal connection is required. For versions actually tested, see [what was qualified](QUALIFICATION.md) and the receipts delivered with this build; a target version is not a tested version.
- **Blender:** Download the two install ZIPs from the [v0.5.0 release](https://github.com/KennethJSmithDev/UnrealBlender/releases/tag/v0.5.0), or build them from the matching source checkout using `python package_addons.py`. In *Edit → Preferences → Add-ons*, use *Install from Disk* (or *Install* on older versions), select `blender_ue_bridge.zip`, then enable it. **Not the outer engineering ZIP.** The packager uses an explicit runtime allowlist instead of including unrelated source or asset files. [Blender add-on installation](https://docs.blender.org/manual/en/latest/editors/preferences/addons.html)
- **Unreal:** Close the test editor. Extract `BlenderUEBridge.zip` into `<YourProject>/Plugins/` so the descriptor is at `Plugins/BlenderUEBridge/BlenderUEBridge.uplugin`. Open the project, enable **Blender UE Material Bridge**, **Python Editor Script Plugin** and **Editor Scripting Utilities** in *Edit → Plugins*, then restart if prompted. Use the editor, not a packaged game. [Epic's Python setup](https://dev.epicgames.com/documentation/en-us/unreal-engine/scripting-the-unreal-editor-using-python)

## First transfer

1. In Blender, select a mesh in Object Mode. Give its material a unique, uncomplicated name such as `JacketYellow`. Connect a **Principled BSDF** directly to **Material Output → Surface**. For a first pass, set Base Color to yellow and Roughness to 0.6. For a textured second pass, connect an ordinary Image Texture to Base Color, using the mesh's first UV map. Select the armature too if exporting a skinned character. Save your original `.blend`.
2. In the 3D View, open the **Unreal Bridge** sidebar, select **Inspect selection**, and resolve any required fixes. Choose **Export selection** (or the explicit **Export with UV0 baking** option when offered). The same exporter is under **File → Export → Unreal Material Bundle (.uebridge)**. Keep **Reject unsupported shaders** on and choose a **new** destination such as `Jacket01.uebridge`. This is a folder, not a ZIP or a single asset. For a scripted export, in Blender's Python Console (`Shift+F4`), run:

   ```python
   from pathlib import Path
   from blender_ue_bridge import export_bundle
   bundle = Path.home() / 'BridgeReview' / 'Jacket01.uebridge'
   bundle.parent.mkdir(exist_ok=True)
   export_bundle(bpy.context, str(bundle), strict=True)
   print(bundle / 'manifest.json')
   ```

   Keep the files together. `manifest.json` describes material slots and texture interpretation; the FBX carries geometry and skinning. Inspect/export a fresh bundle rather than manually replacing an old one.
3. In Unreal Editor on Windows, choose **Tools → Inspect Blender Material Bundle...** and select the exported `manifest.json`. This validates payloads without creating assets. Then choose **Tools → Import Blender Material Bundle...** and the same manifest. The result dialog reports the actual backend, output folder, asset count and warnings; if unavailable, use the Output Log. On other hosts or for scripting, use **Python** in the Output Log command dropdown and run:

   ```python
   import blender_ue_bridge as b
   from pathlib import Path
   print(b.import_bundle(str(Path.home() / 'BridgeReview' / 'Jacket01.uebridge' / 'manifest.json')))
   ```

4. In the Content Browser, open the **new imported mesh** under `/Game/BlenderUEBridge`. Inspect its material slots: `JacketYellow` should select the yellow material. Open the material to check Base Color and Roughness, not just the thumbnail. The importer writes a receipt under your project's `Saved/BlenderUEBridge` folder. Importing the identical bundle again checks the existing binding rather than overwriting it; distinct bundle bytes receive a different destination. Compare the source and imported mesh under neutral light before relying on it in production.

This is a short first transfer once both hosts and plugins are ready. A cold Unreal editor launch, shader compilation, source texture size and rig complexity affect elapsed time; five-minute completion is a workflow target, not a benchmark.

**For an existing character:** Export one rig at a time. Do not mix unrigged meshes with skinned meshes in the same bundle. A Principled setup can be wrapped in nested node groups if the relevant sockets simply pass supported inputs through. Reroutes and supported constants work; a custom grouped shader is not automatically equivalent. The importer checks the native mesh class, skeleton and skeletal material usage instead of silently accepting a static fallback or a material incompatible with the imported rig. The default transfer does not import animation clips or morph targets; the following preview makes these opt-in.

## Optional preview: one bone animation and relative morph targets

For a single selected skinned mesh and its single selected armature, enable **Export active bone animation** and/or **Transfer relative morph targets** in the Blender export dialog. **Record source scene metadata** records selected mesh/armature names, parent references, units, source FPS and original world matrices. It is optional and does not create Unreal actors, levels or hierarchy.

```python
from pathlib import Path
from blender_ue_bridge import export_bundle
target = Path.home() / 'BridgeReview' / 'Motion01.uebridge'
target.parent.mkdir(exist_ok=True)
export_bundle(bpy.context, str(target), strict=True,
              export_animation=True, export_morphs=True,
              scene_metadata=True)
```

Only turn on animation or morph options when the corresponding source data exists. Animation must be one active, explicit bone-transform Action with one active layer/slot/strip where applicable, integral frame range and FPS, and no NLA strips, blending, drivers or animated mesh/morph properties. A separately bounded same-armature constraint clip may be admitted: static direct COPY_LOCATION / COPY_ROTATION / COPY_TRANSFORMS / explicit-chain IK with valid internal targets, normalized skin, neutral morph weights and sampled non-reflected TRS; up to 256 bones and 601 inclusive frames. Controls are retained, not exported as live Blender rig logic. External/cyclic constraints, drivers and arbitrary Rigify/NLA graphs remain unsupported. Bone/morph names must be unique and FBX-safe. Morphs must be unmuted, unmasked and neutral Basis-relative deltas with no animation or drivers. More complex Blender rigs need their own conversion and behavioral qualification.

Run the ordinary Unreal `import_bundle` step against this fresh manifest. The verified graph route creates a native skeletal mesh, skeleton, compatible material and one AnimSequence for the synthetic example. Inspect the receipt's `character` result for bones, morph targets, duration, sampling and verified track identities. Native Unreal/FBX can introduce an armature-object root and case-fold animation track names; the bridge checks identity against the collision-free native skeleton. Choose a new content root when comparing exports. Do not treat a successful import as an animation retarget, pose/deformation, face rig, groom or physics parity test.

The source-only `scene_export.py` and `bridge_scene.py` experiments are deliberately excluded from the install ZIP. The opt-in scene source plan records shared geometry groups, parent identity, transform and component digests, and conservative change proposals; missing entries require review, not target deletion. A native Blender FBX roundtrip can qualify source hierarchy and sharing; it is not an Unreal scene import. Native whole-scene reconstruction, coordinate conversion and actor/transform parity are not qualified.

## Artist preflight (before export)

In the 3D View, press N to open the sidebar and select **Unreal Bridge → Inspect Unreal Bridge Selection**. The inspector invokes the same selection, source-byte, material, and bounded bake admission helpers used by the exporter. It reports per-domain observations, required blockers and optional unsupported features rather than claiming one global compatibility score. A direct result is a source admission result, not proof that an actual import or render will pass. A bake candidate requires explicit opt-in and actual recorded texture validation. Constraint-dependent animation requires sampled validation during export.

Use **Save Unreal Bridge Preflight JSON** to create a new report; it never overwrites an existing report and source paths are omitted by default. Review names and details before sharing. No images, asset payloads or bake outputs are written by inspection. Re-run after changing your selection or asset.

See [Setup check](SETUP-CHECK.md) for the reproducible installation packages and offline dependency diagnostics.

### Explicit target blend and culling profiles (Python preview)

For a material already admitted by strict graph analysis, the artist can explicitly select a native Unreal target policy. This does not guess from Blender's dither setting, convert glass refraction or assert renderer equivalence. The name must exactly match one of the selected materials.

```python
export_bundle(bpy.context, str(new_bundle_path), surface_profiles={
    "HairCard": {"blend_mode": "masked", "two_sided": True, "opacity_mask_clip": 0.4}
})
```

A masked or translucent profile requires an admitted alpha input; an opaque profile must not discard an alpha input. The graph backend preserves that explicit mode, two-sided policy and mask cutoff; unsupported glTF profile semantics use the graph route with an explicit preflight note. Without a profile, legacy opacity handling is unchanged.

## Optional preview: reuse Unreal's native glTF materials

The default `graph` backend reconstructs supported material inputs as editable native material graphs. The `native_gltf` backend instead asks Unreal Interchange to create material instances from a normalized material-only glTF companion; **FBX still owns the mesh, rig and slot names.** Request it in editor Python with:

```python
import blender_ue_bridge as b
report = b.import_bundle(str(bundle_manifest_path),
                         destination='/Game/BlenderUEBridgeNative',
                         material_backend='native_gltf')
print(report['material_backend'], report['material_backend_note'])
```

Replace `bundle_manifest_path` with the actual absolute manifest path. On Windows a corresponding optional Tools menu entry is **Import Blender Material Bundle (Native glTF Preview)...**. The script API is the independently tested route. Ensure native Interchange/glTF import support is available in the editor; no external glTF library is needed. The preview currently excludes Substrate. It validates ordinary PNG/JPEG inputs, compatible transparency, and shared packed metallic B / roughness G inputs. Separate incompatible scalar textures or unavailable native material infrastructure cause a reported fallback to `graph` **before** reserving the output asset folder. After import begins, errors stop rather than silently running a second importer. Check the actual backend in the receipt. To compare backends or redo an import, choose a different Unreal destination root: an identical bundle at the same root is a verification of existing assets, not a rebuild.

## Optional preview: bake bounded procedural channels

Strict export remains the default. For supported static, first-UV procedural graphs only, you can explicitly request a texture snapshot instead of manually rewiring a channel. In the export dialog select **Bake supported procedural channels** while keeping strict validation on, or in Blender Python:

```python
from blender_ue_bridge import export_bundle
export_bundle(bpy.context, str(new_bundle_path), strict=True,
              bake_procedural=True, bake_resolution=32)
```

Choose a new output directory. Available square resolutions are 32, 64, 128 or 256 pixels; the budget is 16 channel snapshots per bundle. Most snapshot channels require UV0 in the [0, 1] square, compatible UV names among material owners, and explicitly supported nodes: examples include UV-connected Noise, Color Ramp, Math, static POINT Mapping directly driven by UV0, and uniform RGBA Mix in MIX mode with an unlinked finite factor in [0,1]. It snapshots color, emission, roughness, metalness or opacity into PNGs; it does not bake full lighting, normals, displacement, arbitrary groups, animation, generated/object/world coordinates or advanced skin and hair shading. Snapshot textures clamp at the UV-domain boundary by default; color is sRGB and scalar maps are linear. A separately proven periodic scalar snapshot of a directly repeating Color image on canonical UV0 preserves wrap addressing, including tiled UV coordinates. Other out-of-domain graphs still reject. Nested static group outputs are eligible only when feeding a top-level Principled input and all bounded group contents, actual instance bindings and typed socket interfaces satisfy the guard. Group-enclosed BSDFs requiring a bake, unsupported even disconnected group nodes, dynamic/recursive groups and grouped periodic scalar bakes still reject. The source scene is not deliberately modified. Inspect bake warnings, resolution and visual quality before use. If a channel is outside the subset, strict mode rejects it rather than inventing an equivalent. An automatic bake is optional approximation, not a fidelity guarantee.

An exact identity POINT Mapping (explicit first-UV input, unlinked zero Location/Rotation, unit Scale) is a native direct-image pass-through rather than a bake. This preserves existing repeating texture coordinates, including the supported tangent-space Normal Map path. Nonidentity transforms on normals remain unsupported. The scalar-map color-space and component-selection checks are unchanged.

## If it does not match

- **Unsupported node or coordinate setup:** Keep strict mode on. It tells you when the source is outside the supported subset. Try the bounded opt-in bake above only when the graph meets its conditions. Otherwise, on a duplicate material, manually bake the relevant channel to a file and wire it directly to Principled BSDF over the first UV set. The bridge is not a general graph translator or general-purpose automatic baker.
- **Color/roughness looks wrong:** Use a PNG or JPEG color image for painted base color, but a non-color image for packed roughness, metalness or a normal map. Select the intended packed channel explicitly; do not encode data maps as sRGB. Use flat, repeating, linearly filtered image sampling. For a normal map use a tangent-space **Normal Map** node at strength 1. Compare bump direction as well as overall color.
- **Hair or skin differs:** Groom transfer, complex skin shading, physics, animation retargeting and scientific anatomy are out of scope. Only the separate opt-in bone Action path bakes a bounded clip; arbitrary animation stacks and geometry modifiers are not applied. Keep the established groom/character pipeline; do not replace it just to transfer material slots.
- **Name, path or destination collision:** Do not delete project assets. Check the receipt/log; give materials distinct FBX-safe names, then export to a fresh bundle. The goal is to fail rather than silently assign a material to the wrong slot. Use separate projects for isolated experiments.

See [existing transfer options](ALTERNATIVES.md) and the [release checklist](RELEASE-CHECKLIST.md).

### Optional diagnostic helper for existing USD/MaterialX sources

The installed UE Python source folder also contains `bridge_materialx.py`. This is a separate local derivative helper, not a replacement for Unreal's native importer or a Blender graph exporter. Call `normalize_usda(source_path, fresh_destination_directory)` in a Python environment that already has USD `pxr` bindings (the tested Blender environment supplies them); the helper needs no mandatory external dependency at installation time. It admits a bounded single-layer local USDA, rejects unsafe dependencies, plans stock identity wrappers for overlapping graph output roots, and records color-space and lobe diagnostics without inventing a shader conversion. No engine assets are created by that helper. Import the reviewed derivative through the existing native path separately, inspect exact supported inputs, then compare render output. Unsupported lobe, color-space and layered-normal semantics remain unresolved.
