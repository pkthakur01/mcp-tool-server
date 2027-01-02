"""Bounded local OpenAPI loader and JSON Pointer resolver.

No network/file reference fetching; no YAML anchors/aliases; duplicate keys fail.
"""
import json
import math
import re
from pathlib import Path
from urllib.parse import unquote

import yaml

MAX_BYTES = 1_000_000
MAX_DEPTH = 64
MAX_NODES = 100_000
MAX_REF_CHAIN = 32


def unique_mapping(pairs):
    result = {}
    for key, value in pairs:
        if not isinstance(key, str):
            raise ValueError("Specification mapping keys must be strings")
        if key in result:
            raise ValueError(f"Duplicate key: {key}")
        result[key] = value
    return result


class StrictLoader(yaml.SafeLoader):
    """Safe YAML subset with JSON-compatible mappings and no implicit timestamps."""


StrictLoader.yaml_implicit_resolvers = {
    key: [(tag, pattern) for tag, pattern in values
          if tag not in {"tag:yaml.org,2002:timestamp", "tag:yaml.org,2002:bool"}]
    for key, values in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
StrictLoader.add_implicit_resolver("tag:yaml.org,2002:bool",
                                  re.compile(r"^(?:true|false|True|False|TRUE|FALSE)$"),
                                  list("tTfF"))


def construct_mapping(loader, node):
    return unique_mapping(loader.construct_pairs(node, deep=True))


StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
                             construct_mapping)


def validate_json_tree(root):
    stack = [(root, 0)]
    count = 0
    while stack:
        value, depth = stack.pop()
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH:
            raise ValueError("Specification too complex")
        if isinstance(value, dict):
            if any(not isinstance(key, str) for key in value):
                raise ValueError("Specification mapping keys must be strings")
            stack.extend((child, depth + 1) for child in value.values())
        elif isinstance(value, list):
            stack.extend((child, depth + 1) for child in value)
        elif not (value is None or type(value) in {str, int, bool, float}):
            raise ValueError("Only JSON-compatible values allowed")
        elif type(value) is float and not math.isfinite(value):
            raise ValueError("Non-finite number in specification")


def load_spec(path: Path) -> dict:
    with path.open("rb") as f:
        data = f.read(MAX_BYTES + 1)
    return parse_spec(data, path.suffix)


def parse_spec(data: bytes, suffix: str) -> dict:
    """Parse bounded in-memory spec bytes, shared by the CLI and dashboard."""
    if len(data) > MAX_BYTES:
        raise ValueError("Specification exceeds 1 MB")
    try:
        if suffix.lower() in {".yaml", ".yml"}:
            depth = 0
            for count, event in enumerate(yaml.parse(data, Loader=StrictLoader), 1):
                if count > MAX_NODES or depth > MAX_DEPTH:
                    raise ValueError("Specification too complex")
                if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None):
                    raise ValueError("YAML anchors and aliases are not supported")
                if isinstance(event, (yaml.MappingStartEvent, yaml.SequenceStartEvent)):
                    depth += 1
                elif isinstance(event, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
                    depth -= 1
            result = yaml.load(data, Loader=StrictLoader)
        elif suffix.lower() == ".json":
            result = json.loads(data, object_pairs_hook=unique_mapping)
        else:
            raise ValueError("Expected a .json, .yaml or .yml specification")
    except (yaml.YAMLError, json.JSONDecodeError, UnicodeError, RecursionError) as exc:
        raise ValueError("Invalid or overly complex specification") from exc
    if not isinstance(result, dict):
        raise ValueError("Expected a specification object")
    validate_json_tree(result)
    return result


def _pointer(root, pointer):
    if not isinstance(pointer, str) or not pointer.startswith("#/"):
        raise ValueError("Only local JSON Pointer references (#/...) are supported")
    if re.search(r"%(?![0-9a-fA-F]{2})", pointer):
        raise ValueError("Invalid percent escape in reference")
    try:
        decoded = unquote(pointer[1:], errors="strict")
    except UnicodeError as exc:
        raise ValueError("Invalid reference encoding") from exc
    current = root
    for part in decoded[1:].split("/"):
        if re.search(r"~(?![01])", part):
            raise ValueError("Invalid JSON Pointer escape")
        key = part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict) and key in current:
            current = current[key]
        elif (isinstance(current, list) and re.fullmatch(r"0|[1-9][0-9]{0,5}", key)
              and int(key) < len(current)):
            current = current[int(key)]
        else:
            raise ValueError("Unresolved local reference")
    return current, decoded


def resolve_object(root, value, label):
    """Resolve a direct chain of local references without ignoring sibling constraints."""
    seen = set()
    while isinstance(value, dict) and "$ref" in value:
        if set(value) != {"$ref"}:
            raise ValueError(f"{label}: reference siblings are not supported")
        value, canonical = _pointer(root, value["$ref"])
        if canonical in seen or len(seen) >= MAX_REF_CHAIN:
            raise ValueError(f"{label}: cyclic or too-deep reference")
        seen.add(canonical)
    if not isinstance(value, dict):
        raise ValueError(f"{label}: expected an object")
    return value
