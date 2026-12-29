"""Fails when something that shouldn't be public is in the repo: a real-looking VIN, an email address, a private address or a key."""
import re
import subprocess
import sys

import fakes
import vin as V

OK_VINS = {fakes.GOOD, fakes.PLAIN, fakes.LATE, fakes.EARLY, fakes.SUV, fakes.THREE, "1HGCM82633A004352"}  # the last is a widely used sample
RULES = [("email address", re.compile(r"[\w.+-]+@(?!example\.com)[\w-]+\.[a-z]{2,}", re.I)), ("private address", re.compile(r"\b(?:10\.\d+|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b")),
         ("key", re.compile(r"-{5}BEGIN|gh[pousr]_\w{20}|github_pat_\w{10}|AKIA[A-Z0-9]{12}|\bBasic [A-Za-z0-9+/=]{48,}"))]
bad = []
for name in subprocess.check_output(["git", "ls-files"], text=True, cwd=fakes.Path(__file__).parent.parent).split("\n"):
    if not name or name.endswith("towns.tsv"):
        continue
    text = (fakes.Path(__file__).parent.parent / name).read_text(encoding="utf-8")
    for n, line in enumerate(text.split("\n"), 1):
        for m in re.finditer(r"(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])", line):
            if m[0] not in OK_VINS:
                try:
                    V.decode(m[0])
                    bad.append(f"{name}:{n}: a real-looking VIN")
                except V.BadVin:
                    pass
        bad += [f"{name}:{n}: {what}" for what, rx in RULES if rx.search(line)]
if not re.fullmatch(r"\d+\.\d+\.\d+\s*", (fakes.Path(__file__).parent.parent / "app/VERSION").read_text()):
    bad.append("app/VERSION: not a version number")
print("\n".join(bad) or "Nothing private found.")
sys.exit(bool(bad))
