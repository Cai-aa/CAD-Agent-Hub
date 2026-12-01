"""Shared fields for the public Creo build schema."""

from .catalog import NUMBER, schema
from .workflow import array

LABEL = {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,30}$"}
KEY = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
REVISION = {"type": "integer", "minimum": 0}
POINT = {"type": "array", "minItems": 2, "maxItems": 2, "items": NUMBER}
POINT3 = {"type": "array", "minItems": 3, "maxItems": 3, "items": NUMBER}
ENTITY_ID = {"type": "integer", "minimum": 0, "maximum": 2147483647}
ID_SET = array(ENTITY_ID, unique=True)


def variant(kind, fields, optional=()):
    return schema(
        {"kind": {"const": kind}, **fields},
        ("kind", *(field for field in fields if field not in optional)),
    )
