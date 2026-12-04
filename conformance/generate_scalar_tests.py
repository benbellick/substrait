# SPDX-License-Identifier: Apache-2.0
"""Generate conformance envelopes for the scalar .test corpus."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess

from google.protobuf import json_format
from substrait import plan_pb2

from conformance.scalar_tests import ScalarTestConverter, skip_reason
from tests.parser.case_file_parser import parse_one_file


def checkout_version():
    """Identify the specification checkout, including unreleased commits."""
    tag = subprocess.check_output(
        ["git", "describe", "--tags", "--abbrev=0"], text=True
    ).strip()
    major, minor, patch = map(int, tag.removeprefix("v").split("."))
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    return plan_pb2.Version(
        major_number=major, minor_number=minor, patch_number=patch, git_hash=commit
    )


def write_test(test, prefix):
    """Write binary and protobuf JSON representations of the same envelope."""
    prefix.parent.mkdir(parents=True, exist_ok=True)
    prefix.with_suffix(".binpb").write_bytes(test.SerializeToString(deterministic=True))
    prefix.with_suffix(".json").write_text(
        json_format.MessageToJson(test) + "\n", encoding="utf-8"
    )


def generate(source_dir, output_dir, version, extensions_dir=Path("extensions")):
    """Account for every scalar source case; unexpected conversion failures fail the run."""
    converter = ScalarTestConverter(extensions_dir)
    entries = []
    sources = []
    for source in sorted(source_dir.rglob("*.test")):
        content = source.read_bytes()
        if not content.startswith(b"### SUBSTRAIT_SCALAR_TEST:"):
            continue
        relative_source = source.relative_to(source_dir)
        sources.append(
            {
                "path": relative_source.as_posix(),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        )
        parsed = parse_one_file(str(source))
        for index, case in enumerate(parsed.testcases):
            name = f"{relative_source.as_posix()}[{index}]"
            entry = {
                "name": name,
                "source": relative_source.as_posix(),
                "case_index": index,
            }
            reason = skip_reason(case)
            if reason:
                entry.update(status="skipped", reason=reason)
            else:
                try:
                    test = converter.convert(case, name, version)
                    relative_prefix = (
                        Path("cases") / relative_source.with_suffix("") / f"{index:04d}"
                    )
                    write_test(test, output_dir / relative_prefix)
                    entry.update(
                        status="generated",
                        binary=relative_prefix.with_suffix(".binpb").as_posix(),
                        json=relative_prefix.with_suffix(".json").as_posix(),
                    )
                except ValueError as error:
                    entry.update(status="failed", reason=str(error))
            entries.append(entry)
    if not entries:
        raise ValueError(f"No scalar test cases found under {source_dir}")
    counts = dict(Counter(entry["status"] for entry in entries))
    manifest = {
        "spec_version": json_format.MessageToDict(version),
        "sources": sources,
        "counts": counts,
        "cases": entries,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=Path("tests/cases"))
    parser.add_argument(
        "--output-dir", type=Path, default=Path("gen/conformance/scalars")
    )
    parser.add_argument("--extensions-dir", type=Path, default=Path("extensions"))
    arguments = parser.parse_args()
    manifest = generate(
        arguments.source_dir,
        arguments.output_dir,
        checkout_version(),
        arguments.extensions_dir,
    )
    print(json.dumps(manifest["counts"], sort_keys=True))
    if manifest["counts"].get("failed"):
        parser.exit(
            1,
            f"Conversion failures are listed in {arguments.output_dir / 'manifest.json'}\n",
        )


if __name__ == "__main__":
    main()
