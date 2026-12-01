"""Read product data from the configured Windchill REST Services endpoint."""

from __future__ import annotations

import os
import re
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote, urljoin, urlsplit

import httpx
from mcp import types

from .catalog import DIRECTORY, STRING, schema


class WindchillError(RuntimeError):
    pass


def _tool(name: str, description: str, properties: dict, required: tuple[str, ...],
          *, writes: bool = False) -> types.Tool:
    return types.Tool(
        name=f"creo_plm_{name}", description=description,
        inputSchema=schema(properties, required),
        annotations=types.ToolAnnotations(readOnlyHint=not writes, openWorldHint=True),
    )


def _bounded_integer(maximum: int, default: int) -> dict:
    return {"type": "integer", "minimum": 1, "maximum": maximum, "default": default}


BOM_OPTIONS = {"depth": _bounded_integer(20, 3), "navigation_criteria_oid": STRING}
OID = {"part_oid": {**STRING, "description": "Windchill WTPart object ID, e.g. OR:wt.part.WTPart:1234."}}
CAD_OID = {"cad_document_oid": {**STRING, "description": "Windchill CAD document object ID."}}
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
    _tool("list_cad_drawings", "List compatible drawings associated with a specific Windchill CAD document.",
          CAD_OID, ("cad_document_oid",)),
    _tool("stage_cad_content", "Download a CAD document's directly available primary Creo file to a new local path.",
          {**CAD_OID, "directory": DIRECTORY}, ("cad_document_oid", "directory"), writes=True),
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


def _cad_path(oid: str) -> str:
    if re.fullmatch(r"(?:OR|VR):wt\.epm\.EPMDocument:[0-9]+", oid) is None:
        raise WindchillError("Use a Windchill CAD document ID such as OR:wt.epm.EPMDocument:1234.")
    return f"CADDocumentMgmt/CADDocuments('{quote(oid, safe=':')}')"


def _filename(value):
    if not isinstance(value, str) or re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,120}\.(prt|asm|drw)", value, re.I) is None:
        raise WindchillError("Windchill did not provide a valid native Creo filename.")
    return value


def cad_drawings(client, oid):
    data = _request(client, "GET", _cad_path(oid), params={
        "$select": "ID,FileName,Version", "$expand": "Drawings($select=ID,Name,FileName,Version)",
    })
    rows = data.get("Drawings")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise WindchillError("Windchill did not return its related drawings list.")
    return {"model": {key: data[key] for key in ("ID", "FileName", "Version") if key in data},
            "drawings": rows, "complete": not bool(data.get("Drawings@odata.nextLink"))}


def _trusted_url(base, url):
    try:
        parsed = urlsplit(url)
        original = urlsplit(str(base))
        return (parsed.scheme == original.scheme == "https" and parsed.hostname == original.hostname
                and (parsed.port or 443) == (original.port or 443)
                and parsed.username is None and parsed.password is None and not parsed.fragment)
    except ValueError:
        return False


def _download(client, url, target):
    limit = 512 * 1024 * 1024
    digest = hashlib.sha256()
    size = 0
    temporary = None
    try:
        for _ in range(6):
            if not _trusted_url(client.base_url, url):
                raise WindchillError("The CAD content URL is outside the configured Windchill origin.")
            with client.stream("GET", url, headers={"Accept": "application/octet-stream"}, follow_redirects=False) as reply:
                if reply.is_redirect and "location" in reply.headers:
                    url = urljoin(url, reply.headers["location"])
                    continue
                reply.raise_for_status()
                content_type = reply.headers.get("content-type", "").lower()
                if any(kind in content_type for kind in ("text/html", "application/json", "text/xml", "application/xml")):
                    raise WindchillError("Windchill returned a login or metadata response instead of CAD content.")
                with NamedTemporaryFile(dir=target.parent, prefix=".creo-cad-", delete=False) as output:
                    temporary = Path(output.name)
                    for chunk in reply.iter_bytes():
                        size += len(chunk)
                        if size > limit:
                            raise WindchillError("Windchill CAD content exceeds the supported download size.")
                        output.write(chunk)
                        digest.update(chunk)
                if not size:
                    raise WindchillError("Windchill returned empty CAD content.")
                os.link(temporary, target)
                return {"path": str(target), "bytes": size, "sha256": digest.hexdigest(), "file_verified": True}
        raise WindchillError("Windchill CAD content returned too many redirects.")
    except (OSError, httpx.HTTPError) as error:
        raise WindchillError(f"Could not stage the specified Windchill CAD content ({type(error).__name__}).") from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def stage_cad_content(client, oid, directory, *, expected_name=None):
    path = _cad_path(oid)
    data = _request(client, "GET", path, params={"$select": "ID,FileName,Version", "$expand": "AllPrimaryContents"})
    filename = _filename(data.get("FileName"))
    if expected_name is not None and filename.casefold() != expected_name.casefold():
        raise WindchillError("The primary file name differs from the selected CAD association.")
    target = directory / filename
    if target.exists():
        raise WindchillError("A file with that CAD filename already exists in the staging directory.")
    items = data.get("AllPrimaryContents")
    if not isinstance(items, list):
        raise WindchillError("This Windchill service did not provide CAD primary content.")
    urls = []
    for item in items:
        if not isinstance(item, dict):
            continue
        offered = item.get("FileName", filename)
        if not isinstance(offered, str) or offered.casefold() != filename.casefold():
            continue
        url = item.get("URL", item.get("DownloadURL"))
        if isinstance(url, dict):
            url = url.get("URL", url.get("Value"))
        if isinstance(url, str):
            urls.append(urljoin(str(client.base_url), url))
    if len(set(urls)) != 1:
        raise WindchillError("No unique downloadable primary file was provided. Retrieve this CAD document and its "
                             "dependencies in a Windchill workspace if direct download is unavailable.")
    return {"cad_document_oid": oid, "filename": filename, "version": data.get("Version"),
            **_download(client, urls[0], target)}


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
        if name == "creo_plm_list_cad_drawings":
            return cad_drawings(client, arguments["cad_document_oid"])
        if name == "creo_plm_stage_cad_content":
            directory = Path(arguments["directory"])
            if not directory.is_absolute() or not directory.is_dir():
                raise WindchillError("Use an existing absolute staging directory.")
            return stage_cad_content(client, arguments["cad_document_oid"], directory.resolve())
        if name == "creo_plm_search_parts":
            query = arguments["query"].replace("'", "''")
            return _request(client, "GET", "ProdMgmt/Parts", params={
                "$filter": f"contains(Number,'{query}') or contains(Name,'{query}')",
                "$select": "ID,Number,Name,Version,State", "$orderby": "Number,ID",
                "$top": arguments.get("limit", 20), "$skip": arguments.get("offset", 0),
            })
        path = _part_path(arguments["part_oid"])
        if name == "creo_plm_get_bom":
            return _bom(client, path, arguments)
        if name == "creo_plm_get_documents":
            return _request(client, "GET", path, params={
                "$select": "ID,Number,Name",
                "$expand": "DescribedBy,References,PartDocAssociations($expand=RelatedCADDoc)",
            })
        return _request(client, "GET", path)
