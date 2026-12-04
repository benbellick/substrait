# SPDX-License-Identifier: Apache-2.0
"""Opt-in checks for the .test conversion example."""

from pathlib import Path
import sys

from google.protobuf import json_format
import pytest
from substrait import plan_pb2, type_pb2
from substrait.test import test_case_pb2

from conformance.examples import convert_abs


SOURCE = Path("tests/cases/arithmetic/abs.test")
VERSION = plan_pb2.Version(major_number=0, minor_number=109, patch_number=1)


def test_abs_plan_and_expectation():
    test = convert_abs.convert_abs_case(SOURCE, 0, VERSION)
    assert test.name == "abs.test[0]"
    assert test.plan.version == VERSION
    assert test.plan.execution_behavior.variable_eval_mode == (
        plan_pb2.ExecutionBehavior.VARIABLE_EVALUATION_MODE_PER_PLAN
    )
    assert len(test.plan.relations) == 1
    root = test.plan.relations[0].root
    assert list(root.names) == ["result"]
    project = root.input.project
    assert list(project.common.emit.output_mapping) == [1]
    read = project.input.read
    assert read.common.WhichOneof("emit_kind") == "direct"
    assert list(read.base_schema.names) == ["dummy"]
    assert read.base_schema.struct.types[0].WhichOneof("kind") == "i32"
    assert len(read.virtual_table.expressions) == 1
    assert len(read.virtual_table.expressions[0].fields) == 1
    assert read.virtual_table.expressions[0].fields[0].literal.i32 == 0

    assert len(project.expressions) == 1
    function = project.expressions[0].scalar_function
    declaration = test.plan.extensions[0].extension_function
    extension = test.plan.extension_urns[0]
    assert function.function_reference == declaration.function_anchor
    assert declaration.extension_urn_reference == extension.extension_urn_anchor
    assert extension.urn == convert_abs.ARITHMETIC_URN
    assert declaration.name == "abs:i8"
    assert len(function.arguments) == 1
    assert function.arguments[0].value.literal.i8 == 25
    assert function.output_type.i8.nullability == type_pb2.Type.NULLABILITY_REQUIRED

    assert test.WhichOneof("expectation") == "output_data"
    output = test.output_data
    assert list(output.schema.names) == ["result"]
    assert list(output.schema.struct.types) == [function.output_type]
    assert len(output.rows) == 1
    assert len(output.rows[0].fields) == 1
    assert output.rows[0].fields[0].i8 == 25
    assert output.row_comparison == test_case_pb2.OutputData.ROW_COMPARISON_UNORDERED


@pytest.mark.parametrize(
    ("case_index", "type_name", "argument", "expected"),
    [
        (1, "i16", -200, 200),
        (2, "i32", 30000, 30000),
        (3, "i64", -9223372036854775800, 9223372036854775800),
        (4, "fp32", 2.55, 2.55),
        (5, "fp64", -2.0000007152557373, 2.0000007152557373),
    ],
)
def test_numeric_literals(case_index, type_name, argument, expected):
    test = convert_abs.convert_abs_case(SOURCE, case_index, VERSION)
    function = test.plan.relations[0].root.input.project.expressions[0].scalar_function
    assert test.plan.extensions[0].extension_function.name == f"abs:{type_name}"
    assert function.output_type.WhichOneof("kind") == type_name
    input_literal = function.arguments[0].value.literal
    output_literal = test.output_data.rows[0].fields[0]
    assert input_literal.WhichOneof("literal_type") == type_name
    assert output_literal.WhichOneof("literal_type") == type_name
    if type_name.startswith("fp"):
        assert getattr(input_literal, type_name) == pytest.approx(argument)
        assert getattr(output_literal, type_name) == pytest.approx(expected)
    else:
        assert getattr(input_literal, type_name) == argument
        assert getattr(output_literal, type_name) == expected


def test_typed_null():
    test = convert_abs.convert_abs_case(SOURCE, 6, VERSION)
    function = test.plan.relations[0].root.input.project.expressions[0].scalar_function
    assert test.plan.extensions[0].extension_function.name == "abs:i8"
    assert function.output_type.i8.nullability == type_pb2.Type.NULLABILITY_NULLABLE
    assert function.arguments[0].value.literal.WhichOneof("literal_type") == "null"
    assert function.arguments[0].value.literal.null == function.output_type
    assert test.output_data.rows[0].fields[0].null == function.output_type
    assert test.output_data.schema.struct.types[0] == function.output_type


@pytest.mark.parametrize("case_index", [7, 8, 9])
def test_unsupported_cases_are_rejected(case_index):
    with pytest.raises(ValueError, match="no function options"):
        convert_abs.convert_abs_case(SOURCE, case_index, VERSION)


@pytest.mark.parametrize("case_index", [-1, 10])
def test_out_of_range_case_index(case_index):
    with pytest.raises(ValueError, match="Case index"):
        convert_abs.convert_abs_case(SOURCE, case_index, VERSION)


def test_write_machine_formats(tmp_path, monkeypatch):
    prefix = tmp_path / "generated" / "abs"
    monkeypatch.setattr(convert_abs, "checkout_version", lambda: VERSION)
    monkeypatch.setattr(sys, "argv", ["convert_abs", "--output-prefix", str(prefix)])
    convert_abs.main()
    binary = test_case_pb2.TestCase.FromString(
        prefix.with_suffix(".binpb").read_bytes()
    )
    readable = json_format.Parse(
        prefix.with_suffix(".json").read_text(), test_case_pb2.TestCase()
    )
    assert binary == readable == convert_abs.convert_abs_case(SOURCE, 0, VERSION)
