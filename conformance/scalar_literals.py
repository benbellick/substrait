# SPDX-License-Identifier: Apache-2.0
"""Encode the concrete types and literals used by scalar .test cases."""

from datetime import date, datetime, timezone
from decimal import Decimal
import re
from uuid import UUID

from substrait import algebra_pb2, type_pb2

from tests.parser.nodes import CaseLiteral


TYPE_FIELDS = {
    "boolean": "bool",
    "bool": "bool",
    "str": "string",
    "string": "string",
    "dec": "decimal",
    "decimal": "decimal",
    "iyear": "interval_year",
    "interval_year": "interval_year",
    "iday": "interval_day",
    "interval_day": "interval_day",
    "pt": "precision_time",
    "precision_time": "precision_time",
    "pts": "precision_timestamp",
    "precision_timestamp": "precision_timestamp",
    "ptstz": "precision_timestamp_tz",
    "precision_timestamp_tz": "precision_timestamp_tz",
    "fchar": "fixed_char",
    "fixedchar": "fixed_char",
    "vchar": "varchar",
    "varchar": "varchar",
}


def type_parts(type_name):
    """Split a concrete type into its name, nullability, and parameter strings."""
    text = re.sub(r"\s+", "", type_name)
    head, separator, tail = text.partition("<")
    parameters = []
    if separator:
        if not tail.endswith(">"):
            raise ValueError(f"Unclosed type parameters: {type_name}")
        depth = 0
        start = 0
        for index, character in enumerate(tail[:-1]):
            depth += (character == "<") - (character == ">")
            if character == "," and depth == 0:
                parameters.append(tail[start:index])
                start = index + 1
        parameters.append(tail[start:-1])
    name = head.rstrip("?")
    return TYPE_FIELDS.get(name.lower(), name.lower()), head.endswith("?"), parameters


def decimal_coefficient(value, scale):
    """Scale a decimal exactly, independently of Python's decimal context."""
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError(f"Non-finite decimal literal: {value}")
    sign, digits, exponent = number.as_tuple()
    coefficient = int("".join(map(str, digits))) * (-1 if sign else 1)
    shift = exponent + scale
    if shift >= 0:
        return coefficient * 10**shift
    quotient, remainder = divmod(coefficient, 10**-shift)
    if remainder:
        raise ValueError(f"Decimal {value} cannot be represented at scale {scale}")
    return quotient


