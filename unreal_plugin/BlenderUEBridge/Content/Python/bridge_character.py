"""Bounded native character import options and non-mutating readback.

Character metadata is an opt-in one-mesh/one-armature admission contract. Native
animation object names may legitimately differ from Blender action names.
"""
import math

def _get(obj,key): return obj.get_editor_property(key)
def _set(obj,key,value): obj.set_editor_property(key,value)
def _path(obj): return str(obj.get_path_name())
def _check(ok,message):
    if not ok:raise RuntimeError(message)

def configure_fbx(u,opt,mesh_type,spec):
    """Keep geometry FBX-native, opt in only to named source morphs/action."""
    anim=spec["animation"] if spec is not None else None
    _set(opt,"import_animations",anim is not None)
    if mesh_type=="skeletal":
        data=_get(opt,"skeletal_mesh_import_data")
        _set(data,"import_morph_targets",bool(spec and spec["morph_targets"]))
        if anim is not None:
            ad=_get(opt,"anim_sequence_import_data")
            _set(ad,"animation_length",u.FBXAnimationLengthImportType.FBXALIT_EXPORTED_TIME)
            _set(ad,"use_default_sample_rate",False)
            # UE native integer custom sample rate; fractional FPS stays native-auto.
            fps=anim["fps"]
            rate=int(round(fps)) if math.isclose(fps,round(fps),rel_tol=0,abs_tol=1e-6) else 0
            _set(ad,"custom_sample_rate",rate)
            _set(ad,"import_bone_tracks",True)

def _info_name(info):
    return str(_get(info,"name"))

def _bones_and_morphs(u,mesh):
    # Prefer editor subsystem native read-only introspection (no actor or world).
    editor=None
    if hasattr(u,"SkeletalMeshEditorSubsystem") and hasattr(u,"get_editor_subsystem"):
        editor=u.get_editor_subsystem(u.SkeletalMeshEditorSubsystem)
    if editor is not None and hasattr(editor,"list_bones"):
        infos=editor.list_bones(mesh)
        bones=[_info_name(info) for info in infos]
        parents={_info_name(info):str(_get(info,"parent_name")) for info in infos}
    else:
        # Older stock versions: transient unattached component, never a placed actor.
        component=u.SkeletalMeshComponent()
        if hasattr(component,"set_skinned_asset_and_update"):
            component.set_skinned_asset_and_update(mesh,True)
        else:
            component.set_skeletal_mesh(mesh)
        bones=[str(component.get_bone_name(i)) for i in range(component.get_num_bones())]
        parents={name:str(component.get_parent_bone(name)) for name in bones}
    if editor is not None and hasattr(editor,"list_morph_targets"):
        morph_rows=editor.list_morph_targets(mesh)
        morphs={_info_name(info):sorted(int(i) for i in _get(info,"lod_indices")) for info in morph_rows}
        _check(len(morphs)==len(morph_rows),"Duplicate native morph target names")
        _check(all(0 in indices for indices in morphs.values()),"Imported morph target lacks base LOD data")
    else:
        targets=mesh.get_morph_targets() if hasattr(mesh,"get_morph_targets") else _get(mesh,"morph_targets")
        morphs={str(target.get_name()):None for target in targets}
        _check(len(morphs)==len(targets),"Duplicate native morph target names")
    return bones,parents,morphs

