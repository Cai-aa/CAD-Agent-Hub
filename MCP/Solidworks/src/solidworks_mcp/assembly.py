from __future__ import annotations

import math
from collections.abc import Iterator
from pathlib import Path
from threading import local
from typing import Any

from .contracts import ContractError, require_text
from .interactive import _persist_token, _resolve_token
from .safety import SafetyError, same_com_object


_DOC_PART = 1
_DOC_ASSEMBLY = 2
_SUPPRESSION_NAMES = {0: "suppressed", 1: "lightweight", 2: "fully_resolved", 3: "resolved", 4: "fully_lightweight", 5: "internal_id_mismatch"}
_SUPPRESSION_VALUES = {"suppressed": 0, "resolved": 2, "lightweight": 4}
_CONSTRAINT_NAMES = {1: "unknown", 2: "under_constrained", 3: "fully_constrained", 4: "over_constrained", 5: "no_solution", 6: "invalid_solution", 7: "autosolve_off"}
_MATE_TYPES = {
    "coincident": 0,
    "concentric": 1,
    "perpendicular": 2,
    "parallel": 3,
    "tangent": 4,
    "distance": 5,
    "angle": 6,
    "lock": 16,
    # SolidWorks represents limit mates with the standard distance/angle
    # mate types plus distinct upper and lower values.
    "limit_distance": 5,
    "limit_angle": 6,
    "hinge": 22,
}
_MATE_ALIGNMENTS = {"aligned": 0, "anti_aligned": 1, "closest": 2}
_MATE_TYPE_NAMES = {code: name for name, code in _MATE_TYPES.items() if not name.startswith("limit_")}
_MATE_ALIGNMENT_NAMES = {code: name for name, code in _MATE_ALIGNMENTS.items()}
_SOLIDWORKS_TYPE_LIBRARY = "{83A33D31-27C5-11CE-BFD4-00400513BB57}"
_ASSEMBLY_INTERFACE_IDS = {
    "IFace2": "{4A8BA4D8-DA25-4B75-8E2D-4922B74D81ED}",
    "ISurface": "{83A33D40-27C5-11CE-BFD4-00400513BB57}",
    "IEntity": "{83A33D65-27C5-11CE-BFD4-00400513BB57}",
    "IFeature": "{83A33D38-27C5-11CE-BFD4-00400513BB57}",
    "IMate2": "{B09D234A-7581-408E-B3B3-FC0A514AAFA8}",
    "IMateEntity2": "{CE7FE69D-BCFA-441F-A37D-E740546458A4}",
}
_interface_cache = local()


def _assembly_interface(obj: Any, name: str) -> Any:
    dispatch = getattr(obj, "_oleobj_", None)
    if dispatch is None:
        return obj
    import pythoncom  # type: ignore
    from win32com.client import dynamic  # type: ignore

    # Variant results can expose a generic IDispatch that lacks the member's name.
    if not hasattr(_interface_cache, "type_library"):
        _interface_cache.type_library = pythoncom.LoadRegTypeLib(_SOLIDWORKS_TYPE_LIBRARY, 65535, 65535, 0)
        _interface_cache.type_infos = {}
    iid = pythoncom.MakeIID(_ASSEMBLY_INTERFACE_IDS[name])
    if name not in _interface_cache.type_infos:
        _interface_cache.type_infos[name] = _interface_cache.type_library.GetTypeInfoOfGuid(iid)
    pointer = dispatch.QueryInterface(iid, pythoncom.IID_IDispatch)
    return dynamic.Dispatch(pointer, name, typeinfo=_interface_cache.type_infos[name])


def _com_value(obj: Any, name: str, *args: Any) -> Any:
    member = getattr(obj, name)
    if callable(member) and (args or not hasattr(member, "_oleobj_")):
        return member(*args)
    return member


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _require_assembly(model: Any) -> Any:
    if int(_com_value(model, "GetType")) != _DOC_ASSEMBLY:
        raise ContractError("The active SolidWorks document must be an assembly")
    return model


