"""Shared preconditions and result handling for Creo workflows."""

from collections.abc import Callable
from math import isfinite

from .creoson import CreosonError
from .operations import exact_name


def array(item, *, minimum=1, maximum=100, unique=False):
    return {"type": "array", "items": item, "minItems": minimum, "maxItems": maximum,
            "uniqueItems": unique}


def match_name(left, right):
    return isinstance(left, str) and isinstance(right, str) and left.casefold() == right.casefold()


def field(data, key, expected):
    value = data.get(key)
    if type(value) not in expected:
        raise CreosonError(f"Creo did not return a usable {key} field.")
    if type(value) is float and not isfinite(value):
        raise CreosonError(f"Creo returned a nonfinite {key} field.")
    return value


def records(data, key):
    values = data.get(key, [])
    if not isinstance(values, list) or any(not isinstance(value, dict) for value in values):
        raise CreosonError(f"Creo did not return a usable {key} list.")
    return values


def unique_names(names):
    names = [exact_name(name) for name in names]
    if len({name.casefold() for name in names}) != len(names):
        raise CreosonError("Each target name must appear once.")
    return names


def read_after_write(read: Callable, **details):
    try:
        return read()
    except CreosonError as error:
        raise CreosonError(f"Creo accepted the write. Readback failed: {error}",
                           **{**error.details, **details, "write_accepted": True}) from error


def require_match(matches, message, **details):
    if not matches:
        raise CreosonError(message, write_accepted=True, **details)


def run_batch(entries, apply):
    completed = []
    for index, entry in enumerate(entries):
        try:
            completed.append(apply(entry))
        except CreosonError as error:
            raise CreosonError(str(error), **{**error.details, "completed": completed, "failed_index": index}) from error
    return completed
