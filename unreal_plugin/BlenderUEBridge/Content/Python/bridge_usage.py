"""Usage qualification for newly created bridge-owned native materials."""
def _usage(u):
    return u.MaterialUsage.MATUSAGE_SKELETAL_MESH

def has_skeletal_usage(u, material):
    mel=u.MaterialEditingLibrary
    if hasattr(mel,"has_material_usage"):
        return bool(mel.has_material_usage(material,_usage(u)))
    # Compatibility for older stock UE graph materials. Never infer MI usage
    # from a base property or change its parent to make readback pass.
    if isinstance(material,u.Material):
        return bool(material.get_editor_property("used_with_skeletal_mesh"))
    raise RuntimeError("Native skeletal material usage readback is unavailable")

def instance_usage_supported(u):
    mel=u.MaterialEditingLibrary
    return all(hasattr(mel,key) for key in ("has_material_usage","set_material_usage_override")) and hasattr(u,"MaterialUsage")

def enable_skeletal_usage(u, material):
    """Enable the skeletal permutation only on a generated asset.
    Never mutate an engine/plugin parent material to satisfy instance usage.
    """
    mel=u.MaterialEditingLibrary
    if not has_skeletal_usage(u,material):
        if isinstance(material,u.Material):
            if hasattr(mel,"set_base_material_usage"):
                mel.set_base_material_usage(material,_usage(u),True)
            elif hasattr(mel,"set_material_usage"):
                result=mel.set_material_usage(material,_usage(u))
                if isinstance(result,tuple):result=result[0]
                if not result:raise RuntimeError("Native material usage enablement failed")
            else:
                material.set_editor_property("used_with_skeletal_mesh",True)
        elif isinstance(material,u.MaterialInstanceConstant):
            if not instance_usage_supported(u):
                raise RuntimeError("Native material instance skeletal usage override unavailable")
            mel.set_material_usage_override(material,_usage(u),True,True)
        else:
            raise RuntimeError("Unsupported generated material type for skeletal usage")
    if not has_skeletal_usage(u,material):
        raise RuntimeError("Skeletal material usage flag did not persist")