def _components(model: Any) -> list[Any]:
    assembly = _require_assembly(model)
    try:
        return _as_list(_com_value(assembly, "GetComponents", False))
    except Exception:
        configuration = getattr(model.ConfigurationManager, "ActiveConfiguration")
        root = _com_value(configuration, "GetRootComponent3", True)
        result: list[Any] = []

        def walk(component: Any) -> None:
            for child in _as_list(_com_value(component, "GetChildren")):
                result.append(child)
                walk(child)

        walk(root)
        return result


def _component_name(component: Any) -> str:
    return str(_com_value(component, "Name2"))


def _assembly_context(model: Any) -> dict[str, str]:
    return {
        "title": str(_com_value(model, "GetTitle")),
        "path": str(_com_value(model, "GetPathName")),
        "configuration": str(model.ConfigurationManager.ActiveConfiguration.Name),
    }


def _component(model: Any, name: str) -> Any:
    exact = require_text(name, "component_name")
    components = _components(model)
    matches = [component for component in components if _component_name(component) == exact]
    if len(matches) != 1:
        raise ContractError(
            f"Expected one exact component named '{exact}', found {len(matches)}. "
            f"Available: {[_component_name(item) for item in components]}"
        )
    return matches[0]


def _optional(component: Any, name: str, default: Any = None, *args: Any) -> Any:
    try:
        return _com_value(component, name, *args)
    except Exception:
        return default


def _component_record(component: Any) -> dict[str, Any]:
    suppression = int(_optional(component, "GetSuppression2", -1))
    constrained = int(_optional(component, "GetConstrainedStatus", 1))
    solving = int(_optional(component, "Solving", -1))
    visible = int(_optional(component, "Visible", -1))
    transform_data: list[float] = []
    try:
        try:
            transform = _com_value(component, "GetTotalTransform", True)
        except Exception:
            transform = _com_value(component, "Transform2")
        raw_transform = _com_value(transform, "ArrayData")
        if isinstance(raw_transform, tuple) and len(raw_transform) == 1 and isinstance(raw_transform[0], (list, tuple)):
            raw_transform = raw_transform[0]
        transform_data = [float(value) for value in raw_transform]
    except Exception:
        transform_data = []
    return {
        "name": _component_name(component),
        "path": str(_optional(component, "GetPathName", "")),
        "referenced_configuration": str(_optional(component, "ReferencedConfiguration", "")) or None,
        "suppression_state": _SUPPRESSION_NAMES.get(suppression, f"unknown_{suppression}"),
        "suppression_code": suppression,
        "visible": visible == 1,
        "visibility_code": visible,
        "fixed": bool(_optional(component, "IsFixed", False)),
        "solving": "flexible" if solving == 1 else "rigid" if solving == 0 else "not_applicable",
        "constrained_status": _CONSTRAINT_NAMES.get(constrained, f"unknown_{constrained}"),
        "constrained_status_code": constrained,
        "translation_mm": [value * 1000.0 for value in transform_data[9:12]] if len(transform_data) >= 12 else None,
        "rotation_matrix": transform_data[:9] if len(transform_data) >= 9 else None,
    }


def inspect_assembly(model: Any) -> dict[str, Any]:
    components = [_component_record(component) for component in _components(model)]
    summary: dict[str, int] = {}
    for component in components:
        status = component["constrained_status"]
        summary[status] = summary.get(status, 0) + 1
    return {
        "ok": True,
        "operation": "inspect_assembly",
        "component_count": len(components),
        "constraint_summary": summary,
        "components": components,
    }


def _mate_features(feature: Any) -> Iterator[tuple[Any, str]]:
    current = _com_value(_assembly_interface(feature, "IFeature"), "GetFirstSubFeature")
    while current is not None:
        current = _assembly_interface(current, "IFeature")
        feature_type = str(_com_value(current, "GetTypeName2"))
        if feature_type.startswith("Mate") and feature_type not in {"MateGroup", "MateFolder"}:
            yield current, feature_type
        else:
            yield from _mate_features(current)
        current = _com_value(current, "GetNextSubFeature")


