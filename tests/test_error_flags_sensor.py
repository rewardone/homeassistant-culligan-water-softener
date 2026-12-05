"""Regression tests for the error flags sensor state contract."""
from __future__ import annotations

import ast
from pathlib import Path


SENSOR_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "culligan"
    / "sensor.py"
)


def _load_error_flags_state():
    source = SENSOR_PATH.read_text()
    module = ast.parse(source)
    function = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "_error_flags_state"
    )
    isolated = ast.Module(body=[function], type_ignores=[])
    namespace = {}
    exec(compile(ast.fix_missing_locations(isolated), str(SENSOR_PATH), "exec"), namespace)
    return namespace["_error_flags_state"]


def test_error_flags_state_is_count_and_retains_other_scalar_values():
    state = _load_error_flags_state()

    assert state(["2026-01-01", "2026-01-02"]) == 2
    assert state([]) == 0
    assert state("none") == "none"


def test_error_flags_sensor_exposes_full_values_as_attribute():
    source = SENSOR_PATH.read_text()

    assert 'if SENSOR_ID in {PROPERTY_VALUE_MAP["error_flags"], "error_flags"}:' in source
    assert 'if self.sensor_id not in {PROPERTY_VALUE_MAP["error_flags"], "error_flags"}:' in source
    assert 'return {"error_flags": self.device.get_property_value(self.sensor_id)}' in source
