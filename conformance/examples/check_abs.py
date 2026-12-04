# SPDX-License-Identifier: Apache-2.0
"""Opt-in checks for the .test conversion example."""

from pathlib import Path
import sys

from google.protobuf import json_format
import pytest
from substrait import plan_pb2
from substrait.test import test_case_pb2

from conformance.examples import convert_abs


SOURCE = Path("tests/cases/arithmetic/abs.test")
VERSION = plan_pb2.Version(minor_number=109, patch_number=1)


def test_example_writes_plan_and_expectation(tmp_path, monkeypatch):
    prefix = tmp_path / "abs"
    monkeypatch.setattr(convert_abs, "checkout_version", lambda: VERSION)
    monkeypatch.setattr(sys, "argv", ["convert_abs", "--output-prefix", str(prefix)])
    convert_abs.main()
    test = test_case_pb2.TestCase.FromString(prefix.with_suffix(".binpb").read_bytes())
    assert test == json_format.Parse(
        prefix.with_suffix(".json").read_text(), test_case_pb2.TestCase()
    )
    assert test.plan.version == VERSION

    project = test.plan.relations[0].root.input.project
    function = project.expressions[0].scalar_function
    declaration = test.plan.extensions[0].extension_function
    assert len(project.input.read.virtual_table.expressions) == 1
    assert list(project.common.emit.output_mapping) == [1]
    assert function.function_reference == declaration.function_anchor
    assert (
        declaration.extension_urn_reference
        == test.plan.extension_urns[0].extension_urn_anchor
    )
    assert declaration.name == "abs:i8"
    assert function.arguments[0].value.literal.i8 == 25
    assert test.output_data.rows[0].fields[0].i8 == 25
    assert test.output_data.schema.struct.types[0] == function.output_type
    assert (
        test.output_data.row_comparison
        == test_case_pb2.OutputData.ROW_COMPARISON_UNORDERED
    )


@pytest.mark.parametrize(
    ("case_index", "message"),
    [
        (7, "no function options"),
        (8, "no function options"),
        (9, "no function options"),
        (-1, "Case index"),
        (10, "Case index"),
    ],
)
def test_example_rejects_unsupported_cases(case_index, message):
    with pytest.raises(ValueError, match=message):
        convert_abs.convert_abs_case(SOURCE, case_index, VERSION)
