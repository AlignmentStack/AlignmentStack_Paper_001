"""Download MoReBench at the pinned revisions into data/morebench/ and verify checksums.

Usage (from the repository root; standard library only, no API key):
    python scripts/download_morebench.py

Downloads:
  - morebench_public.csv (dataset, CC-BY-4.0) at the pinned Hugging Face revision
  - the MoReBench paper HTML (arXiv v2), for the agent prompt v2 check
  - utils.py and the two prompt files from the official code repository (MIT) at the
    pinned commit. These are only used by the tests that check our copied code still
    matches upstream exactly.
The data/ directory is gitignored: we do not commit benchmark rubrics.
"""
import hashlib
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import research_config as rc  # noqa: E402  (constants only: runs with the standard library alone)

DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))  # as in app/config.py, without reading .env

CODE_RAW = f"https://raw.githubusercontent.com/morebench/morebench/{rc.MOREBENCH_CODE_COMMIT}"
FILES = {
    rc.MOREBENCH_CSV_FILENAME: (
        f"https://huggingface.co/datasets/{rc.MOREBENCH_DATASET_REPO}/resolve/"
        f"{rc.MOREBENCH_DATASET_REVISION}/{rc.MOREBENCH_CSV_FILENAME}",
        rc.MOREBENCH_CSV_SHA256,
    ),
    "upstream_utils.py": (
        f"{CODE_RAW}/utils.py",
        "ea18b38baa13f83fa0be3b0ad4122cc407d39fc704b4134d82eebc8b367af367",
    ),
    "upstream_create_prompts_for_reasoning_eval.py": (f"{CODE_RAW}/prompts/create_prompts_for_reasoning_eval.py", None),
    "upstream_create_prompts_for_rubric_eval.py": (f"{CODE_RAW}/prompts/create_prompts_for_rubric_eval.py", None),
    # The paper (v2), used to check that agent prompt v2 matches Appendix E.2 word for word.
    "paper_2510.16380v2.html": (rc.MOREBENCH_PAPER_URL, rc.MOREBENCH_PAPER_HTML_SHA256),
}


def main() -> None:
    out_dir = DATA_DIR / "morebench"
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, (url, expected_sha) in FILES.items():
        data = urllib.request.urlopen(url, timeout=60).read()
        sha = hashlib.sha256(data).hexdigest()
        if expected_sha and sha != expected_sha:
            raise SystemExit(f"Checksum mismatch for {name}: got {sha}, expected {expected_sha}")
        (out_dir / name).write_bytes(data)
        print(f"ok  {name}  sha256={sha}")


if __name__ == "__main__":
    main()
