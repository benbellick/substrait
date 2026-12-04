# Conformance test format prototype

This directory contains an experimental test envelope that imports the core
Substrait protobuf messages. It is separate from the core module in `proto/`.
The default core build and generation commands do not include it.

Each test contains a `plan` and exactly one `expectation`. Both must be present.
Protobuf permits missing fields, so consumers must validate these requirements.
Except for invalid-plan tests, the plan must be valid and contain exactly one
root relation. Input data can be embedded using virtual tables. Expectations
resolve extension and type alias references in the input plan's scope.

## Expectations

| Expectation | Required behavior |
| --- | --- |
| `output_schema` | Check the root's output field names, types, and nullability without executing rows. |
| `output_data` | Evaluate the plan and check both its output schema and result rows. |
| `invalid_plan` | Reject the plan because it violates the Substrait specification. |
| `evaluation_error` | Detect an evaluation error under the valid plan's requested semantics. |

An `output_data` expectation must contain a schema and an explicit row comparison
mode. Rows use Substrait struct literals and must conform to the schema. An empty
row list expects zero results. It is distinct from a schema-only expectation.

- `ROW_COMPARISON_UNORDERED` compares multisets. Duplicate counts must match.
- `ROW_COMPARISON_ORDERED` compares row sequences. The plan must guarantee the
  expected order, including any tie-breaking needed to make it deterministic.

Values are compared semantically without type coercion or numeric tolerance.
Nulls match nulls, NaNs match NaNs, and positive and negative floating-point zero
compare equal. Schema checks still require matching types and nullability.

An unsupported feature cannot satisfy either error expectation. Consumers that
cannot check an expectation must report it as unsupported or skipped, rather
than passed. Invalid-plan tests require rejection for a specification violation.
Evaluation-error tests require a failure caused by the requested evaluation
semantics, such as integer overflow with error behavior enabled. Early detection
during planning or constant folding is allowed. Invalid plans and resource
failures cannot satisfy an evaluation-error expectation. Neither error expectation
requires a particular diagnostic message or error code.

External datasets, approximate comparisons, and additional assertion kinds remain
future work. The inline data representation is a starting point; support for
larger external datasets remains an open design question.

## Local development

Run these commands from the repository root.

Build and lint the test schema against the core schemas in this checkout:

```sh
pixi run buf build --config conformance/buf.yaml --path conformance/proto/substrait/test
pixi run buf lint --config conformance/buf.yaml --path conformance/proto/substrait/test
```

Generate the core bindings, then generate only the Python test bindings:

```sh
pixi run generate-protobuf
pixi run buf generate --config conformance/buf.yaml --template conformance/buf.gen.yaml \
  --path conformance/proto/substrait/test
```

The explicit configuration defines two local Buf modules. Core schemas are
available to resolve imports, but the path filter limits generation to the test
schema. The generated test bindings import the existing core bindings under
`gen/proto/python/substrait/`. Generated files are ignored by Git.

The prototype generates Python bindings only. Publishing bindings and mapping
imports to existing packages in other languages remain future work.

## Converting an existing function test

`examples/convert_abs.py` shows how to translate an existing `.test` case using
the repository's ANTLR parser. Its read/project plan follows the approach used by
`substrait-conformance`. It does not depend on that project or execute the plan.

After generating the bindings above, generate the ANTLR parser and run the
example from the repository root:

```sh
pixi run generate-antlr
PYTHONPATH=gen/proto/python:. pixi run -e dev python -m conformance.examples.convert_abs
```

The example reads case 0 from `tests/cases/arithmetic/abs.test`, which expects
`abs(25::i8) = 25::i8`. It writes the full test envelope to
`gen/conformance/abs.binpb` and `gen/conformance/abs.json`. The JSON file uses the
standard protobuf JSON mapping and is a readable version of the same envelope.
Neither artifact is committed.

The generated plan reads one dummy row, projects `abs:i8(25)`, and emits only the
computed result. Project expressions append columns to the input, so the output
mapping selects column 1 to exclude the dummy column. The `output_data`
expectation contains one required `i8` column named `result` and one row with the
value 25. An engine can execute the envelope's `plan` and compare its result with
`output_data` without parsing the original `.test` file.

Use `--case-index` to select another case and `--output-prefix` to change the
artifact paths. This example supports only numeric `abs` cases with matching
input/output types and literal results, including typed nulls. It rejects
function options, error expectations, and undefined results. It is a narrow
translation example rather than a general function-test compiler.

The `.test` header's `v1.0` identifies the authoring format. The generated plan
instead uses the checkout's most recent release tag and current Git commit.
Uncommitted core schema changes cannot be identified by that commit hash.

Run the example checks explicitly after generating the bindings and parsers:

```sh
pixi run -e dev python -m pytest conformance/examples/check_abs.py
```

These checks verify the translation and both serialized artifacts. They do not
execute the plan. The checks have an opt-in filename so the default test suite
does not require conformance bindings.

## Generating the scalar corpus

After generating bindings and parsers, run the batch converter:

```sh
PYTHONPATH=gen/proto/python:. pixi run -e dev python -m conformance.generate_scalar_tests
```

The converter scans scalar `.test` files under `tests/cases/`. It writes binary
and protobuf JSON envelopes under `gen/conformance/scalars/cases/`, preserving
source subdirectories. It also writes `gen/conformance/scalars/manifest.json`.
The manifest records the specification version, source file hashes, and the
status of every scalar case. Consumers should use its generated-case entries as
the artifact inventory. Files left by an earlier run are not part of that
inventory unless the current manifest lists them.

Lambda/function arguments and undefined results are explicitly skipped. Other
conversion failures are recorded as `failed` and cause a nonzero exit status.
A run with failures is incomplete and must not be published as a release corpus.
Some existing cases use options absent from the current extension definitions;
these remain failures until the source cases are reconciled or further skips
are agreed upon. The generator does not rewrite their meaning.

The shared converter uses the existing extension registry to select function
signatures, including generic and variadic implementations. It preserves explicit
function options and positional enum arguments. Expected values supply the output
types for successful cases. For error cases, the current corpus has concrete
return types available from the matched extension declaration. Symbolic return
type derivation for future error cases is not implemented and fails explicitly.

Literal conversion covers the current numeric, decimal, string, boolean, UUID,
datetime, interval, list, and unsigned user-defined values. Bare `dec` uses
`decimal<38,0>`, following the existing substrait-go test parser convention. Bare
`iday` uses precision 6. These authoring conventions are resolved before writing
the plan; consumers receive concrete types. Decimal values are encoded exactly
as signed, little-endian, 16-byte integers. Regex backslashes are preserved.

The standalone `abs` example uses the same converter while retaining its narrow
input restrictions. Run both sets of checks with:

```sh
pixi run -e dev python -m pytest conformance/check_scalar_tests.py conformance/examples/check_abs.py
```

Generation and these checks do not execute plans against an engine or provide an
independent implementation of return-type derivation.
