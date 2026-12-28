# UnrealBlender

An open-source Blender → Unreal Engine material-transfer bridge.

**Status: active development. No public release yet.**

The goal is to finish material authoring in Blender and transfer it into Unreal without rebuilding each material manually. UnrealBlender uses native asset-import workflows and aims to preserve character geometry, rigging, material assignments and supported PBR parameters.

## Direction

- Native FBX geometry and skeletal import.
- Portable material metadata with explicit texture channels and color spaces.
- Reusable native Unreal materials and material instances.
- Explicit diagnostics and baking for material graphs that cannot be translated directly.
- Repeatable import and visual fidelity qualification on supported stock Unreal versions.

Supported versions, installation instructions and verified limitations will be documented alongside the first release. This is not a general, lossless shader-graph translator.

## License

[Apache-2.0](LICENSE).