def _mate_feature_status(feature: Any) -> tuple[int | None, bool | None]:
    try:
        import pythoncom  # type: ignore
        from win32com.client import VARIANT  # type: ignore

        warning = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_BOOL, False)
        code = int(_com_value(feature, "GetErrorCode2", warning))
        return code, bool(warning.value) if code else None
    except Exception:
        result = _optional(feature, "GetErrorCode2")
        if isinstance(result, tuple) and len(result) == 2:
            code, is_warning = result
            return int(code), bool(is_warning) if code else None
        return _optional(feature, "GetErrorCode"), None


def _mate_entity_record(mate: Any, index: int) -> dict[str, Any]:
    entity = _optional(mate, "MateEntity", None, index)
    if entity is None:
        return {"index": index, "status": "unavailable"}
    try:
        entity = _assembly_interface(entity, "IMateEntity2")
        component = _com_value(entity, "ReferenceComponent")
        component_name = _component_name(component) if component is not None else None
        component_status = "component" if component_name else "assembly_or_unavailable"
    except Exception:
        component_name = None
        component_status = "unavailable"
    return {
        "index": index,
        "status": "read",
        "component_name": component_name,
        "component_status": component_status,
        "geometric_reference_type_code": _optional(entity, "ReferenceType"),
        "selection_type_code": _optional(entity, "ReferenceType2"),
    }


def list_mates(model: Any, limit: int = 100) -> dict[str, Any]:
    """Read mate features owned by the active assembly and configuration."""
    _require_assembly(model)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
        raise ContractError("limit must be an integer from 1 through 200")
    rows: list[dict[str, Any]] = []
    truncated = False
    feature_count = int(_com_value(model, "GetFeatureCount"))
    for position in reversed(range(feature_count)):
        feature = _com_value(model, "FeatureByPositionReverse", position)
        if feature is None:
            continue
        if _com_value(feature, "GetTypeName2") == "MateGroup":
            for mate_feature, feature_type in _mate_features(feature):
                if len(rows) == limit:
                    truncated = True
                    break
                mate = _optional(mate_feature, "GetSpecificFeature2")
                try:
                    mate = _assembly_interface(mate, "IMate2")
                except Exception:
                    mate = None
                count = _optional(mate, "GetMateEntityCount")
                mate_type = _optional(mate, "Type")
                alignment = _optional(mate, "Alignment")
                suppressed = _as_list(_optional(mate_feature, "IsSuppressed2", None, 1, None))
                error_code, is_warning = _mate_feature_status(mate_feature)
                rows.append({
                    "name": str(mate_feature.Name),
                    "feature_type": feature_type,
                    "mate_type": _MATE_TYPE_NAMES.get(mate_type, feature_type),
                    "mate_type_code": mate_type,
                    "alignment": _MATE_ALIGNMENT_NAMES.get(alignment),
                    "alignment_code": alignment,
                    "suppressed": bool(suppressed[0]) if suppressed else None,
                    "feature_error_code": error_code,
                    "feature_warning": is_warning,
                    "entity_count": count,
                    "entities": [_mate_entity_record(mate, index) for index in range(count or 0)],
                })
        if truncated:
            break
    return {"ok": True, "assembly_context": _assembly_context(model), "mate_count": len(rows),
            "truncated": truncated, "mates": rows}


def _component_bodies(component: Any, body_type: int) -> list[Any]:
    try:
        import pythoncom  # type: ignore
        from win32com.client import VARIANT  # type: ignore

        body_info = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_VARIANT, None)
        result = _com_value(component, "GetBodies3", body_type, body_info)
    except Exception:
        result = _com_value(component, "GetBodies3", body_type)
    if isinstance(result, tuple) and len(result) == 2 and (
        result[0] is None or isinstance(result[0], (list, tuple))
    ):
        result = result[0]
    return _as_list(result)


