"""Check the design tokens: generated files are current, and the data palettes pass the dataviz validator.

    python tools/check_tokens.py

Needs Node for the validator (tools/validate_palette.js, copied from the dataviz skill). Exit code 1 on any failure.
The series palette is checked as a categorical palette. 'Other' and 'no data' are neutral grays by design, so they are
excluded from the chroma check and only checked for contrast. The sequential ramp is checked as an ordinal ramp.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import build_tokens  # noqa: E402


def validate(label, hexes, *flags):
    cmd = ["node", str(ROOT / "tools" / "validate_palette.js"), ",".join(hexes), *flags]
    print(f"\n== {label} ==")
    r = subprocess.run(cmd, capture_output=True, text=True)
    print(r.stdout.strip() or r.stderr.strip())
    return r.returncode == 0


def main():
    raw, flat = build_tokens.load()
    vals = build_tokens.resolve(flat)
    ok = True

    stale = subprocess.run([sys.executable, str(ROOT / "tools" / "build_tokens.py"), "--check"]).returncode
    print("generated files:", "current" if stale == 0 else "OUT OF DATE")
    ok &= stale == 0

    series = [vals[f"color.data.series.{i}"] for i in (1, 2, 3, 4)]
    ramp = [vals[f"color.data.sequential.{i}"] for i in (1, 2, 3, 4)]
    ok &= validate("series (categorical, light, adjacent pairs)", series, "--mode", "light")
    ok &= validate("sequential ramp (ordinal)", ramp, "--ordinal")

    surface = vals["color.surface.paper"]
    for name in ("other", "nodata"):
        c = vals[f"color.data.{name}"]
        ratio = subprocess.run(
            ["node", "-e",
             f"import('{ROOT / 'tools' / 'validate_palette.js'}').then(m=>console.log(m.contrast('{c}','{surface}').toFixed(2)))"],
            capture_output=True, text=True).stdout.strip()
        print(f"\n{name} {c} on {surface}: contrast {ratio}:1 (decoration, so needs a legend entry or label, not 3:1)")

    print("\nRESULT:", "all checks pass" if ok else "FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