def read_character(u,meshes,geo,spec):
    """Read back each promised character capability or raise before a receipt.
    Geo includes all freshly imported native objects, not only top-level meshes.
    """
    _check(len(meshes)==1 and isinstance(meshes[0],u.SkeletalMesh),"Opt-in character requires exactly one native skeletal mesh")
    mesh=meshes[0]
    skeleton=_get(mesh,"skeleton")
    _check(skeleton is not None,"Native character skeleton missing")
    bones,parents,morphs=_bones_and_morphs(u,mesh)
    expected=set(spec["bones"])
    extra=set(bones)-expected
    _check(len(bones)==len(set(bones)) and expected<=set(bones),"Native bone identity mismatch")
    # FBX may introduce the exported armature object as a synthetic root.
    _check(not extra or (extra=={spec["armature"]} and parents[spec["armature"]] in ("","None")),
           "Unexpected native bones beyond source and its optional armature root")
    _check(set(morphs)==set(spec["morph_targets"]),"Native morph target identity mismatch")
    animation_cls=getattr(u,"AnimSequence",None)
    _check(animation_cls is not None or spec["animation"] is None,"Native AnimSequence readback unavailable")
    clips=[x for x in geo if animation_cls is not None and isinstance(x,animation_cls)]
    wanted=spec["animation"]
    _check(len(clips)==(1 if wanted is not None else 0),"Unexpected native animation sequence count")
    result={"source":spec,"mesh":_path(mesh),"skeleton":_path(skeleton),
            "bones":bones,"bone_parents":parents,"morph_targets":morphs,"animation":None}
    if wanted is not None:
        clip=clips[0]
        clip_skeleton=_get(clip,"skeleton")
        _check(clip_skeleton is not None and _path(clip_skeleton)==_path(skeleton),"Imported animation uses a different skeleton")
        duration=float(clip.get_play_length())
        fps=wanted["fps"]
        tolerance=max(1e-4,0.51/fps)
        _check(math.isfinite(duration) and duration>0 and abs(duration-wanted["expected_duration_seconds"])<=tolerance,
               "Imported animation duration differs from the source frame range")
        library=getattr(u,"AnimationLibrary",None) or getattr(u,"AnimationBlueprintLibrary",None)
        _check(library is not None,"Native animation frame/key readback unavailable")
        frames=int(library.get_num_frames(clip))
        keys=int(library.get_num_keys(clip))
        raw_tracks=library.get_animation_track_names(clip)
        track_names=[str(x) for x in raw_tracks] if raw_tracks is not None else []
        library_track_names=list(track_names)
        track_api="animation_library"
        _check(frames>0 and keys==frames+1,"Invalid native sampled animation frame/key count")
        # UE animation tracks are FName identities: native code can return a
        # lower-case display spelling even when the skeleton preserves capitals.
        # Resolve ONLY by the existing skeleton's case-insensitive FName names,
        # reject all collisions/unknowns, and preserve original raw evidence.
        by_fold={b.casefold():b for b in bones}
        _check(len(by_fold)==len(bones),"Native skeleton bone FName collision")
        def canonical(names):
            folded=[name.casefold() for name in names]
            if not folded or len(folded)!=len(set(folded)) or not all(n in by_fold for n in folded):
                return None
            values=[by_fold[n] for n in folded]
            return values if set(values)&expected else None
        tracks=canonical(track_names)
        model_tracks=None
        model_error=None
        if tracks is None:
            # Native UAnimationBlueprintLibrary delegates to IAnimationDataModel.
            # Some Python builds expose the output array imperfectly. A direct
            # model readback is permitted only when the library returned no
            # tracks and the actual native model supplies a valid set.
            try:
                model=_get(clip,"data_model_interface")
                if model is not None and hasattr(model,"get_bone_track_names"):
                    model_raw=model.get_bone_track_names()
                    model_tracks=[str(x) for x in model_raw] if model_raw is not None else []
                else:
                    model_error="Native data model interface unavailable"
            except (AttributeError,TypeError,KeyError,RuntimeError) as exc:
                model_error=str(exc)
            if not track_names and model_tracks is not None and canonical(model_tracks) is not None:
                track_names=model_tracks
                tracks=canonical(track_names)
                track_api="native_animation_data_model"
        _check(tracks is not None,"Native animation bone tracks absent or incompatible with character. "
               "Expected source bones=%r, native bones=%r, raw return (%s)=%r, tracks=%r, model_tracks=%r, model_error=%r"
               % (sorted(expected),bones,type(raw_tracks).__name__,raw_tracks,track_names,model_tracks,model_error))
        evaluation=wanted.get("evaluation")
        if evaluation is not None:
            _check(evaluation.get("mode")=="sampled_same_armature_constraints"
                   and set(evaluation.get("changing_bones",()))<=expected
                   and bool(evaluation.get("changing_bones")),
                   "Invalid evaluated animation source declaration")
            _check(set(evaluation["changing_bones"])<=set(tracks),
                   "Native animation missing a declared changing evaluated bone track")
        # Output sampling may be retimed by native importer; record rather than
        # invent a source-action identity or assert exact per-key pose parity.
        result["animation"]={"path":_path(clip),"name":str(clip.get_name()),
            "source_action":wanted["source_action"],"duration_seconds":duration,
            "duration_tolerance_seconds":tolerance,"sampled_frames":frames,"sampled_keys":keys,
            "sampled_fps":frames/duration,"tracks":tracks,"raw_track_names":track_names,
            "library_raw_track_names":library_track_names,"track_readback_api":track_api}
        if evaluation is not None:
            result["animation"]["evaluation"]={"source":evaluation,
                "changing_tracks_present":True,
                "transform_parity":"not established by native track identity readback"}
    return result