def _body_faces(body: Any) -> Iterator[Any]:
    face = _com_value(body, "GetFirstFace")
    while face is not None:
        face = _assembly_interface(face, "IFace2")
        yield face
        face = _com_value(face, "GetNextFace")


def list_component_faces(
    model: Any,
    component_name: str,
    surface_type: str = "all",
    limit: int = 100,
) -> dict[str, Any]:
    """Find mate faces on one exact part instance using assembly-context geometry."""
    if surface_type not in {"all", "plane", "cylinder"}:
        raise ContractError("surface_type must be all, plane, or cylinder")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
        raise ContractError("limit must be an integer from 1 through 200")
    component = _component(model, component_name)
    if bool(_optional(component, "IsSuppressed")):
        raise ContractError(f"Component is suppressed in the active configuration: {component_name}")
    component_name = _component_name(component)
    if Path(_optional(component, "GetPathName", "") or "").suffix.lower() == ".sldasm":
        raise ContractError(f"Select a part inside the subassembly: {component_name}")
    context = _assembly_context(model)
    # GetBodies3 reads the instance's geometry in the active assembly, including assembly cuts.
    bodies = _component_bodies(component, 0) + _component_bodies(component, 1)
    rows: list[dict[str, Any]] = []
    result = {"ok": True, "assembly_context": context, "component_name": component_name,
              "body_count": len(bodies), "faces": rows}
    for body_index, body in enumerate(bodies):
        for face in _body_faces(body):
            surface = _assembly_interface(_com_value(face, "GetSurface"), "ISurface")
            cylinder = bool(_optional(surface, "IsCylinder"))
            kind = "cylinder" if cylinder else "plane" if _optional(surface, "IsPlane") else "other"
            if surface_type != "all" and kind != surface_type:
                continue
            if len(rows) == limit:
                return {**result, "face_count": len(rows), "truncated": True}
            feature = _optional(face, "GetFeature")
            token = _persist_token(model, _assembly_interface(face, "IEntity"))
            parameters = _as_list(_optional(surface, "CylinderParams")) if cylinder else []
            rows.append({
                "surface_type": kind,
                "body_index": body_index,
                "feature_name": _optional(feature, "Name"),
                "area_mm2": float(_com_value(face, "GetArea")) * 1_000_000.0,
                "radius_mm": float(parameters[6]) * 1000.0 if len(parameters) >= 7 else None,
                "mate_reference": {
                    "reference_token": token, "component_name": component_name, "assembly_context": context
                } if token else None,
            })
    return {**result, "face_count": len(rows), "truncated": False}


def _open_native_component(app: Any, path: Path) -> Any:
    doc_type = _DOC_PART if path.suffix.lower() == ".sldprt" else _DOC_ASSEMBLY
    try:
        result = app.OpenDoc6(str(path), doc_type, 1, "", 0, 0)
        if isinstance(result, tuple):
            return result[0]
        return result
    except Exception:
        try:
            import pythoncom  # type: ignore
            from win32com.client import VARIANT  # type: ignore

            errors = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
            warnings = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
            return app.OpenDoc6(str(path), doc_type, 1, "", errors, warnings)
        except ImportError as exc:
            raise RuntimeError("pywin32 is required to preload assembly components") from exc


