# Development preview: release checklist

**Installer availability, a successful import, and visual equivalence are three different claims.** Use the actual qualification receipt in the handoff to decide what has passed; the checks below are acceptance criteria, not results. Never advertise an untested Blender/UE version.

## Candidate scope

Portable, local transfer of material intent for a selected FBX character. Start with one active Principled BSDF and direct texture/scalar inputs for color, roughness, metallic, tangent-space normal, alpha and emission. The plugin should use native UE asset import and material editing. Its purpose is not a new geometry decoder, groom importer, rig solver, general shader transpiler or clinical anatomy tool.

**Known non-goal:** no guarantee that a material looks identical across Cycles/Eevee and Unreal. The graph backend is the default. The optional native glTF backend composes Unreal Interchange material instances only where the normalized schema is representable; FBX remains the geometry source. Optional bounded UV0 channel baking snapshots supported static procedural inputs, not whole BSDFs. More complex procedural mixes, layering, subsurface skin, specialized eyes/hair, displacement, and non-default UV mapping require a manual bake, a dedicated UE shader or separate qualification. A warning/failure is preferable to silently returning a plausible but wrong character.

## Candidate-to-release gates

1. Record package hash, Blender version, UE version, target OS and actual code identity. Test from the delivered files in an empty stock project. An editor started from a custom fork is useful evidence only for that fork, not stock compatibility.
2. Run a positive character fixture with a rig, at least two uniquely named source material slots, a color swatch, a non-color roughness/metallic map, a directional tangent-space normal map and simple alpha/emission cases. Verify native mesh import and saved material assets, not just that Python returned with no exception. Reopen the project and inspect slot assignments, selected channel, sRGB/linear state, normal direction, and material properties. Test on each advertised engine version.
3. Run deliberate negatives: missing image, duplicate/ambiguous slot, unsupported shader branch, path outside the bundle, and occupied destination. Record what was changed or left untouched. A second import must have documented, verified behavior and must not overwrite an unrelated asset.
   - Qualify both `graph` and `native_gltf` on their advertised host/version. Verify expected native MaterialInstance parents and parameter readback, exact FBX slot assignment, and backend identity in receipt. Force a preflight-incompatible bundle (for instance unsupported packing) to verify graph fallback before content-directory reservation. Force a failure after import starts and establish fail-closed behavior, not a retry that modifies a partially created folder. For a comparison use independent destination roots.
   - For opt-in channel bakes, qualify supported graphs with known synthetic input, compare PNG pixels and imported material response, verify linear vs sRGB and clamp vs wrap, and confirm original source data remains unchanged. Test UV-domain overflow, missing/unsaved image, unsupported source coordinates/nodes and bounded budget rejection. Qualify only the specific bake roles and resolutions tested. Do not equate a finite UV snapshot with the original continuous procedural graph.
4. Compare Blender and Unreal renders using the same framing, neutral lighting, exposure, background and matched display transform as closely as possible. Check color and a normal-lit swatch, matte/gloss contrast, transparency and emissive in addition to the overall screenshot. Record tolerated differences before declaring a match. Keep one comparison sheet and the machine-readable receipt, not an image sequence.
5. Time the same character through native FBX and through this bridge from saved Blender scene to correct UE material slots. Count manual relinks, unsupported inputs and assets created. Record actual time, not a target extrapolated from a synthetic fixture.
6. Package only the allowlisted bridge sources, notices, public instructions and cleared synthetic fixture/test inputs. Verify archive members and hashes. On a clean machine, follow the quickstart without private paths, network services, clone history or private engine plugins.
7. Obtain project owner's approval for the exact version, license, artifacts and publication destination. No public release, third-party contact or public compatibility promise is implied by this build.

## Rights and provenance check

| Item | Release decision |
|---|---|
| New Blender add-on and Unreal editor scripts | Identify authors and owner; select and include appropriate license notices per component before public distribution. “Free” establishes price, not permission to redistribute. |
| Blender and Unreal | End-user prerequisites. Do not ship the Blender executable, Unreal binaries, engine source or third-party plugin code as part of this archive. Review the applicable extension and distribution terms for the intended channel. |
| Synthetic fixture | Keep its generator, origin and reproducible inputs. Include only textures, meshes and animation expressly cleared for the package. Reproducing a test with a licensed private asset is not a redistribution grant. |
| Third-party tools and historical research | Reference rather than bundle. If any donor code enters the distribution, record exact files/revisions, authors, upstream license, changes and required notices; reassess compatibility before the public build. |
| Private inputs | No original FBX from a collaborator; no private game art, anatomy datasets, scans, references, screenshots, absolute personal paths, project backups or donor archives. Obtain explicit rights before external testing of another person's asset. |

**Acceptance rule:** publish only the material/host combinations directly proved on the released package. Keep unsupported features visible in the feature list; expanding support is a separate decision.
