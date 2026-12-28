# UnrealBlender development contract

## Objective
Transfer Blender-authored character materials to Unreal with native asset pipelines. Preserve geometry, skinning and named material slots; do not silently substitute a different material or flatten unsupported shading.

## Working rules
- Inspect and reuse existing source and native host capabilities before adding dependencies or translators.
- Keep Blender export, neutral material representation and Unreal editor import responsibilities separate. Use explicit static/skeletal intent and validated, bounded input paths.
- Never overwrite unrelated project assets. A failed import must report the boundary; repeated imports must verify the existing assets rather than blindly duplicate or overwrite them.
- Report unsupported graphs, noncanonical UVs and specialized shaders explicitly. Bake supported material channels without changing the original Blender file; do not claim arbitrary shader equivalence.
- Test with synthetic or explicitly redistribution-cleared assets. Never commit private character models, proprietary assets, credentials, cache trees, or unrelated engine code.
- Distinguish offline unit tests, actual host imports, renderer compilation, visual fidelity, install compatibility and performance. Do not promote a result beyond its observed stage.
- Do not trigger remote CI, deployments, tags or release publishing without owner authorization. Keep the README concise and link detailed documentation.
