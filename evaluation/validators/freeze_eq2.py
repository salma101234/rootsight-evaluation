"""Verify selected EQ2 inputs and capture the installed implementation.

Run from the RootSight project root:
    python -m evaluation.validators.freeze_eq2
"""

import argparse
import hashlib
import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    script_dir = Path(__file__).resolve().parent
    project_root = script_dir.parent.parent
    parser.add_argument("manifest", nargs="?", type=Path,
                        default=script_dir / "eq2-case-manifest.json")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    errors = []
    checked = 0
    for case in manifest["cases"]:
        for info in case["inputs"].values():
            path = project_root / info["project_path"]
            if not path.is_file():
                errors.append(f"Missing input: {path}")
            elif sha256(path) != info["sha256"]:
                errors.append(f"Input SHA256 differs from the manifest: {path}")
            else:
                checked += 1

    versions = {}
    for filename, reference in manifest["workspace_reference_code"].items():
        path = project_root / filename
        if not path.is_file():
            errors.append(f"Missing implementation file: {path}")
            continue
        digest = sha256(path)
        expected = reference["sha256"]
        versions[filename] = {
            "sha256": digest,
            "matches_workspace_reference": None if expected is None else digest == expected,
        }
        if expected is not None and digest != expected:
            errors.append(f"Implementation SHA256 differs from the manifest: {filename}")

    manifest["local_freeze"] = {
        "recorded_utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "source_manifest_sha256": sha256(args.manifest),
        "input_files_verified": checked,
        "installed_code": versions,
        "errors": errors,
        "status": "PASS" if not errors else "FAIL",
    }
    output_dir = project_root / "evaluation" / "evaluation-results" / "eq2" / "freeze"
    output_dir.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", prefix="eq2-local-freeze-",
        suffix=".json", dir=output_dir, delete=False,
    ) as out:
        json.dump(manifest, out, indent=2)
        out.write("\n")
        print(f"Freeze record: {out.name}")
    print(f"Verified inputs: {checked}")
    for message in errors:
        print(message)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
