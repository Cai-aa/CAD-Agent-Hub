from __future__ import annotations

from typing import Any

from .contracts import ContractError, require_text


def _com_value(obj: Any, name: str, *args: Any) -> Any:
    member = getattr(obj, name)
    return member(*args) if callable(member) else member


def _components(model: Any) -> list[Any]:
    value = _com_value(model, "GetComponents", False) or []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _component(model: Any, name: str) -> Any:
    exact = require_text(name, "component_name")
    matches = [item for item in _components(model) if str(_com_value(item, "Name2")) == exact]
    if len(matches) != 1:
        available = [str(_com_value(item, "Name2")) for item in _components(model)]
        raise ContractError(
            f"Expected one exact component named '{exact}', found {len(matches)}. "
            f"Available: {available}"
        )
    return matches[0]


def _rgb(value: Any) -> list[int]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ContractError("rgb must contain exactly three integer values")
    result = []
    for channel in value:
        if not isinstance(channel, int) or isinstance(channel, bool) or not 0 <= channel <= 255:
            raise ContractError("rgb channels must be integers from 0 to 255")
        result.append(channel)
    return result


def set_visual_properties(
    model: Any,
    rgb: list[int],
    component_name: str | None = None,
    *,
    transparency: float = 0.0,
    shininess: float = 0.35,
    rebuild: bool = True,
) -> dict[str, Any]:
    color = _rgb(rgb)
    for value, name in ((transparency, "transparency"), (shininess, "shininess")):
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0.0 <= float(value) <= 1.0:
            raise ContractError(f"{name} must be a number from 0 to 1")
    target = model if component_name is None else _component(model, component_name)
    values = [
        *(channel / 255.0 for channel in color),
        0.30,
        0.70,
        0.30,
        float(shininess),
        float(transparency),
        0.0,
    ]
    setattr(target, "MaterialPropertyValues", values)
    readback = list(getattr(target, "MaterialPropertyValues"))
    if len(readback) < 3:
        raise RuntimeError("SolidWorks did not return visual-property readback")
    actual_rgb = [int(round(float(readback[index]) * 255.0)) for index in range(3)]
    if rebuild:
        _com_value(model, "EditRebuild3")
    return {
        "ok": True,
        "operation": "set_visual_properties",
        "scope": "document" if component_name is None else "component",
        "component_name": component_name,
        "rgb": color,
        "readback_rgb": actual_rgb,
        "transparency": float(readback[7]) if len(readback) > 7 else float(transparency),
        "shininess": float(readback[6]) if len(readback) > 6 else float(shininess),
        "rebuilt": bool(rebuild),
        "boundary": "visual color only; this does not create a PhotoView appearance or decal",
    }
