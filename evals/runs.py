"""Keeps the results of one experiment together with everything that could change them.

    evals/runs/<name>/manifest.json   what was run
    evals/runs/<name>/rows.jsonl      one line per finished check, only ever added to
"""

import hashlib
import json
import os
import platform
import subprocess
import time
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).parent.parent
FOLDER = Path(__file__).parent / "runs"
PACKAGES = ("langchain", "langgraph", "langchain-google-genai", "langchain-mcp-adapters", "mcp")


class Incompatible(Exception):
    pass


def digest(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def dataset_info(samples, seed: int) -> dict:
    """The hash covers the text and the known answers, so changing either makes a new dataset."""
    return {"seed": seed, "invoices": len(samples), "hash": digest([asdict(s) for s in samples])}


def code_hash() -> str:
    """Everything that can change a decision. Files that only write reports are left out."""
    files = sorted((ROOT / "ledgercrew").rglob("*.py"))
    files += [ROOT / "evals" / f"{n}.py" for n in ("compare", "faults", "invoices", "rules_only")]
    return digest([[str(f.relative_to(ROOT)), f.read_text(encoding="utf-8")] for f in files])


def revision() -> str:
    """The commit, for people. code_hash decides whether two runs fit together."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    try:
        return git("rev-parse", "HEAD") + (" + local changes" if git("status", "--short") else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def fingerprint(samples, seed: int, model: str, prompts: dict, settings: dict) -> dict:
    return {
        "dataset": dataset_info(samples, seed),
        "model": model,
        "prompts": {name: digest(text) for name, text in prompts.items()},
        "settings": settings,
        "code": code_hash(),
        "packages": {p: version(p) for p in PACKAGES},
    }


def differences(old, new, path="") -> list[str]:
    if isinstance(old, dict) and isinstance(new, dict):
        return [d for k in sorted(old.keys() | new.keys())
                for d in differences(old.get(k), new.get(k), f"{path}.{k}".lstrip("."))]
    return [] if old == new else [f"{path}: {old} before, {new} now"]


def key(row: dict) -> tuple:
    return row["system"], row["invoice"], row.get("trial", 1)


def read_rows(file: Path) -> list[dict]:
    """A stop in the middle of writing can leave half a line at the end. It is dropped."""
    if not file.exists():
        return []
    *whole, rest = file.read_text(encoding="utf-8").split("\n")
    if rest:
        temporary = file.with_suffix(".tmp")
        temporary.write_text("".join(f"{line}\n" for line in whole), encoding="utf-8")
        temporary.replace(file)
    return [json.loads(line) for line in whole if line]


def latest(rows: list[dict]) -> list[dict]:
    """A check that failed and was tried again counts once, with its last result."""
    return list({key(r): r for r in rows}.values())


class Run:
    def __init__(self, name: str, folder: Path | None = None):
        if not name or name.startswith(".") or any(c in name for c in "/\\:"):
            raise ValueError("A run name cannot start with a dot or contain / \\ :")
        self.folder = (folder or FOLDER) / name
        self.manifest = {}
        self.rows: list[dict] = []

    def open(self, wanted: dict, systems: list[str], invoices: list[str], trials: int) -> None:
        file = self.folder / "manifest.json"
        if file.exists():
            self.manifest = json.loads(file.read_text(encoding="utf-8"))
            found = differences(self.manifest["fingerprint"], wanted)
            if found:
                raise Incompatible("\n".join(found))
            self.rows = read_rows(self.folder / "rows.jsonl")
        else:
            if (self.folder / "rows.jsonl").exists():
                raise Incompatible("there are results, but no manifest says what made them")
            self.manifest = {
                "format": 1, "fingerprint": wanted, "revision": revision(),
                "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs, "
                           f"Python {platform.python_version()}",
                "planned": {"systems": [], "invoices": [], "trials": 1}, "stops": [],
            }
        # A small pilot can grow into the full run.
        plan = self.manifest["planned"]
        plan["systems"] += [s for s in systems if s not in plan["systems"]]
        plan["invoices"] += [i for i in invoices if i not in plan["invoices"]]
        plan["trials"] = max(plan["trials"], trials)
        self._write()

    def _write(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.folder / "manifest.tmp"
        temporary.write_text(json.dumps(self.manifest, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.folder / "manifest.json")

    def add(self, row: dict) -> None:
        self.rows.append(row)
        with (self.folder / "rows.jsonl").open("a", encoding="utf-8") as out:
            out.write(json.dumps(row) + "\n")
            out.flush()
            os.fsync(out.fileno())

    def stopped(self, reason: str) -> None:
        self.manifest["stops"].append(
            {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "reason": reason[:500]})
        self._write()

    def done(self, trial: int, again: bool = False) -> set:
        """Checks that need no new try. With `again`, failed ones are tried once more."""
        return {(r["system"], r["invoice"]) for r in latest(self.rows)
                if r["trial"] == trial and (r["status"] == "completed" or not again)}
