# SPDX-License-Identifier: Apache-2.0
"""Opt-in checks for scalar corpus generation."""

import pytest
from substrait import plan_pb2, type_pb2

from conformance.generate_scalar_tests import generate
from conformance.scalar_literals import LiteralEncoder
from conformance.scalar_tests import ScalarTestConverter, skip_reason
from tests.helpers import make_scalar_header, parse_string
from tests.parser.nodes import CaseLiteral


VERSION = plan_pb2.Version(minor_number=109, patch_number=1)


def parse_case(source, extension="functions_arithmetic"):
    header = make_scalar_header("v1.0", f"extension:io.substrait:{extension}")
    return parse_string(header + source).testcases[0]


@pytest.fixture(scope="module")
def convert():
    converter = ScalarTestConverter()

    def convert_source(source, extension="functions_arithmetic"):
        return converter.convert(parse_case(source, extension), "example", VERSION)

    return convert_source


@pytest.fixture
def encode():
    encoder = LiteralEncoder(plan_pb2.Plan(), "example", {})
    return lambda value, type_name: encoder.encode_literal(
        CaseLiteral(value, type_name)
    )


def scalar_function(test):
    return test.plan.relations[0].root.input.project.expressions[0].scalar_function


def test_error_case_preserves_requested_semantics(convert):
    test = convert("abs(-128::i8) [overflow:ERROR] = <!ERROR>")
    function = scalar_function(test)
    assert test.WhichOneof("expectation") == "evaluation_error"
    assert function.output_type.WhichOneof("kind") == "i8"
    assert function.options[0].name == "overflow"
    assert list(function.options[0].preference) == ["ERROR"]


@pytest.mark.parametrize(
    ("source", "extension", "signature"),
    [
        ("equal(1::i8, 2::i8) = false::bool", "functions_comparison", "equal:any_any"),
        ("concat('a'::str, 'b'::str) = 'ab'::str", "functions_string", "concat:str"),
    ],
)
def test_generic_and_variadic_signatures(convert, source, extension, signature):
    test = convert(source, extension)
    assert test.plan.extensions[0].extension_function.name == signature


def test_positional_enum(convert):
    test = convert(
        "extract(YEAR::enum, 2016-01-01T00:00:00::pts<6>) = 2016::i64",
        "functions_datetime",
    )
    assert test.plan.extensions[0].extension_function.name == "extract:req_pts"
    assert scalar_function(test).arguments[0].enum == "YEAR"


def test_unsigned_values_share_the_declared_type_anchor(convert):
    test = convert(
        "add(('200')::u!u8, ('50')::u!u8) = ('250')::u!u8", "unsigned_integers"
    )
    declaration = next(
        item.extension_type
        for item in test.plan.extensions
        if item.HasField("extension_type")
    )
    expected = test.output_data
    assert declaration.name == "u8"
    assert (
        declaration.type_anchor
        == expected.schema.struct.types[0].user_defined.type_reference
    )
    assert (
        declaration.type_anchor
        == expected.rows[0].fields[0].user_defined.type_reference
    )
    assert expected.rows[0].fields[0].user_defined.struct.fields[0].string == "250"


def test_decimal_preserves_all_38_digits(encode):
    literal = encode("-123456789012345678901234567890123456.78", "dec<38,2>").decimal
    assert (
        int.from_bytes(literal.value, "little", signed=True)
        == -12345678901234567890123456789012345678
    )
    assert (len(literal.value), literal.precision, literal.scale) == (16, 38, 2)


def test_decimal_rejects_loss_of_precision(encode):
    with pytest.raises(ValueError, match="cannot be represented"):
        encode("1.23", "dec<3,1>")


def test_large_integer_stays_exact(encode):
    assert encode("9223372036854775800", "i64").i64 == 9223372036854775800


def test_typed_null_matches_output_schema(convert):
    test = convert("abs(Null::i8?) = Null::i8?")
    function = scalar_function(test)
    assert function.output_type.i8.nullability == type_pb2.Type.NULLABILITY_NULLABLE
    assert function.arguments[0].value.literal.null == function.output_type
    assert (
        test.output_data.rows[0].fields[0].null
        == test.output_data.schema.struct.types[0]
    )


def test_regex_backslashes_are_preserved(encode):
    assert encode(r"'\d'", "str").string == r"\d"


def test_timestamp_before_epoch_keeps_fractional_seconds(encode):
    assert (
        encode("1969-12-31T23:59:59.5", "pts<6>").precision_timestamp.value == -500000
    )


def test_timestamp_is_normalized_to_utc(encode):
    assert (
        encode("1970-01-01T01:00:00+01:00", "ptstz<6>").precision_timestamp_tz.value
        == 0
    )


def test_null_list_elements_keep_their_type(encode):
    literal = encode(["1", "Null"], "list<i32?>")
    assert literal.list.values[0].i32 == 1
    assert literal.list.values[0].nullable
    assert (
        literal.list.values[1].null.i32.nullability
        == type_pb2.Type.NULLABILITY_NULLABLE
    )


def test_empty_list_keeps_its_element_type(encode):
    literal = encode([], "list<i32>")
    assert literal.WhichOneof("literal_type") == "empty_list"
    assert literal.empty_list.type.WhichOneof("kind") == "i32"


def test_lambda_is_explicitly_skipped():
    case = parse_case(
        "transform([1]::list<i32>, (x -> multiply(x, 2::i32))::func<i32 -> i32>) = [2]::list<i32>",
        "functions_list",
    )
    assert skip_reason(case) == "lambda/function argument"


def test_manifest_accounts_for_every_case(tmp_path):
    source = tmp_path / "sources"
    source.mkdir()
    (source / "abs.test").write_text(
        make_scalar_header("v1.0", "extension:io.substrait:functions_arithmetic")
        + "abs(25::i8) = 25::i8\n"
        + "abs(-128::i8) [overflow:SILENT] = <!UNDEFINED>\n"
        + "abs(25::i8) [unknown:ERROR] = 25::i8\n"
    )
    manifest = generate(source, tmp_path / "output", VERSION)
    assert manifest["counts"] == {"generated": 1, "skipped": 1, "failed": 1}
    success, skipped, failed = manifest["cases"]
    assert success["case_index"] == 0
    assert (tmp_path / "output" / success["binary"]).is_file()
    assert skipped["reason"] == "undefined result"
    assert "Unknown option" in failed["reason"]
