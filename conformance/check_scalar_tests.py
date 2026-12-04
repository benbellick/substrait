# SPDX-License-Identifier: Apache-2.0
"""Opt-in checks for scalar corpus generation."""

import json
from pathlib import Path

from google.protobuf import json_format
import pytest
from substrait import plan_pb2, type_pb2
from substrait.test import test_case_pb2

from conformance.generate_scalar_tests import generate
from conformance.scalar_literals import LiteralEncoder
from conformance.scalar_tests import ScalarTestConverter, skip_reason
from tests.helpers import make_scalar_header
from tests.parser.case_file_parser import parse_one_file
from tests.parser.nodes import CaseLiteral


VERSION = plan_pb2.Version(minor_number=109, patch_number=1)


@pytest.fixture(scope="module")
def converter():
    return ScalarTestConverter()


def converted(converter, path, index):
    case = parse_one_file(f"tests/cases/{path}.test").testcases[index]
    return converter.convert(case, f"{path}[{index}]", VERSION)


def test_function_options_and_evaluation_error(converter):
    test = converted(converter, "arithmetic/abs", 7)
    assert test.WhichOneof("expectation") == "evaluation_error"
    function = test.plan.relations[0].root.input.project.expressions[0].scalar_function
    assert function.output_type.i8.nullability == type_pb2.Type.NULLABILITY_REQUIRED
    assert function.arguments[0].value.literal.i8 == -128
    assert function.options[0].name == "overflow"
    assert list(function.options[0].preference) == ["ERROR"]


def test_option_success(converter):
    test = converted(converter, "arithmetic/abs", 8)
    assert test.output_data.rows[0].fields[0].i8 == 127
    function = test.plan.relations[0].root.input.project.expressions[0].scalar_function
    assert list(function.options[0].preference) == ["SATURATE"]


def test_generic_and_variadic_signatures(converter):
    comparison = converted(converter, "comparison/equal", 0)
    assert comparison.plan.extensions[0].extension_function.name == "equal:any_any"
    variadic = converted(converter, "string/concat", 0)
    assert variadic.plan.extensions[0].extension_function.name == "concat:str"


def test_positional_enum(converter):
    test = converted(converter, "datetime/extract", 0)
    assert test.plan.extensions[0].extension_function.name == "extract:req_pts"
    function = test.plan.relations[0].root.input.project.expressions[0].scalar_function
    assert function.arguments[0].WhichOneof("arg_type") == "enum"
    assert function.arguments[0].enum == "YEAR"
    assert test.output_data.rows[0].fields[0].i64 == 2016


def test_unsigned_structure_and_type_anchor(converter):
    test = converted(converter, "arithmetic_unsigned/add", 0)
    declaration = next(
        item.extension_type
        for item in test.plan.extensions
        if item.HasField("extension_type")
    )
    assert declaration.name == "u8"
    assert test.plan.extensions[0].extension_function.name == "add:u!u8_u!u8"
    result_type = test.output_data.schema.struct.types[0].user_defined
    result = test.output_data.rows[0].fields[0].user_defined
    assert (
        declaration.type_anchor == result_type.type_reference == result.type_reference
    )
    assert result.struct.fields[0].string == "250"


@pytest.mark.parametrize(
    ("value", "type_name", "expected_field", "expected"),
    [
        (
            "00112233-4455-6677-8899-aabbccddeeff",
            "uuid",
            "uuid",
            bytes.fromhex("00112233445566778899aabbccddeeff"),
        ),
        ("'\\d'", "str", "string", "\\d"),
        ("'it''s'", "str", "string", "it's"),
        ("1969-12-31", "date", "date", -1),
        ("1969-12-31T23:59:59.5", "pts<6>", "precision_timestamp", -500000),
        ("1970-01-01T01:00:00+01:00", "ptstz<6>", "precision_timestamp_tz", 0),
        ("01:02:03.45", "pt<6>", "precision_time", 3723450000),
    ],
)
def test_literal_encodings(value, type_name, expected_field, expected):
    encoder = LiteralEncoder(plan_pb2.Plan(), "example", {})
    result = encoder.encode_literal(CaseLiteral(value=value, type=type_name))
    actual = getattr(result, expected_field)
    assert (
        actual.value if expected_field.startswith("precision_") else actual
    ) == expected


def test_decimal_does_not_round_at_python_default_precision():
    encoder = LiteralEncoder(plan_pb2.Plan(), "example", {})
    value = "-123456789012345678901234567890123456.78"
    literal = encoder.encode_literal(CaseLiteral(value=value, type="dec<38,2>"))
    assert len(literal.decimal.value) == 16
    assert (
        int.from_bytes(literal.decimal.value, "little", signed=True)
        == -12345678901234567890123456789012345678
    )
    assert literal.decimal.precision == 38
    assert literal.decimal.scale == 2
    with pytest.raises(ValueError, match="cannot be represented"):
        encoder.encode_literal(CaseLiteral(value="1.23", type="dec<3,1>"))


def test_list_nulls_and_empty_lists():
    encoder = LiteralEncoder(plan_pb2.Plan(), "example", {})
    nonempty = encoder.encode_literal(
        CaseLiteral(value=["1", "Null"], type="list<i32?>")
    )
    assert nonempty.list.values[0].i32 == 1
    assert nonempty.list.values[0].nullable
    assert (
        nonempty.list.values[1].null.i32.nullability
        == type_pb2.Type.NULLABILITY_NULLABLE
    )
    empty = encoder.encode_literal(CaseLiteral(value=[], type="list<i32>"))
    assert empty.WhichOneof("literal_type") == "empty_list"
    assert empty.empty_list.type.i32.nullability == type_pb2.Type.NULLABILITY_REQUIRED


def test_only_approved_kinds_are_skipped():
    undefined = parse_one_file("tests/cases/arithmetic/abs.test").testcases[9]
    function = parse_one_file("tests/cases/list/transform.test").testcases[0]
    error = parse_one_file("tests/cases/arithmetic/abs.test").testcases[7]
    assert skip_reason(undefined) == "undefined result"
    assert skip_reason(function) == "lambda/function argument"
    assert skip_reason(error) is None


def test_unknown_options_are_conversion_failures(converter):
    with pytest.raises(ValueError, match="Unknown option"):
        converted(converter, "string/regexp_string_split", 15)


def test_manifest_accounts_for_generated_skipped_and_failed_cases(tmp_path):
    source = tmp_path / "sources"
    source.mkdir()
    (source / "abs.test").write_text(
        make_scalar_header("v1.0", "extension:io.substrait:functions_arithmetic")
        + "abs(25::i8) = 25::i8\n"
        + "abs(-128::i8) [overflow:SILENT] = <!UNDEFINED>\n"
        + "abs(25::i8) [unknown:ERROR] = 25::i8\n"
    )
    output = tmp_path / "output"
    manifest = generate(source, output, VERSION)
    assert manifest["counts"] == {"generated": 1, "skipped": 1, "failed": 1}
    assert [entry["case_index"] for entry in manifest["cases"]] == [0, 1, 2]
    assert len(manifest["sources"][0]["sha256"]) == 64
    entry = manifest["cases"][0]
    binary = test_case_pb2.TestCase.FromString((output / entry["binary"]).read_bytes())
    readable = json_format.Parse(
        (output / entry["json"]).read_text(), test_case_pb2.TestCase()
    )
    assert binary == readable
    assert json.loads((output / "manifest.json").read_text()) == manifest
    assert generate(source, output, VERSION) == manifest
