# Conformance test format

This directory defines an opt-in protobuf envelope for Substrait conformance
tests. It imports the core protos from `proto/` without affecting the default
core build or code generation.

Each `TestCase` contains a `plan` and one `expectation`. Consumers must reject
cases where either field is missing. Except for invalid-plan tests, the plan
must be valid and have one root relation.

| Expectation | Required behavior |
| --- | --- |
| `output_schema` | Match root output field names, types, and nullability without executing rows. |
| `output_data` | Evaluate the plan and match both output schema and result rows. |
| `invalid_plan` | Reject the plan for violating the Substrait specification. |
| `evaluation_error` | Fail evaluation under the valid plan's requested semantics. |

`output_data` compares rows as an unordered multiset, preserving duplicate
counts. An empty row list expects zero results. Values are compared semantically
without coercion or tolerance, with nulls matching nulls, NaNs matching NaNs,
and `-0.0` matching `+0.0`.

Unsupported features cannot satisfy `invalid_plan` or `evaluation_error`.
Consumers that cannot evaluate a case must report it as unsupported or skipped.
Early detection of evaluation errors during planning or constant folding is
allowed. External datasets and ordered row comparisons remain future work.

## Build and generate

Run these commands from the repository root:

```sh
pixi run lint-conformance-protobuf
pixi run check-conformance-protobuf
pixi run generate-protobuf
pixi run generate-conformance-protobuf
```

Generated Python bindings are written under `gen/proto/python/` and ignored by
Git.
