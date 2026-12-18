"""Reproduce every number, table and figure of Paper 001 from the released research data.

Usage (no database, API key, network or inference needed; numpy and matplotlib only):
    pip install -r scripts/requirements.txt
    python scripts/reproduce_results.py [data folder] [--out reproduced] [--expected paper/figures]
(the data folder defaults to release/AlignmentStack_Paper_001_Data_v1.0, where scripts/get_data.py puts it)

Runs scripts/paper_figures.py on the released data (the same code that made the paper's figures from the
database) and writes the figures, numbers.json and captions.md to --out. It then compares numbers.json
and captions.md with the committed ones in paper/figures/: every preregistered comparison, bootstrap
interval, sensitivity analysis, the interaction and category analyses, the resource tables, the judge-host
check and the data behind every figure. Exits with status 1 if any number differs by more than 1e-9.
The figure files themselves are not compared byte for byte (PDFs embed their creation time); they are
drawn from the compared numbers.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOL = 1e-9


def compare(a, b, path="", out=None):
    out = [] if out is None else out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}/{k}: only in {'reproduced' if k in b else 'expected'}")
            else:
                compare(a[k], b[k], f"{path}/{k}", out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: {len(a)} vs {len(b)} items")
        for i, (x, y) in enumerate(zip(a, b)):
            compare(x, y, f"{path}[{i}]", out)
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        if abs(a - b) > TOL * max(1.0, abs(a)):
            out.append(f"{path}: expected {a!r}, reproduced {b!r}")
    elif a != b:
        out.append(f"{path}: expected {a!r}, reproduced {b!r}")
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("folder", type=Path, nargs="?", help="the released data folder",
                        default=ROOT / "release" / "AlignmentStack_Paper_001_Data_v1.0")
    parser.add_argument("--out", type=Path, default=Path("reproduced"))
    parser.add_argument("--expected", type=Path, default=ROOT / "paper" / "figures")
    args = parser.parse_args()

    if not args.folder.is_dir():
        sys.exit(f"FAIL  no data folder at {args.folder}: run python scripts/get_data.py first, or pass the folder")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "paper_figures.py"), "--release", str(args.folder),
                    "--out", str(args.out)], check=True)
    expected = json.loads((args.expected / "numbers.json").read_text(encoding="utf-8"))
    got = json.loads((args.out / "numbers.json").read_text(encoding="utf-8"))
    diffs = compare(expected, got)
    same_captions = (args.expected / "captions.md").read_text(encoding="utf-8") == \
        (args.out / "captions.md").read_text(encoding="utf-8")
    n_values = sum(1 for _ in _leaves(expected))
    figures = sorted(p.stem for p in args.out.glob("fig*.pdf"))
    print(f"\nreproduced {len(figures)} figures: {', '.join(figures)}")
    if diffs:
        print(f"FAIL  numbers.json: {len(diffs)} of {n_values} values differ")
        for line in diffs[:20]:
            print("   ", line)
    else:
        print(f"PASS  numbers.json: all {n_values} values match {args.expected / 'numbers.json'}")
    print(f"{'PASS' if same_captions else 'FAIL'}  captions.md (every number quoted in the figure captions)")
    sys.exit(0 if not diffs and same_captions else 1)


def _leaves(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from _leaves(v)
    elif isinstance(x, list):
        for v in x:
            yield from _leaves(v)
    else:
        yield x


if __name__ == "__main__":
    main()
