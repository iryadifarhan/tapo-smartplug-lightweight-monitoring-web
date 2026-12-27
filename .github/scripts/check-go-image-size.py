"""Check the installed candidate size from the Docker image tree output."""

import re
import sys
from decimal import Decimal
from pathlib import Path

image, path = sys.argv[1:]
plain = re.sub(r"\x1b\[[0-9;]*m", "", Path(path).read_text(encoding="utf-8"))
matches = [
    row for line in plain.splitlines()
    if len(row := line.split()) >= 4
    and (
        row[0] == image
        or (row[0].endswith("…") and image.startswith(row[0][:-1]))
    )
    and re.fullmatch(r"[0-9a-f]{12,64}", row[1])
]
if len(matches) != 1:
    raise SystemExit("Docker image tree did not report both sizes for the candidate")

row = matches[0]
size = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([kKMG]?B)", row[2])
if not size:
    raise SystemExit(f"Unrecognized Docker disk usage: {row[2]}")
value, unit = size.groups()
scale = {"B": 1, "KB": 1000, "MB": 1_000_000, "GB": 1_000_000_000}
if Decimal(value) * scale[unit.upper()] >= 80_000_000:
    raise SystemExit(f"Candidate exceeds the 80 MB disk target: {row[2]}")
print(f"Candidate disk usage {row[2]}, content size {row[3]}")