def insert_component(
    app: Any,
    model: Any,
    path: str,
    configuration: str | None = None,
    position_mm: list[float] | None = None,
    *,
    fixed: bool = False,
) -> dict[str, Any]:
    assembly = _require_assembly(model)
    source = Path(require_text(path, "path")).expanduser().resolve()
    if source.suffix.lower() not in {".sldprt", ".sldasm"} or not source.is_file():
        raise ContractError(f"path must be an existing .sldprt or .sldasm file: {source}")
    position = position_mm if position_mm is not None else [0.0, 0.0, 0.0]
    if not isinstance(position, (list, tuple)) or len(position) != 3:
        raise ContractError("position_mm must contain exactly three coordinates")
    try:
        coordinates = [float(value) / 1000.0 for value in position]
    except (TypeError, ValueError) as exc:
        raise ContractError("position_mm coordinates must be numbers") from exc

    loaded = _open_native_component(app, source)
    if loaded is None:
        raise RuntimeError(f"SolidWorks could not preload component: {source}")
    # Opening the source may activate it. Reactivate the captured assembly before insertion.
    title = str(_com_value(model, "GetTitle"))
    if not same_com_object(getattr(app, "ActiveDoc", None), model):
        app.ActivateDoc3(title, False, 1, 0)  # swDontRebuildActiveDoc
    if not same_com_object(getattr(app, "ActiveDoc", None), model):
        raise SafetyError("DOCUMENT_CHANGED", "The bound assembly is no longer active")
    try:
        component = _com_value(
            assembly,
            "AddComponent5",
            str(source),
            0,
            "",
            configuration is not None,
            configuration or "",
            *coordinates,
        )
    except Exception:
        # Some late-bound SolidWorks COM hosts reject AddComponent5's mixed
        # enum/VARIANT_BOOL signature even though the component is preloaded.
        # AddComponent2 is the compatible native insertion path when no
        # configuration override is requested.
        if configuration is not None:
            raise
        component = _com_value(assembly, "AddComponent2", str(source), *coordinates)
    if component is None:
        raise RuntimeError(f"SolidWorks failed to insert component: {source}")
    if fixed:
        _select_component(model, component)
        _com_value(assembly, "FixComponent")
        model.ClearSelection2(True)
    _com_value(model, "EditRebuild3")
    return {
        "ok": True,
        "operation": "insert_component",
        "component": _component_record(component),
        "requested_position_mm": [float(value) for value in position],
        "placement_precision": "approximate until constrained by mates",
    }


def _select_component(model: Any, component: Any) -> None:
    model.ClearSelection2(True)
    selected = False
    try:
        selected = bool(_com_value(component, "Select4", False, None, False))
    except Exception:
        try:
            selected = bool(_com_value(component, "Select2", False, 0))
        except Exception:
            import pythoncom  # type: ignore
            from win32com.client import VARIANT  # type: ignore

            null_callout = VARIANT(pythoncom.VT_DISPATCH, None)
            selected = bool(
                _com_value(
                    model.Extension,
                    "SelectByID2",
                    _component_name(component),
                    "COMPONENT",
                    0.0,
                    0.0,
                    0.0,
                    False,
                    0,
                    null_callout,
                    0,
                )
            )
    if not selected:
        raise RuntimeError(f"Could not select component: {_component_name(component)}")


def set_component_state(
    model: Any,
    component_name: str,
    *,
    fixed: bool | None = None,
    visible: bool | None = None,
    suppression: str | None = None,
    solving: str | None = None,
    referenced_configuration: str | None = None,
    rebuild: bool = True,
) -> dict[str, Any]:
    assembly = _require_assembly(model)
    component = _component(model, component_name)
    before = _component_record(component)
    if suppression is not None:
        normalized = str(suppression).strip().lower()
        if normalized not in _SUPPRESSION_VALUES:
            raise ContractError("suppression must be suppressed, resolved, or lightweight")
        result = int(_com_value(component, "SetSuppression2", _SUPPRESSION_VALUES[normalized]))
        if result not in {2, 3}:
            raise RuntimeError(f"SolidWorks could not set suppression state (status={result})")
    if visible is not None:
        setattr(component, "Visible", 1 if visible else 0)
    if fixed is not None:
        _select_component(model, component)
        _com_value(assembly, "FixComponent" if fixed else "UnfixComponent")
    if referenced_configuration is not None:
        setattr(component, "ReferencedConfiguration", require_text(referenced_configuration, "referenced_configuration"))
    if solving is not None:
        normalized_solving = str(solving).strip().lower()
        if normalized_solving not in {"rigid", "flexible"}:
            raise ContractError("solving must be rigid or flexible")
        _select_component(model, component)
        current_suppression = int(_optional(component, "GetSuppression2", 2))
        current_visibility = int(_optional(component, "Visible", 1)) == 1
        current_reference = str(_optional(component, "ReferencedConfiguration", ""))
        exclude = bool(_optional(component, "ExcludeFromBOM", False))
        envelope = bool(_optional(component, "IsEnvelope", False))
        solving_value = 1 if normalized_solving == "flexible" else 0
        try:
            changed = bool(
                _com_value(
                    assembly,
                    "CompConfigProperties6",
                    current_suppression,
                    solving_value,
                    current_visibility,
                    bool(current_reference),
                    current_reference,
                    exclude,
                    envelope,
                    0,
                )
            )
        except (AttributeError, TypeError):
            changed = bool(
                _com_value(
                    assembly,
                    "CompConfigProperties5",
                    current_suppression,
                    solving_value,
                    current_visibility,
                    bool(current_reference),
                    current_reference,
                    exclude,
                    envelope,
                )
            )
        if not changed:
            raise RuntimeError(f"SolidWorks could not set component solving state to {normalized_solving}")
    model.ClearSelection2(True)
    if rebuild:
        _com_value(model, "EditRebuild3")
    return {
        "ok": True,
        "operation": "set_component_state",
        "before": before,
        "after": _component_record(component),
        "rebuilt": bool(rebuild),
    }


