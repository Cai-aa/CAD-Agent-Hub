from __future__ import annotations

from typing import Any

from .contracts import ContractError, require_positive, require_text


_STUDY_TYPES = {"animation": 1, "basic_motion": 2, "motion_analysis": 4}
_STUDY_TYPE_NAMES = {value: name for name, value in _STUDY_TYPES.items()}


def _com_value(obj: Any, name: str, *args: Any) -> Any:
    member = getattr(obj, name)
    return member(*args) if callable(member) else member


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _manager(model: Any) -> Any:
    extension = getattr(model, "Extension", None)
    if extension is None:
        raise RuntimeError("The active document does not expose ModelDocExtension")
    manager = _com_value(extension, "GetMotionStudyManager")
    if manager is None:
        raise RuntimeError(
            "SolidWorks returned no MotionStudyManager; make MotionManager available and retry"
        )
    return manager


def _study_record(study: Any) -> dict[str, Any]:
    study_type = int(_com_value(study, "StudyType"))
    return {
        "name": str(_com_value(study, "Name")),
        "study_type": _STUDY_TYPE_NAMES.get(study_type, f"unknown_{study_type}"),
        "study_type_code": study_type,
        "duration_seconds": float(_com_value(study, "GetDuration")),
        "active": bool(_com_value(study, "IsActive")),
        "motion_feature_count": int(_com_value(study, "GetMotionFeaturesCount")),
    }


def list_motion_studies(model: Any) -> dict[str, Any]:
    manager = _manager(model)
    names = [str(value) for value in _as_list(_com_value(manager, "GetMotionStudyNames"))]
    studies = []
    for name in names:
        study = _com_value(manager, "GetMotionStudy", name)
        if study is not None:
            studies.append(_study_record(study))
    return {
        "ok": True,
        "operation": "list_motion_studies",
        "study_count": len(studies),
        "studies": studies,
    }


def create_motion_study(
    model: Any,
    study_name: str,
    study_type: str = "animation",
    duration_seconds: float = 5.0,
    *,
    activate: bool = True,
) -> dict[str, Any]:
    name = require_text(study_name, "study_name")
    normalized_type = str(study_type).strip().lower()
    if normalized_type not in _STUDY_TYPES:
        raise ContractError("study_type must be animation, basic_motion, or motion_analysis")
    duration = require_positive(duration_seconds, "duration_seconds")
    manager = _manager(model)
    existing = [str(value) for value in _as_list(_com_value(manager, "GetMotionStudyNames"))]
    if name in existing:
        raise ContractError(f"Motion study already exists: {name}")
    study = _com_value(manager, "CreateMotionStudy")
    if study is None:
        raise RuntimeError("SolidWorks failed to create a motion study")
    setattr(study, "Name", name)
    setattr(study, "StudyType", _STUDY_TYPES[normalized_type])
    if not bool(_com_value(study, "SetDuration", duration)):
        raise RuntimeError(f"SolidWorks could not set motion study duration to {duration:g} seconds")
    if activate and not bool(_com_value(manager, "ActivateMotionStudy", name)):
        # Some bindings report False after a successful activation. Readback is authoritative.
        if not bool(_com_value(study, "IsActive")):
            raise RuntimeError(f"SolidWorks could not activate motion study: {name}")
    return {"ok": True, "operation": "create_motion_study", **_study_record(study)}


def _sw_constant(name: str, fallback: int) -> int:
    try:
        from win32com.client import constants  # type: ignore

        return int(getattr(constants, name))
    except Exception:
        return fallback


def add_distance_motor(
    model: Any,
    study_name: str,
    motor_type: str,
    direction_reference: dict[str, Any],
    displacement: float,
    start_time_seconds: float,
    duration_seconds: float,
    *,
    motor_name: str | None = None,
    reverse_direction: bool = False,
) -> dict[str, Any]:
    name = require_text(study_name, "study_name")
    normalized_type = str(motor_type).strip().lower()
    if normalized_type not in {"linear", "rotary"}:
        raise ContractError("motor_type must be linear or rotary")
    if not isinstance(direction_reference, dict):
        raise ContractError("direction_reference must be an object")
    reference_name = require_text(direction_reference.get("name"), "direction_reference.name")
    entity_type = require_text(
        direction_reference.get("entity_type"), "direction_reference.entity_type"
    ).upper()
    if not isinstance(displacement, (int, float)) or isinstance(displacement, bool):
        raise ContractError("displacement must be a number")
    if not isinstance(start_time_seconds, (int, float)) or isinstance(start_time_seconds, bool) or start_time_seconds < 0:
        raise ContractError("start_time_seconds must be a non-negative number")
    duration = require_positive(duration_seconds, "duration_seconds")

    manager = _manager(model)
    study = _com_value(manager, "GetMotionStudy", name)
    if study is None:
        raise ContractError(f"Motion study does not exist: {name}")
    _com_value(study, "Activate")
    if not bool(_com_value(study, "IsActive")):
        raise RuntimeError(f"Motion study is not active: {name}")
    model.ClearSelection2(True)
    selected = bool(
        _com_value(
            model.Extension,
            "SelectByID2",
            reference_name,
            entity_type,
            0.0,
            0.0,
            0.0,
            False,
            0,
            None,
            0,
        )
    )
    if not selected:
        raise RuntimeError(
            f"Could not select motor direction reference {reference_name!r} as {entity_type}"
        )
    reference = _com_value(model.SelectionManager, "GetSelectedObject6", 1, -1)
    if reference is None:
        raise RuntimeError("SolidWorks selected no object for the motor direction reference")
    feature_id = (
        _sw_constant("swFmAEMLinearMotor", 77)
        if normalized_type == "linear"
        else _sw_constant("swFmAEMRotationalMotor", 78)
    )
    definition = _com_value(study, "CreateDefinition", feature_id)
    if definition is None:
        raise RuntimeError(
            "SolidWorks could not create motor feature data; load the SOLIDWORKS Motion add-in "
            "or use an Animation/Basic Motion capability available in this installation"
        )
    setattr(definition, "DirectionReference", reference)
    setattr(definition, "ReverseDirection", bool(reverse_direction))
    _com_value(
        definition,
        "DistanceMotor",
        float(displacement),
        float(start_time_seconds),
        duration,
    )
    feature = _com_value(study, "CreateFeature", definition)
    model.ClearSelection2(True)
    if feature is None:
        raise RuntimeError("SolidWorks failed to create the distance motor feature")
    if motor_name:
        setattr(feature, "Name", require_text(motor_name, "motor_name"))
    actual_name = str(getattr(feature, "Name", motor_name or "")) or None
    return {
        "ok": True,
        "operation": "add_distance_motor",
        "study_name": name,
        "motor_name": actual_name,
        "motor_type": normalized_type,
        "direction_reference": {"name": reference_name, "entity_type": entity_type},
        "displacement": float(displacement),
        "displacement_unit": "document_length_unit" if normalized_type == "linear" else "deg",
        "start_time_seconds": float(start_time_seconds),
        "duration_seconds": duration,
        "reverse_direction": bool(reverse_direction),
    }
