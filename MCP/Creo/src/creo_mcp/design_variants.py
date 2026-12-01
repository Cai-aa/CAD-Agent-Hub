"""Guarded multi-model redesign using explicit dimensions, parameters and occurrences."""

from __future__ import annotations

from . import operations
from .catalog import BOOLEAN, INDEX, NUMBER, STRING, VALUE, binding, choices
from .creoson import CreosonError
from .native_schema import variant
from .workflow import array


CHANGES = array({"oneOf": [
    variant("dimension", {"model": STRING, "name": STRING, "expected": NUMBER, "value": NUMBER}),
    variant("parameter", {"model": STRING, "name": STRING, "expected": VALUE, "value": VALUE}),
    variant("occurrence_state", {"model": STRING, "feature_id": INDEX,
                                 "expected": choices("ACTIVE", "SUPPRESSED"),
                                 "value": choices("ACTIVE", "SUPPRESSED")}),
]}, maximum=100)


def _target(step):
    item = step["feature_id"] if step["kind"] == "occurrence_state" else operations.exact_name(step["name"]).casefold()
    return (operations.exact_name(step["model"]).casefold(), step["kind"], item)


def _observe(client, step):
    model = step["model"]
    kind = step["kind"]
    if kind == "occurrence_state":
        result = operations._feature_status(client, model, step["feature_id"])
        if result not in {"ACTIVE", "SUPPRESSED"}:
            raise CreosonError("The feature did not report an active or suppressed state.", step=step, observed=result)
        return result
    value = operations._read_named(client, kind, {"dimension": "dimlist", "parameter": "paramlist"}[kind],
                                   model, step["name"])
    if value is None or "value" not in value:
        raise CreosonError("The design target was not found.", step=step)
    if kind == "parameter":
        operations.parameter_type(value, {"value": step["value"]})
    return value["value"]


def _write(client, step, expected, value):
    model = step["model"]
    if step["kind"] == "occurrence_state":
        result = _observe(client, step)
        if result != expected:
            raise CreosonError("The occurrence changed since inspection.", observed=result)
        return operations.set_feature_state(client, {
            "model": model, "feature_id": step["feature_id"], "suppressed": value == "SUPPRESSED",
        })
    write = {"dimension": operations.set_dimension, "parameter": operations.set_parameter}[step["kind"]]
    return write(client, {"model": model, "name": step["name"], "expected_value": expected, "value": value})


def _prepare(client, args):
    steps = args["changes"]
    keys = [_target(step) for step in steps]
    if len(set(keys)) != len(keys):
        raise CreosonError("Specify a design target at most once per plan.")
    return [{**step, "observed": actual, "matches": operations._same_value(actual, step["expected"])}
            for step in steps for actual in [_observe(client, step)]]


def _regenerate(client, models):
    for model in models:
        client.call("file", "regenerate", {"file": model}, write=True, version_sensitive=True)


def _rollback(client, steps):
    restored, pending = [], []
    for step in reversed(steps):
        try:
            current = _observe(client, step)
            if operations._same_value(current, step["value"]):
                _write(client, step, current, step["expected"])
            elif not operations._same_value(current, step["expected"]):
                raise CreosonError("The target changed outside the requested edit.", observed=current)
            restored.append(step)
        except CreosonError as error:
            pending.append({"step": step, "error": str(error), **error.details})
    return {"restored": restored, "remaining": pending}


def review_plan(client, args):
    with client.transaction:
        checked = _prepare(client, args)
    return {"ready": all(step["matches"] for step in checked), "changes": checked}


def apply_plan(client, args):
    with client.transaction:
        checked = _prepare(client, args)
        if not all(step["matches"] for step in checked):
            raise CreosonError("A design value changed since inspection. No changes were made.", observed=checked)
        if client.creo_version is None:
            raise CreosonError("Configure the Creo major version to use a regenerating redesign plan.")
        changes = [step for step in checked if not operations._same_value(step["expected"], step["value"])]
        model_names = {step["model"].casefold(): step["model"] for step in changes}
        models = list(model_names.values())
        attempted, written = [], []
        try:
            for step in changes:
                attempted.append(step)
                _write(client, step, step["expected"], step["value"])
                written.append(step)
            _regenerate(client, models)
            for step in checked:
                value = _observe(client, step)
                if not operations._same_value(value, step["value"]):
                    raise CreosonError("A design value changed during regeneration.", step=step, observed=value)
        except CreosonError as error:
            if error.details.get("write_outcome") == "unknown":
                raise CreosonError(str(error), **{**error.details, "written": written,
                                                   "rollback": "deferred_after_unknown_outcome"}) from error
            rollback = _rollback(client, attempted)
            try:
                _regenerate(client, models if attempted else [])
            except CreosonError as regeneration:
                rollback["regeneration_error"] = str(regeneration)
            raise CreosonError(str(error), **{**error.details, "written": written, "rollback": rollback}) from error

        saved = []
        if args.get("save", False):
            for model in models:
                try:
                    client.call("file", "save", {"file": model}, write=True)
                except CreosonError as error:
                    raise CreosonError(str(error), **{**error.details, "verified": True, "saved": saved,
                                                       "failed_model": model, "pending": models[len(saved):]}) from error
                saved.append(model)
    return {"verified": True, "changes": checked, "regenerated": models, "saved": saved}


TOOLS = {entry.tool.name: entry for entry in (
    binding("variant_review_plan", "Check exact expected values for a multi-model redesign before making any changes.",
            review_plan, {"changes": CHANGES}),
    binding("variant_apply_plan", "Apply guarded size and occurrence changes, regenerate and verify all targets.",
            apply_plan, {"changes": CHANGES, "save": BOOLEAN}, required=("changes",), writes=True),
)}
