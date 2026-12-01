"""Windchill workspace selection and audit through the current Creo session."""

from .catalog import BOOLEAN, STRING, binding
from .creoson import CreosonError
from .operations import exact_name
from .workflow import array, field, match_name, read_after_write, require_match, run_batch, unique_names


def _active(client):
    value = client.call("windchill", "get_workspace").get("workspace")
    if value is not None and not isinstance(value, str):
        raise CreosonError("Creo did not return a usable active workspace name.")
    return value or None


def _exists(client, name):
    return field(client.call("windchill", "workspace_exists", {"workspace": name}), "exists", (bool,))


def inspect_workspaces(client, args):
    with client.transaction:
        active = _active(client)
        inventory = client.call("windchill", "list_workspaces").get("workspaces", [])
        if not isinstance(inventory, list):
            raise CreosonError("Creo did not return a usable workspace list.")
    return {"active": active, "workspaces": inventory}


def select_workspace(client, args):
    name = exact_name(args["name"])
    with client.transaction:
        before = _active(client)
        if "expected_active" in args and not match_name(before, args["expected_active"]):
            raise CreosonError("The active workspace changed since review.", observed=before)
        if match_name(before, name):
            return {"active": before, "changed": False, "verified": True}
        if not _exists(client, name):
            raise CreosonError("The named workspace is unavailable on the current Windchill server.")
        client.call("windchill", "set_workspace", {"workspace": name}, write=True)
        active = read_after_write(lambda: _active(client))
        require_match(match_name(active, name), "Creo did not activate the requested workspace.", observed=active)
    return {"active": active, "previous": before, "changed": True, "verified": True}


def create_workspace(client, args):
    name = exact_name(args["name"])
    context = exact_name(args["context"])
    with client.transaction:
        if _exists(client, name):
            raise CreosonError("A workspace with that name already exists on the current server.")
        client.call("windchill", "create_workspace", {"workspace": name, "context": context}, write=True)
        require_match(read_after_write(lambda: _exists(client, name)), "The created workspace was not found.")
        if args.get("activate"):
            read_after_write(lambda: select_workspace(client, {"name": name}))
    return {"created": name, "context": context, "activated": args.get("activate", False), "verified": True}


def workspace_contents(client, args):
    with client.transaction:
        active = _active(client)
        if active is None:
            raise CreosonError("Select a Windchill workspace in Creo first.")
        if "expected_active" in args and not match_name(active, args["expected_active"]):
            raise CreosonError("The active workspace changed since review.", observed=active)
        data = {"filename": args["pattern"]} if "pattern" in args else None
        reply = client.call("windchill", "list_workspace_files", data)
        listing = reply.get("filelist", [])
        if not isinstance(listing, list):
            raise CreosonError("Creo did not return a usable workspace file list.")
        observed = reply.get("workspace") or _active(client)
        if not match_name(active, observed):
            raise CreosonError("The workspace changed during the read.", observed=observed)
    return {"workspace": active, "files": listing}


def checkout_audit(client, args):
    names = unique_names(args["files"])
    with client.transaction:
        name = exact_name(args["workspace"]) if "workspace" in args else _active(client)
        if name is None or not _exists(client, name):
            raise CreosonError("Select an existing workspace on the current Windchill server.")
        def inspect(file):
            reply = client.call("windchill", "file_checked_out", {"workspace": name, "filename": file})
            return {"file": file, "checked_out": field(reply, "checked_out", (bool,))}
        return {"workspace": name, "files": run_batch(names, inspect)}


TOOLS = {entry.tool.name: entry for entry in (
    binding("workspace_review", "Show the active Windchill workspace and available workspace names.", inspect_workspaces),
    binding("workspace_activate", "Switch to an existing Windchill workspace and verify the session selection.",
            select_workspace, {"name": STRING, "expected_active": STRING}, required=("name",), writes=True),
    binding("workspace_prepare", "Create and verify a workspace in a named Windchill context.",
            create_workspace, {"name": STRING, "context": STRING, "activate": BOOLEAN},
            required=("name", "context"), writes=True),
    binding("workspace_review_files", "Inventory the active workspace with an optional filename pattern.",
            workspace_contents, {"pattern": STRING, "expected_active": STRING}, required=()),
    binding("workspace_checkout_audit", "Read checkout status for a set of exact files in one workspace.",
            checkout_audit, {"workspace": STRING, "files": array(STRING, maximum=50, unique=True)}, required=("files",)),
)}
