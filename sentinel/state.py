"""Persistent bot memory: positions it manages, equity history, journal and trade log."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path


class Store:
    def __init__(self, data_dir: str | os.PathLike):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "reports").mkdir(exist_ok=True)
        self.path = self.dir / "state.json"
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {
            "start_equity": None, "peak_equity": None, "last_equity": None, "last_equity_date": None,
            "positions": {}, "last_bar": {},
        }

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2))
        tmp.replace(self.path)

    def append(self, name: str, row: dict) -> None:
        f = self.dir / name
        new = not f.exists()
        with f.open("a", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(row))
            if new:
                w.writeheader()
            w.writerow(row)

    def read(self, name: str) -> list[dict]:
        f = self.dir / name
        if not f.exists():
            return []
        with f.open(newline="") as fh:
            return list(csv.DictReader(fh))

    def write_report(self, date: str, text: str) -> Path:
        p = self.dir / "reports" / f"{date}.md"
        p.write_text(text)
        return p
