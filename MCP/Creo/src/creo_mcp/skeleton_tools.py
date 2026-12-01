"""Access Creo's standard assembly skeleton through the local Toolkit helper."""

import json
import os
import subprocess
from functools import partial
from pathlib import Path

from .catalog import binding
from .creoson import CreosonError

ASSEMBLY = {"type": "string", "pattern": r"^[A-Za-z0-9_-]{1,179}\.[aA][sS][mM]$"}
TEMPLATE = {"type": "string", "pattern": r"^[A-Za-z0-9_-]{1,179}\.[pP][rR][tT]$"}
NAME = {"type": "string", "pattern": r"^[A-Za-z0-9_-]{1,31}$"}
ERRORS = {
    "connect": "Creo Toolkit could not attach to one existing session.",
    "assembly": "The named assembly is not available in the attached session.",
    "template": "The named template part is not available in the attached session.",
    "existing_skeleton": "The assembly already contains a different standard skeleton.",
    "preflight": "Creo Toolkit could not determine the assembly skeleton before creating it.",
    "create": "Creo Toolkit did not create the skeleton. Check the assembly state and Toolkit license.",
    "readback": "Creo Toolkit could not verify the native skeleton in the assembly.",
    "input": "The Toolkit helper rejected the requested model names.",
    "model": "The named model is not available in the attached session.",
    "create_body": "Creo Toolkit could not create the solid body.",
    "partition_body": "Creo could not split or trim the body with the supplied reference.",
    "shrinkwrap": "Creo could not create and verify a shrinkwrap part.",
    "shrinkwrap_readback": "Creo did not return any qualifying shrinkwrap geometry.",
}


def default_runner() -> Path | None:
    path = Path(__file__).resolve().parents[2] / "build" / "native" / "creo_skeleton.exe"
    if os.name == "nt" and path.is_file() and path.with_suffix(".json").is_file():
        return path
    return None


def _environment(runner: Path) -> dict:
    env = os.environ.copy()
    profile = runner.with_suffix(".json")
    if profile.is_file():
        try:
            message_exe = Path(json.loads(profile.read_text(encoding="utf-8-sig"))["pro_comm_msg_exe"])
            if not message_exe.is_absolute() or not message_exe.is_file():
                raise ValueError("Invalid Creo communication executable.")
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise CreosonError("The local Toolkit helper profile has an invalid Creo runtime path.") from error
        env["PRO_COMM_MSG_EXE"] = str(message_exe)
        env["PATH"] = os.pathsep.join((str(message_exe.parent), env.get("PATH", "")))
    return env


def helper_protocol(runner: Path | None) -> int:
    if runner is None:
        return 0
    try:
        profile = json.loads(runner.with_suffix(".json").read_text(encoding="utf-8-sig"))
        protocol = profile.get("protocol", 1)
        return protocol if type(protocol) is int else 0
    except (OSError, ValueError, AttributeError):
        return 0


def request(client, runner, arguments, *, writes):
    unknown = {"write_outcome": "unknown"} if writes else {}
    env = _environment(runner)
    try:
        with client.transaction:
            completed = subprocess.run([str(runner), *arguments], env=env, check=True, capture_output=True, timeout=25,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        reply = next(json.loads(line) for line in reversed(completed.stdout.splitlines()) if line.startswith(b'{'))
    except (OSError, subprocess.SubprocessError, ValueError, StopIteration) as error:
        raise CreosonError("The local Creo Toolkit helper did not return a usable result.", **unknown) from error
    if not isinstance(reply, dict) or type(reply.get("ok")) is not bool:
        raise CreosonError("The local Creo Toolkit helper returned an invalid result.", **unknown)
    if not reply["ok"]:
        stage = reply.get("stage")
        stage = stage if isinstance(stage, str) else None
        details = {"stage": stage, "toolkit_code": reply.get("toolkit_code")}
        if reply.get("created") is True:
            details["write_accepted"] = True
        elif writes and stage == "partition_body":
            details["write_outcome"] = "unknown"
        raise CreosonError(ERRORS.get(stage, "Creo Toolkit could not complete the operation."), **details)
    return reply


def _invoke(client, args, *, runner: Path, create: bool) -> dict:
    assembly = args["assembly"]
    arguments = ["create" if create else "inspect", Path(assembly).stem]
    if create:
        arguments.append(args["name"])
        if "template" in args:
            arguments.append(Path(args["template"]).stem)
    reply = request(client, runner, arguments, writes=create)
    unknown = {"write_outcome": "unknown"} if create else {}
    present, created = reply.get("present"), reply.get("created")
    if type(present) is not bool or type(created) is not bool or (create and not present):
        raise CreosonError("The Toolkit helper did not confirm the skeleton state.", **unknown)
    result = {"assembly": assembly, "present": present, "created": created, "verified": True}
    if present:
        name = reply.get("skeleton")
        if not isinstance(name, str) or not name or (create and name.casefold() != args["name"].casefold()):
            raise CreosonError("The Toolkit readback did not identify the requested skeleton.", **unknown)
        result["skeleton"] = f"{name}.prt"
    return result


def tools(runner: Path | None) -> dict:
    if runner is None:
        return {}
    return {entry.tool.name: entry for entry in (
        binding("assembly_inspect_skeleton", "Read the named assembly's standard Creo skeleton from the live session.",
                partial(_invoke, runner=runner, create=False), {"assembly": ASSEMBLY}),
        binding("assembly_create_skeleton", "Create a standard skeleton in a loaded assembly and verify its Creo subtype. "
                "Optionally use a loaded part as its template.",
                partial(_invoke, runner=runner, create=True), {"assembly": ASSEMBLY, "name": NAME, "template": TEMPLATE},
                required=("assembly", "name"), writes=True),
    )}