def _mate_error_call(assembly: Any, arguments: tuple[Any, ...]) -> tuple[Any, int]:
    initial_error: Exception
    try:
        result = assembly.AddMate5(*arguments, 0)
        if isinstance(result, tuple):
            mate = result[0] if result else None
            if mate is not None:
                return mate, int(result[1]) if len(result) > 1 else 0
        elif result is not None:
            return result, 0
        initial_error = RuntimeError("AddMate5 returned no mate")
    except Exception as exc:
        initial_error = exc
    try:
        import pythoncom  # type: ignore
        from win32com.client import VARIANT  # type: ignore
    except ImportError as exc:
        raise RuntimeError("pywin32 is required to create assembly mates") from exc

    # Late-bound SolidWorks 2025 can reject AddMate5 even with a typed
    # by-reference status argument.  The older native entry points accept
    # the same selected references with progressively shorter signatures.
    attempts = (("AddMate5", arguments), ("AddMate4", arguments[:-1]), ("AddMate3", arguments[:-2]))
    errors = [f"AddMate5(untyped): {type(initial_error).__name__}: {initial_error}"]
    last_status = 0
    for method_name, method_arguments in attempts:
        status = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
        try:
            mate = _com_value(assembly, method_name, *method_arguments, status)
            if isinstance(mate, tuple):
                mate = mate[0] if mate else None
            last_status = int(status.value)
            if mate is not None:
                return mate, last_status
            errors.append(f"{method_name}: returned no mate (status={last_status})")
        except Exception as exc:
            errors.append(f"{method_name}: {type(exc).__name__}: {exc}")
    raise RuntimeError("SolidWorks mate API calls failed; " + "; ".join(errors))


def _select_named_mate_reference(model: Any, reference: dict[str, Any], append: bool) -> bool:
    args = (reference["name"], reference["entity_type"], 0.0, 0.0, 0.0, append, reference["mark"])
    try:
        return bool(_com_value(model.Extension, "SelectByID2", *args, None, 0))
    except Exception:
        import pythoncom  # type: ignore
        from win32com.client import VARIANT  # type: ignore

        callout = VARIANT(pythoncom.VT_DISPATCH, None)
        return bool(_com_value(model.Extension, "SelectByID2", *args, callout, 0))


