from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .contracts import ContractError, require_text
from .native_features import _com_value


_LIBRARIES = {
    "sldworks.tlb": ("sldworksapi", "sldworks"),
    "swconst.tlb": ("swconst", "swconst"),
    "swmotionstudy.tlb": ("swmotionstudyapi", "swmotionstudy"),
}
_VARTYPES = {
    0: "VT_EMPTY", 2: "VT_I2", 3: "VT_I4", 4: "VT_R4", 5: "VT_R8",
    6: "VT_CY", 7: "VT_DATE", 8: "VT_BSTR", 9: "VT_DISPATCH", 10: "VT_ERROR",
    11: "VT_BOOL", 12: "VT_VARIANT", 13: "VT_UNKNOWN", 14: "VT_DECIMAL",
    16: "VT_I1", 17: "VT_UI1", 18: "VT_UI2", 19: "VT_UI4", 20: "VT_I8",
    21: "VT_UI8", 22: "VT_INT", 23: "VT_UINT", 24: "VT_VOID", 25: "VT_HRESULT",
    30: "VT_LPSTR", 31: "VT_LPWSTR",
}
_INVOKE_KINDS = {1: "method", 2: "property_get", 4: "property_put", 8: "property_putref"}
_PARAMETER_FLAGS = {1: "in", 2: "out", 4: "lcid", 8: "retval", 16: "optional", 32: "has_default"}


def _identifier(value: str, name: str) -> str:
    value = require_text(value, name)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", value):
        raise ContractError(f"{name} must be a single COM identifier")
    return value


def _type_name(info: Any, description: Any) -> str:
    if isinstance(description, int):
        return _VARTYPES.get(description, f"VT_{description}")
    tag, payload = description
    if tag == 26:  # VT_PTR
        return f"{_type_name(info, payload)}*"
    if tag == 27:  # VT_SAFEARRAY
        return f"SAFEARRAY({_type_name(info, payload)})"
    if tag == 29:  # VT_USERDEFINED
        try:
            referenced_type = info.GetRefTypeInfo(payload)
            return str(referenced_type.GetDocumentation(-1)[0])
        except Exception:
            return "VT_USERDEFINED"
    return f"VT_{tag}"


def _declarations(info: Any, member: str) -> list[dict[str, Any]]:
    attributes = info.GetTypeAttr()
    declarations = []
    for index in range(attributes.cFuncs):
        function = info.GetFuncDesc(index)
        names = info.GetNames(function.memid)
        if not names or names[0].casefold() != member.casefold():
            continue
        parameters = []
        for position, (parameter_type, flags, _) in enumerate(function.args, start=1):
            parameters.append({
                "name": names[position] if position < len(names) and names[position] else f"arg{position}",
                "type": _type_name(info, parameter_type),
                "flags": [label for mask, label in _PARAMETER_FLAGS.items() if flags & mask],
            })
        declarations.append({
            "name": names[0],
            "kind": _INVOKE_KINDS.get(function.invkind, "unknown"),
            "return_type": _type_name(info, function.rettype[0]),
            "parameters": parameters,
        })
    for index in range(attributes.cVars):
        variable = info.GetVarDesc(index)
        names = info.GetNames(variable.memid)
        if names and names[0].casefold() == member.casefold() and variable.varkind == 2:  # VAR_CONST
            declarations.append({
                "name": names[0], "kind": "constant", "type": _type_name(info, variable.elemdescVar[0]),
                "value": variable.value,
            })
    return declarations


def _help_url(year: int, library: str, interface: str, member: str) -> str:
    area, namespace = _LIBRARIES[library]
    prefix = f"https://help.solidworks.com/{year}/English/api/{area}/SolidWorks.Interop.{namespace}~"
    if library == "swconst.tlb":
        return f"{prefix}SolidWorks.Interop.{namespace}.{interface}.html"
    return f"{prefix}SolidWorks.Interop.{namespace}.{interface}~{member}.html"


def lookup_api(app: Any, interface: str, member: str) -> dict[str, Any]:
    """Read an exact declaration from type libraries beside the running SolidWorks executable."""
    interface = _identifier(interface, "interface")
    member = _identifier(member, "member")
    import pythoncom  # type: ignore

    revision = str(_com_value(app, "RevisionNumber"))
    major = int(revision.split(".", 1)[0])
    year = 1992 + major
    installation = Path(str(_com_value(app, "GetExecutablePath")))
    if not installation.is_absolute() or not installation.is_dir():
        raise RuntimeError("The running SolidWorks instance did not report a readable installation directory")

    matches = []
    searched = []
    issues = []
    for filename in _LIBRARIES:
        path = installation / filename
        try:
            if not path.is_file():
                raise FileNotFoundError(f"{filename} does not exist in the SolidWorks installation")
            library = pythoncom.LoadTypeLib(str(path))
            _, _, _, library_major, library_minor, _ = library.GetLibAttr()
            if library_major != major:
                raise RuntimeError(f"Type library major version {library_major} differs from SolidWorks {revision}")
            for index in range(library.GetTypeInfoCount()):
                actual_interface = library.GetDocumentation(index)[0]
                if actual_interface.casefold() != interface.casefold():
                    continue
                info = library.GetTypeInfo(index)
                declarations = _declarations(info, member)
                actual_member = declarations[0]["name"] if declarations else member
                matches.append({
                    "interface": actual_interface,
                    "type_library": filename,
                    "type_library_version": f"{library_major}.{library_minor}",
                    "declarations": declarations,
                    "official_help_url": _help_url(year, filename, actual_interface, actual_member) if declarations else None,
                })
            searched.append(filename)
        except (OSError, RuntimeError, pythoncom.com_error) as exc:
            issues.append({"type_library": filename, "message": str(exc)})

    declarations_found = sum(bool(match["declarations"]) for match in matches)
    if declarations_found > 1:
        status = "ambiguous"
    elif declarations_found == 1:
        status = "found"
    else:
        status = "incomplete" if issues else "not_found"
    return {
        "ok": status == "found",
        "status": status,
        "source": "installed_type_library",
        "runtime_verified": False,
        "solidworks_revision": revision,
        "solidworks_year": year,
        "interface": interface,
        "member": member,
        "matches": matches,
        "searched_type_libraries": searched,
        "issues": issues,
    }
