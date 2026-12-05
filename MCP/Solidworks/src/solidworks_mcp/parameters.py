from __future__ import annotations

import re
from typing import Any

from .contracts import ContractError, require_text


_CONFIGURATION_OPTIONS = {"this": 1, "all": 2, "specific": 3}
_UNITS = {"none": "", "mm": "mm", "cm": "cm", "m": "m", "in": "in", "deg": "deg", "rad": "rad"}
_VARIABLE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_GLOBAL_VARIABLE = re.compile(r'^\s*"([^"]+)"\s*=')
_SOLIDWORKS_TYPELIB = ("{83A33D31-27C5-11CE-BFD4-00400513BB57}", 0, 33, 0)


def _com_value(obj: Any, name: str, *args: Any) -> Any:
    member = getattr(obj, name)
    return member(*args) if callable(member) else member


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def set_document_units(model: Any, unit_system: str = "MMGS", decimal_places: int = 3) -> dict[str, Any]:
    normalized = str(unit_system).strip().upper()
    if normalized != "MMGS":
        raise ContractError("unit_system currently supports MMGS only")
    if not isinstance(decimal_places, int) or isinstance(decimal_places, bool) or not 0 <= decimal_places <= 8:
        raise ContractError("decimal_places must be an integer from 0 to 8")

    # IModelDoc2.SetUnits uses swLengthUnit_e; 0 is millimetres. For the
    # supported MMGS preset the mass/time display follows the document preset.
    _com_value(model, "SetUnits", 0, 0, 0, decimal_places, False)
    return {
        "ok": True,
        "operation": "set_document_units",
        "unit_system": "MMGS",
        "length_unit": "mm",
        "decimal_places": decimal_places,
    }


def _equation_manager(model: Any) -> Any:
    candidates = [model]
    try:
        from win32com.client import CastTo, gencache  # type: ignore

        gencache.EnsureModule(*_SOLIDWORKS_TYPELIB)
        candidates.insert(0, CastTo(model, "IModelDoc2"))
    except Exception:
        pass
    manager = None
    errors = []
    for candidate in candidates:
        try:
            manager = _com_value(candidate, "GetEquationMgr")
            if manager is not None:
                break
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
    if manager is None:
        raise RuntimeError(
            "The active document does not expose EquationMgr; " + "; ".join(errors)
        )
    try:
        from win32com.client import CastTo  # type: ignore

        manager = CastTo(manager, "IEquationMgr")
    except Exception:
        pass
    return manager


def _equation_count(manager: Any) -> int:
    return int(_com_value(manager, "GetCount"))


def _equation_at(manager: Any, index: int) -> str:
    return str(_com_value(manager, "Equation", index))


def list_equations(model: Any) -> dict[str, Any]:
    manager = _equation_manager(model)
    equations = []
    for index in range(_equation_count(manager)):
        equation = _equation_at(manager, index)
        match = _GLOBAL_VARIABLE.match(equation)
        equations.append(
            {
                "index": index,
                "equation": equation,
                "global_variable": match.group(1) if match else None,
            }
        )
    return {
        "ok": True,
        "operation": "list_equations",
        "equation_count": len(equations),
        "equations": equations,
    }


def _normalize_variables(variables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(variables, list) or not variables:
        raise ContractError("variables must be a non-empty array")
    if len(variables) > 200:
        raise ContractError("variables must contain at most 200 entries")
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(variables):
        if not isinstance(item, dict):
            raise ContractError(f"variables[{index}] must be an object")
        name = require_text(item.get("name"), f"variables[{index}].name")
        if not _VARIABLE_NAME.fullmatch(name):
            raise ContractError(
                f"variables[{index}].name must use ASCII letters, digits, and underscores"
            )
        if name in seen:
            raise ContractError(f"Duplicate global variable: {name}")
        seen.add(name)
        value = item.get("value")
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ContractError(f"variables[{index}].value must be a number")
        unit = str(item.get("unit", "none")).strip().lower()
        if unit not in _UNITS:
            raise ContractError(f"variables[{index}].unit must be one of: {', '.join(_UNITS)}")
        normalized.append({"name": name, "value": float(value), "unit": unit})
    return normalized


def set_global_variables(
    model: Any,
    variables: list[dict[str, Any]],
    configuration: str = "all",
    configuration_names: list[str] | None = None,
    *,
    rebuild: bool = True,
) -> dict[str, Any]:
    normalized = _normalize_variables(variables)
    scope = str(configuration).strip().lower()
    if scope not in _CONFIGURATION_OPTIONS:
        raise ContractError("configuration must be this, all, or specific")
    if scope == "specific" and not configuration_names:
        raise ContractError("configuration_names is required when configuration=specific")
    names_argument: Any = configuration_names if scope == "specific" else None

    manager = _equation_manager(model)
    existing: dict[str, int] = {}
    for index in range(_equation_count(manager)):
        match = _GLOBAL_VARIABLE.match(_equation_at(manager, index))
        if match:
            existing[match.group(1)] = index

    writes = []
    for item in normalized:
        number = format(item["value"], ".15g")
        expression = f'"{item["name"]}" = {number}{_UNITS[item["unit"]]}'
        if item["name"] in existing:
            index = existing[item["name"]]
            result_index = int(
                _com_value(
                    manager,
                    "SetEquationAndConfigurationOption",
                    index,
                    expression,
                    _CONFIGURATION_OPTIONS[scope],
                    names_argument,
                )
            )
            action = "updated"
        else:
            index = _equation_count(manager)
            try:
                result_index = int(
                    _com_value(
                        manager,
                        "Add3",
                        index,
                        expression,
                        True,
                        _CONFIGURATION_OPTIONS[scope],
                        names_argument,
                    )
                )
            except Exception:
                if scope != "all":
                    raise RuntimeError(
                        "This SolidWorks binding lacks EquationMgr.Add3; "
                        "only configuration=all can fall back to Add2"
                    )
                result_index = int(_com_value(manager, "Add2", index, expression, True))
            action = "created"
        if result_index < 0:
            raise RuntimeError(f"SolidWorks rejected global variable '{item['name']}'")
        readback = _equation_at(manager, result_index)
        writes.append({**item, "index": result_index, "action": action, "equation": readback})

    if rebuild:
        _com_value(model, "EditRebuild3")
    return {
        "ok": True,
        "operation": "set_global_variables",
        "configuration": scope,
        "configuration_names": _as_list(configuration_names) if scope == "specific" else [],
        "write_count": len(writes),
        "writes": writes,
        "rebuilt": bool(rebuild),
    }