def add_mate(
    model: Any,
    mate_type: str,
    references: list[dict[str, Any]],
    *,
    mate_name: str | None = None,
    alignment: str = "closest",
    flip: bool = False,
    distance_mm: float = 0.0,
    lower_limit_mm: float | None = None,
    upper_limit_mm: float | None = None,
    angle_deg: float = 0.0,
    lower_limit_deg: float | None = None,
    upper_limit_deg: float | None = None,
    lock_rotation: bool = False,
    rebuild: bool = True,
) -> dict[str, Any]:
    assembly = _require_assembly(model)
    normalized_type = str(mate_type).strip().lower()
    normalized_alignment = str(alignment).strip().lower()
    if normalized_type not in _MATE_TYPES:
        raise ContractError(f"mate_type must be one of: {', '.join(_MATE_TYPES)}")
    if normalized_alignment not in _MATE_ALIGNMENTS:
        raise ContractError("alignment must be aligned, anti_aligned, or closest")
    if not isinstance(references, list) or len(references) < 2:
        raise ContractError("references must contain at least two selection objects")
    normalized_refs: list[dict[str, Any]] = []
    resolved_entities: dict[int, Any] = {}
    for index, reference in enumerate(references):
        if not isinstance(reference, dict):
            raise ContractError(f"references[{index}] must be an object")
        mark = int(reference.get("mark", 1))
        if "reference_token" in reference:
            if "name" in reference or "entity_type" in reference:
                raise ContractError(f"references[{index}] must use either a token or a named selection")
            token = require_text(reference["reference_token"], f"references[{index}].reference_token")
            component_name = require_text(reference.get("component_name"), f"references[{index}].component_name")
            context = _assembly_context(model)
            if reference.get("assembly_context") != context:
                raise ContractError(f"references[{index}] belongs to a different assembly or configuration")
            entity, error = _resolve_token(model, token)
            if entity is None or error != 0:
                raise ContractError(f"references[{index}] could not be resolved in this assembly (status={error})")
            entity = _assembly_interface(entity, "IEntity")
            owner = _optional(entity, "GetComponent")
            if owner is None or _component_name(owner) != component_name:
                raise ContractError(f"references[{index}] does not resolve to component {component_name!r}")
            resolved_entities[index] = entity
            normalized_refs.append({"reference_token": token, "component_name": component_name,
                                    "assembly_context": context, "mark": mark})
        else:
            name = require_text(reference.get("name"), f"references[{index}].name")
            entity_type = require_text(reference.get("entity_type"), f"references[{index}].entity_type").upper()
            normalized_refs.append({"name": name, "entity_type": entity_type, "mark": mark})

    distance = float(distance_mm) / 1000.0
    distance_lower = distance if lower_limit_mm is None else float(lower_limit_mm) / 1000.0
    distance_upper = distance if upper_limit_mm is None else float(upper_limit_mm) / 1000.0
    angle = math.radians(float(angle_deg))
    angle_lower = angle if lower_limit_deg is None else math.radians(float(lower_limit_deg))
    angle_upper = angle if upper_limit_deg is None else math.radians(float(upper_limit_deg))
    if distance_lower > distance_upper:
        raise ContractError("lower_limit_mm must be <= upper_limit_mm")
    if angle_lower > angle_upper:
        raise ContractError("lower_limit_deg must be <= upper_limit_deg")
    arguments = (
        _MATE_TYPES[normalized_type],
        _MATE_ALIGNMENTS[normalized_alignment],
        bool(flip),
        distance,
        distance_upper,
        distance_lower,
        1.0,
        1.0,
        angle,
        angle_upper,
        angle_lower,
        False,
        bool(lock_rotation),
        0,
    )
    model.ClearSelection2(True)
    try:
        for index, reference in enumerate(normalized_refs):
            if index in resolved_entities:
                select_data = _com_value(model.SelectionManager, "CreateSelectData")
                select_data.Mark = reference["mark"]
                selected = bool(_com_value(resolved_entities[index], "Select4", index > 0, select_data))
            else:
                selected = _select_named_mate_reference(model, reference, index > 0)
            if not selected:
                raise RuntimeError(f"Could not select mate reference at index {index}: {reference}")
        mate, error_status = _mate_error_call(assembly, arguments)
    finally:
        model.ClearSelection2(True)
    if mate is None:
        raise RuntimeError(f"SolidWorks failed to create {normalized_type} mate (error={error_status})")
    actual_name = None
    try:
        feature = _com_value(mate, "GetFeature")
        if mate_name:
            setattr(feature, "Name", require_text(mate_name, "mate_name"))
        actual_name = str(getattr(feature, "Name"))
    except Exception:
        actual_name = mate_name
    if rebuild:
        _com_value(model, "EditRebuild3")
    return {
        "ok": True,
        "operation": "add_mate",
        "mate_type": normalized_type,
        "mate_name": actual_name,
        "references": normalized_refs,
        "alignment": normalized_alignment,
        "distance_mm": float(distance_mm),
        "distance_limits_mm": [distance_lower * 1000.0, distance_upper * 1000.0],
        "angle_deg": float(angle_deg),
        "angle_limits_deg": [math.degrees(angle_lower), math.degrees(angle_upper)],
        "lock_rotation": bool(lock_rotation),
        "error_status": error_status,
        "rebuilt": bool(rebuild),
    }


