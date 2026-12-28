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

## Development preview

See the [quickstart](docs/QUICKSTART.md), [qualification results](docs/QUALIFICATION.md) and [release checklist](docs/RELEASE-CHECKLIST.md). A generated skeletal fixture has passed on Blender 5.3.1 and one installed Unreal 5.9 editor build; pristine stock builds and visual fidelity remain unverified. This is not a general, lossless shader-graph translator. No release artifacts are published yet.

### Try the development preview

Download the source from **Code → Download ZIP**, or clone the repository. From its root, run:

```sh
python package_addons.py
```

The script creates two local install archives in `dist/`: the Blender add-on and the Unreal project plugin. Use the [quickstart](docs/QUICKSTART.md) to enable both and test a material bundle in a disposable project. No cloud account, extra Python packages or build of the engine are needed.

## License

[Apache-2.0](LICENSE).
