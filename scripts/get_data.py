"""Download the research data of Paper 001 from Zenodo, check it, and unpack it into release/.

Usage (from the repository root; standard library only; Linux, macOS and Windows):
    python scripts/get_data.py                  # download the published archive from Zenodo
    python scripts/get_data.py --zip PATH       # use an archive you downloaded yourself
    python scripts/get_data.py --url URL        # download from a mirror

The download is free: no account, API key or inference. The archive is unpacked only if its SHA-256
equals ARCHIVE_SHA256, the checksum of the published archive; the validator then checks every file
inside it against the archive's own checksums.sha256. Afterwards:
    python scripts/validate_research_data.py
    python scripts/reproduce_results.py
"""
import argparse
import hashlib
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

# Set when the dataset is published (docs/REPRODUCIBILITY.md, "Making a release").
ZENODO_RECORD = ""   # the number at the end of the record's URL and DOI (10.5281/zenodo.<number>)
ARCHIVE_SHA256 = ""  # SHA-256 of AlignmentStack_Paper_001_Data_v1.0.zip as published

NAME = "AlignmentStack_Paper_001_Data_v1.0"
ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "release"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download(url: str, target: Path) -> None:
    print(f"downloading {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "AlignmentStack-Paper-001-get-data"})
    with urllib.request.urlopen(request, timeout=60) as response, open(target, "wb") as out:
        total, done = int(response.headers.get("Content-Length") or 0), 0
        for block in iter(lambda: response.read(1 << 20), b""):
            out.write(block)
            done += len(block)
            if total:
                print(f"\r  {done / 1e6:.1f} of {total / 1e6:.1f} MB", end="", flush=True)
    print()


def unpack(archive: Path) -> None:
    with zipfile.ZipFile(archive) as z:
        for name in z.namelist():  # nothing outside release/<NAME>/
            parts = Path(name).parts
            if not name.startswith(NAME + "/") or ".." in parts or Path(name).is_absolute():
                sys.exit(f"STOPPED: unexpected path in the archive: {name}")
        bad = z.testzip()
        if bad:
            sys.exit(f"STOPPED: {bad} is damaged in the archive: download it again")
        z.extractall(RELEASE)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--zip", type=Path, help="an archive you downloaded yourself")
    source.add_argument("--url", help="download from this URL instead of Zenodo")
    args = parser.parse_args()

    folder = RELEASE / NAME
    if folder.exists():
        sys.exit(f"{folder} exists already. Use it, or delete it to unpack again.")
    RELEASE.mkdir(exist_ok=True)

    with tempfile.TemporaryDirectory(dir=RELEASE) as tmp:
        archive = args.zip
        if archive is None:
            url = args.url or (ZENODO_RECORD and
                               f"https://zenodo.org/records/{ZENODO_RECORD}/files/{NAME}.zip?download=1")
            if not url:
                sys.exit("The Zenodo record is not set in this version of the code: download "
                         f"{NAME}.zip from the dataset's Zenodo record (DOI in README.md) and run\n"
                         f"    python scripts/get_data.py --zip {NAME}.zip")
            archive = Path(tmp) / f"{NAME}.zip"
            download(url, archive)
        got = sha256(archive)
        if ARCHIVE_SHA256 and got != ARCHIVE_SHA256:
            sys.exit(f"STOPPED: the archive's SHA-256 is {got}, not the published {ARCHIVE_SHA256}.\n"
                     "The download is incomplete or not the published archive: download it again.")
        print(f"SHA-256 {got}" + (" (the published archive)" if ARCHIVE_SHA256 else
                                  " (no published checksum in this version of the code: compare it with "
                                  "the Zenodo record)"))
        unpack(archive)
        if args.zip is None:  # keep the downloaded archive next to the data
            kept = RELEASE / f"{NAME}.zip"
            kept.unlink(missing_ok=True)
            shutil.move(str(archive), kept)
    print(f"unpacked into {folder}\nnext:\n    python scripts/validate_research_data.py\n"
          "    python scripts/reproduce_results.py")


if __name__ == "__main__":
    main()
