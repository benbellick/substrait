# SPDX-License-Identifier: Apache-2.0
"""Convert one numeric abs.test case into a conformance test envelope."""

import argparse
from pathlib import Path
import subprocess

from substrait import plan_pb2
from substrait.test import test_case_pb2

from conformance.generate_scalar_tests import checkout_version, write_test
from conformance.scalar_tests import ScalarTestConverter
from tests.parser.case_file_parser import parse_one_file
from tests.parser.nodes import CaseLiteral


NUMERIC_TYPES = {"i8", "i16", "i32", "i64", "fp32", "fp64"}
ARITHMETIC_URN = "extension:io.substrait:functions_arithmetic"


def convert_abs_case(
    source: Path, case_index: int, version: plan_pb2.Version
) -> test_case_pb2.TestCase:
    """Select one basic abs case and use the shared scalar converter."""
    test_file = parse_one_file(str(source))
    if not 0 <= case_index < len(test_file.testcases):
        raise ValueError(
            f"Case index must be between 0 and {len(test_file.testcases) - 1}"
        )
    case = test_file.testcases[case_index]
    if (
        test_file.include != ARITHMETIC_URN
        or case.func_name != "abs"
        or len(case.args) != 1
        or case.options
        or not isinstance(case.args[0], CaseLiteral)
        or not isinstance(case.result, CaseLiteral)
        or case.args[0].get_base_type() not in NUMERIC_TYPES
        or case.result.type != case.args[0].type
    ):
        raise ValueError(
            "This example supports only numeric abs cases with matching input/output "
            "types, literal results, and no function options"
        )
    return ScalarTestConverter().convert(case, f"{source.name}[{case_index}]", version)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path, default=Path("tests/cases/arithmetic/abs.test")
    )
    parser.add_argument("--case-index", type=int, default=0)
    parser.add_argument(
        "--output-prefix", type=Path, default=Path("gen/conformance/abs")
    )
    arguments = parser.parse_args()
    try:
        test = convert_abs_case(
            arguments.source, arguments.case_index, checkout_version()
        )
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    write_test(test, arguments.output_prefix)


if __name__ == "__main__":
    main()
