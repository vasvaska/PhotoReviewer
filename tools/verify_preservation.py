"""Read-only check of the legacy source, reports, database and journal snapshot."""
import hashlib
import json
from pathlib import Path
import sys


def main():
    root = Path(__file__).resolve().parent.parent
    entries = json.loads((root / "reference/preservation-manifest.json").read_text(encoding="utf-8-sig"))
    result = {"verified": [], "changed": [], "unavailable": [], "not_hashed_at_baseline": []}
    for entry in entries:
        path = Path(entry["path"])
        if not entry.get("sha256"):
            result["not_hashed_at_baseline"].append(str(path))
            continue
        try:
            sha = hashlib.sha256()
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    sha.update(chunk)
            result["verified" if sha.hexdigest().casefold() == entry["sha256"].casefold() else "changed"].append(str(path))
        except OSError as exc:
            result["unavailable"].append({"path": str(path), "error": str(exc)})
    (root / "reference/preservation-verification.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({key: len(value) for key, value in result.items()}, indent=2))
    return int(bool(result["changed"] or result["unavailable"]))


if __name__ == "__main__":
    sys.exit(main())
