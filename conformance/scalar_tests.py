# SPDX-License-Identifier: Apache-2.0
"""Translate parsed scalar function cases into conformance test envelopes."""

from pathlib import Path

from substrait import plan_pb2, type_pb2
from substrait.test import test_case_pb2

from conformance.scalar_literals import LiteralEncoder
from tests.coverage.extensions import Extension, declared_type
from tests.helpers import find_extension_files, iter_function_impls, load_extension
from tests.parser.nodes import CaseLiteral, SubstraitError


def skip_reason(case):
    """Return a reason only for the explicitly deferred source case kinds."""
    if isinstance(case.result, SubstraitError) and case.result.error == "undefined":
        return "undefined result"
    for argument in case.args:
        if isinstance(argument, CaseLiteral) and argument.get_base_type() == "func":
            return "lambda/function argument"
    return None


def implementation_arguments(implementation):
    return tuple(
        Extension.get_short_type(argument["value"]) if "value" in argument else "enum"
        for argument in implementation.get("args", [])
    )


class ScalarTestConverter:
    """Resolve source functions against the checked-in extension definitions."""

    def __init__(self, extensions_dir=Path("extensions")):
        self.registry = Extension.read_substrait_extensions(str(extensions_dir))
        self.implementations = {}
        self.type_definitions = {}
        for path in find_extension_files(extensions_dir):
            extension = load_extension(path)
            urn = extension["urn"]
            self.type_definitions[urn] = {
                definition["name"]: definition
                for definition in extension.get("types", [])
            }
            for function, implementation in iter_function_impls(
                extension, sections=("scalar_functions",)
            ):
                key = (urn, function["name"], implementation_arguments(implementation))
                self.implementations[key] = implementation

    def convert(self, case, name, version):
        """Build a plan plus output-data or evaluation-error expectation."""
        reason = skip_reason(case)
        if reason:
            raise ValueError(f"Deferred case: {reason}")
        if not all(isinstance(argument, CaseLiteral) for argument in case.args):
            raise ValueError("Nested function arguments are not supported")
        variant = self.registry.get_function(
            case.func_name, case.base_uri, case.get_arg_types(), case.get_return_type()
        )
        if variant is None:
            raise ValueError(f"No scalar implementation matches {case.get_signature()}")
        implementation = self.implementations[
            (case.base_uri, case.func_name, tuple(variant.args))
        ]

        test = test_case_pb2.TestCase(name=name)
        plan = test.plan
        plan.version.CopyFrom(version)
        plan.execution_behavior.variable_eval_mode = (
            plan_pb2.ExecutionBehavior.VARIABLE_EVALUATION_MODE_PER_PLAN
        )
        plan.extension_urns.add(extension_urn_anchor=1, urn=case.base_uri)
        encoder = LiteralEncoder(
            plan, case.base_uri, self.type_definitions[case.base_uri]
        )
        declaration = plan.extensions.add().extension_function
        declaration.extension_urn_reference = 1
        declaration.function_anchor = 1
        signature_types = [
            "any"
            if argument.startswith("any")
            else "req"
            if argument == "enum"
            else argument
            for argument in variant.args
        ]
        declaration.name = f"{case.func_name}:{'_'.join(signature_types)}"

        root = plan.relations.add().root
        root.names.append("result")
        project = root.input.project
        project.common.emit.output_mapping.append(1)
        read = project.input.read
        read.common.direct.SetInParent()
        read.base_schema.names.append("dummy")
        read.base_schema.struct.nullability = type_pb2.Type.NULLABILITY_REQUIRED
        read.base_schema.struct.types.add().i32.nullability = (
            type_pb2.Type.NULLABILITY_REQUIRED
        )
        read.virtual_table.expressions.add().fields.add().literal.i32 = 0
        function = project.expressions.add().scalar_function
        function.function_reference = declaration.function_anchor
        for argument in case.args:
            target = function.arguments.add()
            if argument.type == "enum":
                target.enum = argument.value
            else:
                target.value.literal.CopyFrom(encoder.encode_literal(argument))
        for option, preference in sorted(case.options.items()):
            definition = implementation.get("options", {}).get(option)
            if definition is None or preference not in definition["values"]:
                raise ValueError(
                    f"Unknown option {option}:{preference} for {declaration.name}"
                )
            function.options.add(name=option, preference=[preference])

        if isinstance(case.result, SubstraitError):
            if case.result.error != "error":
                raise ValueError(f"Unsupported error expectation: {case.result.error}")
            result_type = declared_type(implementation["return"])
            if implementation.get("nullability", "MIRROR") == "MIRROR" and any(
                argument.is_nullable()
                for argument in case.args
                if argument.type != "enum"
            ):
                head, separator, parameters = result_type.partition("<")
                result_type = head + "?" + (separator + parameters if separator else "")
            function.output_type.CopyFrom(encoder.encode_type(result_type))
            test.evaluation_error.SetInParent()
        elif isinstance(case.result, CaseLiteral):
            function.output_type.CopyFrom(encoder.encode_type(case.result.type))
            output = test.output_data
            output.schema.names.append("result")
            output.schema.struct.nullability = type_pb2.Type.NULLABILITY_REQUIRED
            output.schema.struct.types.add().CopyFrom(function.output_type)
            output.rows.add().fields.add().CopyFrom(encoder.encode_literal(case.result))
            output.row_comparison = test_case_pb2.OutputData.ROW_COMPARISON_UNORDERED
        else:
            raise ValueError(f"Unsupported result: {case.result}")
        return test
