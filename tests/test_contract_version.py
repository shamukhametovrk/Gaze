"""Compare the released v1 request surface with the current OpenAPI contract."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def breaking_changes(previous, current):
    def resolve(spec, schema):
        while "$ref" in schema:
            ref = schema["$ref"]
            if not ref.startswith("#/"):
                raise ValueError(f"External reference: {ref}")
            schema = spec
            for part in ref[2:].split("/"):
                schema = schema[part.replace("~1", "/").replace("~0", "~")]
        return schema

    def required_changes(old, new, location, seen):
        pair = (id(old), id(new))
        if pair in seen:
            return
        seen = seen | {pair}
        old, new = resolve(previous, old), resolve(current, new)
        if old.get("type") and new.get("type") and old["type"] != new["type"]:
            yield location + ": type changed"
        for field in set(new.get("required", [])) - set(old.get("required", [])):
            yield location + ": required " + field
        if "items" in old and "items" in new:
            yield from required_changes(old["items"], new["items"], location + "[]", seen)
        for field in old.get("properties", {}).keys() & new.get("properties", {}).keys():
            yield from required_changes(old["properties"][field], new["properties"][field],
                                        location + "." + field, seen)

    def response_changes(old, new, location, seen):
        pair = (id(old), id(new))
        if pair in seen:
            return
        seen = seen | {pair}
        old, new = resolve(previous, old), resolve(current, new)
        if old.get("type") and old.get("type") != new.get("type"):
            yield location + ": response type changed"
        for field in set(old.get("required", [])) - set(new.get("required", [])):
            yield location + ": response field no longer required " + field
        for field in set(old.get("required", [])) - set(new.get("properties", {})):
            yield location + ": required response property removed " + field
        for field in old.get("properties", {}).keys() & new.get("properties", {}).keys():
            yield from response_changes(old["properties"][field], new["properties"][field],
                                        location + "." + field, seen)
        if "items" in old and "items" in new:
            yield from response_changes(old["items"], new["items"], location + "[]", seen)

    for path, operations in previous["paths"].items():
        for method, operation in operations.items():
            if method not in METHODS:
                continue
            label = f"{method.upper()} {path}"
            replacement = current["paths"].get(path, {}).get(method)
            if replacement is None:
                yield label + ": removed"
                continue
            def parameters(spec, path_item, op):
                result = {}
                for param in path_item.get("parameters", []) + op.get("parameters", []):
                    param = resolve(spec, param)
                    result[(param["in"], param["name"])] = param
                return result
            old_params = parameters(previous, operations, operation)
            new_params = parameters(current, current["paths"][path], replacement)
            for key, param in new_params.items():
                if param.get("required") and not old_params.get(key, {}).get("required"):
                    yield label + ": required parameter " + str(key)
                if key in old_params:
                    yield from required_changes(old_params[key].get("schema", {}),
                                                param.get("schema", {}), label + str(key), set())
            old_body = operation.get("requestBody", {})
            new_body = replacement.get("requestBody", {})
            if old_body:
                old_body = resolve(previous, old_body)
            if new_body:
                new_body = resolve(current, new_body)
            if new_body.get("required") and not old_body.get("required"):
                yield label + ": required body"
            for media in old_body.get("content", {}).keys() - new_body.get("content", {}).keys():
                yield label + ": request media removed " + media
            for media in old_body.get("content", {}).keys() & new_body.get("content", {}).keys():
                yield from required_changes(old_body["content"][media].get("schema", {}),
                                            new_body["content"][media].get("schema", {}),
                                            label + " body", set())
            for status, old_response in operation.get("responses", {}).items():
                new_response = replacement.get("responses", {}).get(status)
                if new_response is None:
                    yield label + ": response removed " + status
                    continue
                old_response = resolve(previous, old_response)
                new_response = resolve(current, new_response)
                for media in old_response.get("content", {}):
                    if media not in new_response.get("content", {}):
                        yield label + ": response media removed " + media
                        continue
                    yield from response_changes(old_response["content"][media].get("schema", {}),
                                                new_response["content"][media].get("schema", {}),
                                                label + " " + status, set())


def version_matches(version, changes):
    return version > 1 if changes else version == 1


def test_v1_contract_remains_compatible():
    from typing import get_args
    from app.main import HealthResponse

    previous = yaml.safe_load((ROOT / "tests/contracts/api-v1.yaml").read_text(encoding="utf-8"))
    current = yaml.safe_load((ROOT / "backend/openapi.yaml").read_text(encoding="utf-8"))
    (version,) = get_args(HealthResponse.model_fields["api_version"].annotation)
    health = current["paths"]["/health"]["get"]["responses"]["200"]["content"]["application/json"]
    assert health["schema"]["properties"]["api_version"]["const"] == version
    changes = list(breaking_changes(previous, current))
    assert version_matches(version, changes), (version, changes)


def test_contract_checker_detects_breaks_and_allows_additions():
    from copy import deepcopy
    old = {"paths": {"/x": {"get": {"parameters": [
        {"in": "query", "name": "a", "schema": {"type": "string"}}]}}}}
    new = deepcopy(old)
    new["paths"]["/y"] = {"post": {}}
    new["paths"]["/x"]["get"]["parameters"].append(
        {"in": "query", "name": "b", "schema": {"type": "string"}})
    changes = list(breaking_changes(old, new))
    assert version_matches(1, changes) and not version_matches(2, changes)
    new["paths"]["/x"]["get"]["parameters"][0]["required"] = True
    changes = list(breaking_changes(old, new))
    assert not version_matches(1, changes) and version_matches(2, changes)
    del new["paths"]["/x"]["get"]
    assert list(breaking_changes(old, new)) == ["GET /x: removed"]


def test_contract_checker_rejects_response_and_media_breaks():
    from copy import deepcopy
    schema = {"type": "object", "required": ["id"],
              "properties": {"id": {"type": "string"}}}
    old = {"paths": {"/x": {"post": {
        "requestBody": {"content": {"application/json": {"schema": schema}}},
        "responses": {"200": {"content": {"application/json": {"schema": schema}}}}}}}}
    new = deepcopy(old)
    op = new["paths"]["/x"]["post"]
    op["requestBody"]["content"].clear()
    response = op["responses"]["200"]["content"]["application/json"]["schema"]
    response["required"] = []
    response["properties"]["id"]["type"] = "integer"
    changes = list(breaking_changes(old, new))
    assert any("request media removed" in change for change in changes)
    assert any("no longer required id" in change for change in changes)
    assert any("response type changed" in change for change in changes)
    del op["responses"]["200"]
    assert any("response removed 200" in change for change in breaking_changes(old, new))
