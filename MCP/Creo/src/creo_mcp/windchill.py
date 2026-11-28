"""Read product data from the configured Windchill REST Services endpoint."""

from __future__ import annotations

import os
import re
from urllib.parse import quote, urlsplit

import httpx
from mcp import types

from .catalog import STRING, schema


class WindchillError(RuntimeError):
    pass


def _tool(name: str, description: str, properties: dict, required: tuple[str, ...],
          *, writes: bool = False) -> types.Tool:
    return types.Tool(
        name=f"creo_windchill_{name}", description=description,
        inputSchema=schema(properties, required),
        annotations=types.ToolAnnotations(readOnlyHint=not writes, openWorldHint=True),
    )


def _bounded_integer(maximum: int, default: int) -> dict:
    return {"type": "integer", "minimum": 1, "maximum": maximum, "default": default}


BOM_OPTIONS = {"depth": _bounded_integer(20, 3), "navigation_criteria_oid": STRING}
OID = {"part_oid": {**STRING, "description": "Windchill WTPart object ID, e.g. OR:wt.part.WTPart:1234."}}
TOOLS = {tool.name: tool for tool in (
    _tool("search_parts", "Search Windchill parts by number or name.", {
        "query": {**STRING, "maxLength": 200}, "limit": _bounded_integer(100, 20),
        "offset": {"type": "integer", "minimum": 0},
    }, ("query",)),
    _tool("get_part", "Get Windchill part details by object ID.", OID, ("part_oid",)),
    _tool("get_bom", "Read a Windchill part structure with a maximum expansion depth.",
          {**OID, **BOM_OPTIONS}, ("part_oid",)),
    _tool("get_documents", "Read CAD, describing, and reference document associations for a Windchill part.",
          OID, ("part_oid",)),
)}


def configured() -> bool:
    return bool(os.environ.get("CREO_WINDCHILL_ODATA_URL"))


def _client() -> httpx.Client:
    base = os.environ.get("CREO_WINDCHILL_ODATA_URL", "").rstrip("/")
    endpoint = urlsplit(base)
    if (
        endpoint.scheme != "https" or not endpoint.hostname or not endpoint.path
        or endpoint.username is not None or endpoint.query or endpoint.fragment
    ):
        raise WindchillError("Set CREO_WINDCHILL_ODATA_URL to the HTTPS Windchill OData root URL.")
    token = os.environ.get("CREO_WINDCHILL_TOKEN")
    user = os.environ.get("CREO_WINDCHILL_USER")
    password = os.environ.get("CREO_WINDCHILL_PASSWORD")
    if (user is None) != (password is None) or (token is not None and user is not None):
        raise WindchillError("Configure either a Windchill bearer token or both Basic credentials.")
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(base_url=f"{base}/", headers=headers,
                        auth=(user, password) if user is not None else None, timeout=30)


def _request(client: httpx.Client, method: str, path: str, **kwargs) -> dict:
    try:
        response = client.request(method, path, **kwargs)
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPStatusError as error:
        raise WindchillError(f"Windchill returned HTTP {error.response.status_code}.") from error
    except (httpx.HTTPError, ValueError) as error:
        raise WindchillError(f"Windchill request failed ({type(error).__name__}).") from error
    if not isinstance(payload, dict) or "error" in payload:
        raise WindchillError("Windchill did not return a valid OData result.")
    return payload


def _part_path(part_oid: str) -> str:
    if re.fullmatch(r"(?:OR|VR):wt\.part\.WTPart:[0-9]+", part_oid) is None:
        raise WindchillError("Use a Windchill WTPart object ID such as OR:wt.part.WTPart:1234.")
    return f"ProdMgmt/Parts('{quote(part_oid, safe=':')}')"


def _bom(client: httpx.Client, path: str, arguments: dict) -> dict:
    nonce = _request(client, "GET", "PTC/GetCSRFToken()")
    if nonce.get("NonceKey") != "CSRF_NONCE" or not isinstance(nonce.get("NonceValue"), str):
        raise WindchillError("Windchill did not return a CSRF_NONCE token.")
    body = {}
    if criteria := arguments.get("navigation_criteria_oid"):
        body["NavigationCriteria"] = {"ID": criteria}
    depth = arguments.get("depth", 3)
    return _request(client, "POST", f"{path}/PTC.ProdMgmt.GetPartStructure",
                    params={"$expand": f"Components($levels={depth})"}, json=body,
                    headers={"CSRF_NONCE": nonce["NonceValue"]})


def cad_associations(part_oid: str) -> dict:
    with _client() as client:
        return _request(client, "GET", _part_path(part_oid), params={
            "$select": "ID,Number,Name", "$expand": "PartDocAssociations($expand=RelatedCADDoc)",
        })


def execute(name: str, arguments: dict) -> dict:
    with _client() as client:
        if name == "creo_windchill_search_parts":
            query = arguments["query"].replace("'", "''")
            return _request(client, "GET", "ProdMgmt/Parts", params={
                "$filter": f"contains(Number,'{query}') or contains(Name,'{query}')",
                "$select": "ID,Number,Name,Version,State", "$orderby": "Number,ID",
                "$top": arguments.get("limit", 20), "$skip": arguments.get("offset", 0),
            })
        path = _part_path(arguments["part_oid"])
        if name == "creo_windchill_get_bom":
            return _bom(client, path, arguments)
        if name == "creo_windchill_get_documents":
            return _request(client, "GET", path, params={
                "$select": "ID,Number,Name",
                "$expand": "DescribedBy,References,PartDocAssociations($expand=RelatedCADDoc)",
            })
        return _request(client, "GET", path)