def temporal_value(value, precision, has_timezone=False):
    """Encode timestamp/time values without floating-point timestamp arithmetic."""
    if "T" not in value:
        value = "1970-01-01T" + value
    instant = datetime.fromisoformat(value)
    epoch = datetime(1970, 1, 1)
    if has_timezone:
        instant = instant.astimezone(timezone.utc)
        epoch = epoch.replace(tzinfo=timezone.utc)
    delta = instant - epoch
    microseconds = (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds
    return decimal_coefficient(Decimal(microseconds).scaleb(-6), precision)


class LiteralEncoder:
    """Resolve user-defined types in a plan and encode scalar test literals."""

    def __init__(self, plan, extension_urn, type_definitions):
        self.plan = plan
        self.extension_urn = extension_urn
        self.type_definitions = type_definitions
        self.type_anchors = {}

    def type_anchor(self, name):
        if name not in self.type_definitions:
            raise ValueError(f"Unknown type {name} in {self.extension_urn}")
        if name not in self.type_anchors:
            anchor = len(self.type_anchors) + 1
            declaration = self.plan.extensions.add().extension_type
            declaration.extension_urn_reference = 1
            declaration.type_anchor = anchor
            declaration.name = name
            self.type_anchors[name] = anchor
        return self.type_anchors[name]

    def encode_type(self, type_name):
        name, nullable, parameters = type_parts(type_name)
        result = type_pb2.Type()
        if name.startswith("u!"):
            field = result.user_defined
            field.type_reference = self.type_anchor(name[2:])
        elif name in result.DESCRIPTOR.fields_by_name:
            field = getattr(result, name)
        else:
            raise ValueError(f"Unsupported concrete type: {type_name}")
        field.nullability = (
            type_pb2.Type.NULLABILITY_NULLABLE
            if nullable
            else type_pb2.Type.NULLABILITY_REQUIRED
        )
        if name == "decimal":
            field.precision, field.scale = map(int, parameters or ["38", "0"])
            if (
                not 1 <= field.precision <= 38
                or not 0 <= field.scale <= field.precision
            ):
                raise ValueError(f"Invalid decimal type: {type_name}")
        elif name in {
            "interval_day",
            "precision_time",
            "precision_timestamp",
            "precision_timestamp_tz",
        }:
            field.precision = int(parameters[0]) if parameters else 6
        elif name in {"fixed_char", "varchar"}:
            field.length = int(parameters[0])
        elif name == "list":
            field.type.CopyFrom(self.encode_type(parameters[0]))
        elif name == "struct":
            field.types.extend(self.encode_type(parameter) for parameter in parameters)
        elif name == "map":
            field.key.CopyFrom(self.encode_type(parameters[0]))
            field.value.CopyFrom(self.encode_type(parameters[1]))
        elif parameters:
            raise ValueError(f"Unexpected type parameters: {type_name}")
        return result

    def encode_literal(self, literal: CaseLiteral):
        return self.encode_value(literal.value, self.encode_type(literal.type))

    def encode_value(self, value, data_type):
        name = data_type.WhichOneof("kind")
        field = getattr(data_type, name)
        result = algebra_pb2.Expression.Literal()
        if value is None or (isinstance(value, str) and value.lower() == "null"):
            if field.nullability != type_pb2.Type.NULLABILITY_NULLABLE:
                raise ValueError("Null literal requires a nullable type")
            result.null.CopyFrom(data_type)
            return result
        result.nullable = field.nullability == type_pb2.Type.NULLABILITY_NULLABLE
        if name in {"i8", "i16", "i32", "i64"}:
            integer = int(value)
            bits = int(name[1:])
            if not -(2 ** (bits - 1)) <= integer < 2 ** (bits - 1):
                raise ValueError(f"Integer {value} is out of range for {name}")
            setattr(result, name, integer)
        elif name in {"fp32", "fp64"}:
            setattr(result, name, float(value))
        elif name == "bool":
            result.boolean = str(value).lower() == "true"
        elif name in {"string", "fixed_char", "varchar"}:
            text = value[1:-1].replace("''", "'")
            if name == "varchar":
                result.var_char.value = text
                result.var_char.length = field.length
            else:
                setattr(result, name, text)
        elif name == "uuid":
            result.uuid = UUID(str(value)).bytes
        elif name == "decimal":
            coefficient = decimal_coefficient(value, field.scale)
            if abs(coefficient) >= 10**field.precision:
                raise ValueError(f"Decimal {value} exceeds precision {field.precision}")
            result.decimal.value = coefficient.to_bytes(16, "little", signed=True)
            result.decimal.precision = field.precision
            result.decimal.scale = field.scale
        elif name == "date":
            result.date = (date.fromisoformat(value) - date(1970, 1, 1)).days
        elif name.startswith("precision_"):
            target = getattr(result, name)
            target.precision = field.precision
            target.value = temporal_value(value, field.precision, name.endswith("_tz"))
        elif name in {"interval_year", "interval_day"}:
            self.encode_interval(value, name, field, result)
        elif name == "list":
            if not value:
                result.empty_list.CopyFrom(field)
            else:
                result.list.values.extend(
                    self.encode_value(item, field.type) for item in value
                )
        elif name == "struct":
            if len(value) != len(field.types):
                raise ValueError("Struct literal field count does not match its type")
            result.struct.SetInParent()
            result.struct.fields.extend(
                self.encode_value(item, typ)
                for item, typ in zip(value, field.types, strict=True)
            )
        elif name == "user_defined":
            type_name = next(
                key
                for key, anchor in self.type_anchors.items()
                if anchor == field.type_reference
            )
            structure = self.type_definitions[type_name]["structure"]
            if not isinstance(structure, dict) or len(value) != len(structure):
                raise ValueError(f"Unsupported structure encoding for {type_name}")
            result.user_defined.type_reference = field.type_reference
            result.user_defined.struct.fields.extend(
                self.encode_value(item, self.encode_type(typ))
                for item, typ in zip(value, structure.values(), strict=True)
            )
        else:
            raise ValueError(f"Unsupported literal type: {name}")
        return result

    @staticmethod
    def encode_interval(value, name, data_type, result):
        if name == "interval_year":
            match = re.fullmatch(r"P(?:(-?\d+)Y)?(?:(-?\d+)M)?", value)
            if not match:
                raise ValueError(f"Unsupported year interval: {value}")
            years, months = (int(part or 0) for part in match.groups())
            result.interval_year_to_month.years = years
            result.interval_year_to_month.months = months
        else:
            match = re.fullmatch(
                r"P(?:(-?\d+)D)?(?:T(?:(-?\d+)H)?(?:(-?\d+)M)?(?:(-?\d+(?:\.\d+)?)S)?)?",
                value,
            )
            if not match:
                raise ValueError(f"Unsupported day interval: {value}")
            days, hours, minutes, seconds = match.groups()
            target = result.interval_day_to_second
            target.days = int(days or 0)
            fractional = Decimal(seconds or 0)
            whole = int(fractional)
            target.seconds = int(hours or 0) * 3600 + int(minutes or 0) * 60 + whole
            target.precision = data_type.precision
            target.subseconds = decimal_coefficient(
                fractional - whole, data_type.precision
            )
