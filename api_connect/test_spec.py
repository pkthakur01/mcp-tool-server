import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from .bridge import discover
from .spec import load_spec, resolve_object

YAML = Path(__file__).with_name("example.yaml")


class SpecTests(unittest.TestCase):
    def setUp(self):
        self.spec = load_spec(YAML)

    def load(self, content, suffix):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ("test" + suffix)
            path.write_text(content)
            return load_spec(path)

    def test_yaml_equivalent_to_json(self):
        a = discover(self.spec, {"get_product", "list_products"})
        b = discover(load_spec(YAML.with_suffix(".json")), {"get_product", "list_products"})
        self.assertEqual(a, b)

    def test_local_schema_chain(self):
        self.spec["components"]["schemas"]["Alias"] = {
            "$ref": "#/components/schemas/ProductCode"}
        self.spec["components"]["parameters"]["ProductId"]["schema"] = {
            "$ref": "#/components/schemas/Alias"}
        op = discover(self.spec, {"get_product"})["get_product"]
        self.assertEqual(op.schema["properties"]["product_id"]["maxLength"], 32)

    def test_path_item_reference(self):
        self.spec["components"]["pathItems"] = {
            "Product": self.spec["paths"]["/products/{product_id}"]}
        self.spec["openapi"] = "3.1.0"
        self.spec["paths"]["/products/{product_id}"] = {
            "$ref": "#/components/pathItems/Product"}
        self.assertIn("get_product", discover(self.spec, {"get_product"}))

    def test_parameter_override(self):
        self.spec["paths"]["/products/{product_id}"]["get"]["parameters"] = [{
            "name": "product_id", "in": "path", "required": True,
            "schema": {"type": "string", "maxLength": 12}}]
        op = discover(self.spec, {"get_product"})["get_product"]
        self.assertEqual(op.schema["properties"]["product_id"]["maxLength"], 12)

    def test_pointer_escapes(self):
        root = {"a/b~c": {"type": "string"}}
        self.assertEqual(resolve_object(root, {"$ref": "#/a~1b~0c"}, "schema"),
                         {"type": "string"})

    def test_percent_encoded_pointer(self):
        root = {"a b": {"type": "integer"}}
        self.assertEqual(resolve_object(root, {"$ref": "#/a%20b"}, "schema"),
                         {"type": "integer"})

    def test_external_and_missing_references_rejected(self):
        for ref in ["https://example.org/schema.json", "./local.json#/schema",
                    "#/components/schemas/Missing", "#/bad~2escape", "#/bad%xy"]:
            with self.subTest(ref=ref):
                spec = copy.deepcopy(self.spec)
                spec["components"]["parameters"]["ProductId"]["schema"] = {"$ref": ref}
                with self.assertRaises(ValueError):
                    discover(spec, {"get_product"})

    def test_cycle_rejected(self):
        self.spec["components"]["schemas"]["ProductCode"] = {
            "$ref": "#/components/schemas/ProductCode"}
        with self.assertRaisesRegex(ValueError, "cyclic"):
            discover(self.spec, {"get_product"})

    def test_ref_siblings_rejected(self):
        self.spec["components"]["parameters"]["ProductId"]["schema"]["minLength"] = 30
        with self.assertRaisesRegex(ValueError, "siblings"):
            discover(self.spec, {"get_product"})

    def test_yaml_unsafe_and_duplicate_keys_rejected(self):
        for content in ["a: &a [1]\nb: *a", "a: 1\na: 2",
                        "x: !!python/object:object {}", "true: value",
                        "x: .nan"]:
            with self.subTest(content=content):
                with self.assertRaises(ValueError):
                    self.load(content, ".yaml")

    def test_json_duplicate_and_nonfinite_rejected(self):
        for content in ['{"a":1,"a":2}', '{"a":NaN}']:
            with self.assertRaises(ValueError):
                self.load(content, ".json")

    def test_depth_rejected(self):
        for suffix in [".yaml", ".json"]:
            with self.assertRaises(ValueError):
                self.load('{"a":' + '[' * 70 + '0' + ']' * 70 + '}', suffix)

    def test_openapi_30_exclusive_bound(self):
        self.spec["paths"]["/products"]["get"]["parameters"] = [{
            "name": "limit", "in": "query",
            "schema": {"type": "integer", "minimum": 0, "exclusiveMinimum": True}}]
        schema = discover(self.spec, {"list_products"})["list_products"].schema
        self.assertEqual(schema["properties"]["limit"], {"type": "integer", "exclusiveMinimum": 0})

    def test_unselected_parameter_ref_not_resolved(self):
        self.spec["components"]["parameters"]["ProductId"]["schema"] = {
            "$ref": "https://example.org/no-fetch"}
        self.assertIn("list_products", discover(self.spec, {"list_products"}))

    def test_preview_without_upstream(self):
        result = subprocess.run([sys.executable, "-m", "api_connect", "--spec",
                                 str(YAML), "--allow", "get_product", "--preview"],
                                capture_output=True, text=True, timeout=15, check=True)
        tools = json.loads(result.stdout)
        self.assertEqual(tools[0]["name"], "get_product")
        self.assertEqual(tools[0]["inputSchema"]["required"], ["product_id"])

    def test_yaml_dates_and_yes_remain_strings(self):
        self.assertEqual(self.load("date: 2027-01-02\nstatus: yes\n", ".yaml"),
                         {"date": "2027-01-02", "status": "yes"})


if __name__ == "__main__":
    unittest.main()