def check_interference(
    model: Any,
    *,
    treat_coincidence_as_interference: bool = False,
    ignore_hidden_bodies: bool = True,
    include_multibody_part_interferences: bool = True,
) -> dict[str, Any]:
    assembly = _require_assembly(model)
    manager = _com_value(assembly, "InterferenceDetectionManager")
    if manager is None:
        raise RuntimeError("SolidWorks returned no InterferenceDetectionManager")

    issues: list[dict[str, Any]] = []
    interferences: list[dict[str, Any]] = []
    reported_count: int | None = None
    stage = "configure"
    try:
        manager.TreatCoincidenceAsInterference = bool(treat_coincidence_as_interference)
        manager.TreatSubAssembliesAsComponents = False
        manager.IncludeMultibodyPartInterferences = bool(include_multibody_part_interferences)
        manager.IgnoreHiddenBodies = bool(ignore_hidden_bodies)
        manager.ShowIgnoredInterferences = False
        manager.UseTransform = False

        stage = "calculate"
        raw = _as_list(_com_value(manager, "GetInterferences"))
        try:
            count = _com_value(manager, "GetInterferenceCount")
            if type(count) is not int or count < 0:
                raise RuntimeError(f"Invalid SolidWorks interference count: {count!r}")
            reported_count = count
            if count != len(raw):
                raise RuntimeError(f"SolidWorks reports {count} interferences and returned {len(raw)} rows")
        except Exception as exc:
            issues.append({"stage": "read_count", "message": str(exc)})

        for index, interference in enumerate(raw, start=1):
            try:
                interference_components = _as_list(_com_value(interference, "Components"))
                components = [_com_value(component, "Name2") for component in interference_components]
                # Interference between bodies in one multibody part can have one component.
                component_count = _com_value(interference, "GetComponentCount")
                if not components or component_count != len(components):
                    raise RuntimeError(f"Incomplete component list: expected {component_count}, read {len(components)}")
                if any(not isinstance(name, str) or not name.strip() for name in components):
                    raise RuntimeError("An interfering component has no readable name")
                volume_mm3 = float(_com_value(interference, "Volume")) * 1_000_000_000.0
                if not math.isfinite(volume_mm3) or volume_mm3 < 0:
                    raise RuntimeError(f"Invalid interference volume in mm³: {volume_mm3!r}")
                interferences.append({"index": index, "components": components, "volume_mm3": volume_mm3})
            except Exception as exc:
                issues.append({"stage": "read_detail", "index": index, "message": str(exc)})
    except Exception as exc:
        issues.append({"stage": stage, "message": str(exc)})
    finally:
        try:
            _com_value(manager, "Done")
        except Exception as exc:
            issues.append({"stage": "cleanup", "message": str(exc)})

    return {
        "ok": not issues,
        "operation": "check_interference",
        "result_status": "incomplete" if issues else "complete",
        "interference_count": None if issues else reported_count,
        "reported_interference_count": reported_count,
        "interferences": interferences,
        "issues": issues,
        "treat_coincidence_as_interference": bool(treat_coincidence_as_interference),
        "ignore_hidden_bodies": bool(ignore_hidden_bodies),
        "include_multibody_part_interferences": bool(include_multibody_part_interferences),
    }
