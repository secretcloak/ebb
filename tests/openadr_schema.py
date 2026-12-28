"""Checks messages against the official OpenADR 3.1.0 interface description."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import yaml
from openapi_schema_validator import OAS30Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

SPEC = yaml.safe_load((Path(__file__).parent / "data/openadr-3.1.0.yaml").read_text())
# The description contradicts itself about a stored site ("ven"). One half demands an object type
# from a list with VEN in it. The other half demands BL_VEN_REQUEST, which is not on that list, so
# no answer at all could pass. Stored sites are checked against the first half only.
_SCHEMAS = SPEC["components"]["schemas"]
_STORED = copy.deepcopy(_SCHEMAS["BlVenRequest"])
del _STORED["properties"]["objectType"]
_SCHEMAS["ven"]["allOf"][1] = _STORED
_REGISTRY: Registry[Any] = Registry().with_resource("spec:", Resource(SPEC, DRAFT202012))


def _absolute(node: Any) -> Any:
    if isinstance(node, dict):
        return {
            key: f"spec:{value}" if key == "$ref" and value.startswith("#") else _absolute(value)
            for key, value in node.items()
        }
    if isinstance(node, list):
        return [_absolute(item) for item in node]
    return node


def _operation(method: str, path: str) -> dict[str, Any]:
    for template, item in SPEC["paths"].items():
        if re.fullmatch(re.sub(r"\{\w+\}", "[^/]+", template), path) and method.lower() in item:
            found: dict[str, Any] = item[method.lower()]
            return found
    raise AssertionError(f"the standard has no {method} {path}")


def _check(content: dict[str, Any], message: Any) -> None:
    (body,) = content.values()
    validator = OAS30Validator(_absolute(body["schema"]), registry=_REGISTRY)
    problems = [f"{error.json_path}: {error.message}" for error in validator.iter_errors(message)]
    assert not problems, "\n".join(problems) + "\n" + json.dumps(message, indent=1)


def check(
    method: str, path: str, query: set[str], request: Any, status: int, response: Any
) -> None:
    operation = _operation(method, path)
    allowed = {p["name"] for p in operation.get("parameters", []) if p.get("in") == "query"}
    assert query <= allowed, f"unknown query parameters {query - allowed}"
    if request is not None:
        _check(operation["requestBody"]["content"], request)
    answer = operation["responses"].get(str(status))
    assert answer is not None, f"{method} {path} may not answer {status}"
    if "$ref" not in answer:
        _check(answer["content"], response)
