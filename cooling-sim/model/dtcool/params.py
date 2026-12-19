"""Site file loader: every number with its source and grade, and null refuses.

The discipline is liquid-twin's (`liquid-twin/loop/dtloop/params.py`):

- A numeric value in a site file is a leaf ``{"v": 37, "source": "...", "grade": "H"}``.
  A bare number is refused, except at the paths in ``BARE_NUMERIC_ALLOWED``.
- ``"v": null`` means not known. The file still loads (an unused unknown does not
  stop a run), but asking for the value raises ``PendingReference`` naming the
  leaf's ``pending`` note. A null without a ``pending`` note is a schema error.
- ``--set path=value`` overrides are graded L and marked ``override``.
- Physical constants the engine uses without reading the site file are listed
  once, in ``CONSTANTS``, each with its own source.

Paths name loops by id: ``loops.HT.units.rated_kw``. In ``--set`` the leading
``loops.`` may be dropped: ``HT.units.rated_kw=1700``.
"""

from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

GRADES = {
    "H": "from a primary document",
    "M": "derived from one, assumptions stated",
    "C": "carried forward from a superseded source",
    "L": "engineering judgement or a placeholder",
}

# The only numeric leaves a site file may carry without a source and grade:
# file metadata, not engineering values.
BARE_NUMERIC_ALLOWED = frozenset({"schema_version"})


class SiteFileError(ValueError):
    """The site file does not follow the schema. Carries every problem found."""

    def __init__(self, errors: list[str], where: str = ""):
        self.errors = errors
        head = f"site file {where} is invalid" if where else "site file is invalid"
        super().__init__(head + ":\n  " + "\n  ".join(errors))


class PendingReference(LookupError):
    """A value that is not yet known was asked for."""

    def __init__(self, path: str, pending: str, source: str = ""):
        self.path = path
        self.pending = pending
        msg = f"{path} is not yet known - pending {pending}"
        if source:
            msg += f" (source: {source})"
        super().__init__(msg)


class MissingParameter(KeyError):
    def __init__(self, path: str, also: str = ""):
        self.path = path
        msg = f"no parameter at {path!r}" + (f" or {also!r}" if also else "")
        super().__init__(msg)

    def __str__(self) -> str:  # KeyError quotes its message otherwise
        return self.args[0]


@dataclass(frozen=True)
class Param:
    path: str
    value: Any
    source: str = ""
    grade: str = ""
    note: str = ""
    override: bool = False

    def as_dict(self) -> dict:
        d = {"path": self.path, "value": self.value, "source": self.source, "grade": self.grade}
        if self.note:
            d["note"] = self.note
        if self.override:
            d["override"] = True
        return d


# Constants the engine uses directly. Listed once, so R7's "every number has a
# source" holds for these too.
CONSTANTS: dict[str, Param] = {
    "cp_air": Param("constants.cp_air", 1.006, "dry air specific heat near 300 K, kJ/kg.K (ASHRAE Fundamentals ch. 1)", "H"),
    "h_fg": Param("constants.h_fg", 2450.0, "latent heat of vaporisation of water near 20 C, kJ/kg (steam tables, rounded)", "H"),
    "kelvin": Param("constants.kelvin", 273.15, "definition", "H"),
    "cp_water": Param("constants.cp_water", 4.186, "liquid water specific heat near 20 C, kJ/kg.K (steam tables)", "H"),
}


def is_leaf(node: Any) -> bool:
    return isinstance(node, dict) and "v" in node


def _is_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def walk(data: Any, prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Every (path, node) below `data`, loops addressed by id, `_` keys skipped."""
    if isinstance(data, dict):
        if is_leaf(data):
            yield prefix, data
            return
        for k, v in data.items():
            if k.startswith("_"):
                continue
            path = f"{prefix}.{k}" if prefix else k
            if k == "synthetic" and prefix == "climate":
                continue  # generator parameters, recorded with the climate's own source and grade
            if k == "loops" and isinstance(v, list):
                for i, lp in enumerate(v):
                    lid = lp.get("id", f"#{i}") if isinstance(lp, dict) else f"#{i}"
                    yield from walk(lp, f"{path}.{lid}")
            else:
                yield from walk(v, path)
    else:
        yield prefix, data


def validate(data: dict) -> list[str]:
    """Every problem with a site file, as messages naming the path. Empty = valid."""
    from .schema import structure_errors

    errs: list[str] = []
    for path, node in walk(data):
        if is_leaf(node):
            v = node["v"]
            if v is not None and not _is_number(v):
                errs.append(f"{path}: value must be a number or null, got {v!r}")
            if not isinstance(node.get("source"), str) or not node.get("source"):
                errs.append(f"{path}: every value needs a source")
            if node.get("grade") not in GRADES:
                errs.append(f"{path}: grade must be one of {''.join(GRADES)}, got {node.get('grade')!r}")
            if v is None and not node.get("pending"):
                errs.append(f"{path}: null (not known) needs a 'pending' note saying what would settle it")
        elif _is_number(node) and path not in BARE_NUMERIC_ALLOWED:
            errs.append(f"{path}: bare number {node!r}; write {{\"v\": {node!r}, \"source\": ..., \"grade\": ...}}")
    errs.extend(structure_errors(data))
    return errs


def _parse_value(s: Any) -> Any:
    if not isinstance(s, str):
        return s
    low = s.strip().lower()
    if low in ("true", "false"):
        return low == "true"
    for conv in (int, float):
        try:
            return conv(s)
        except ValueError:
            pass
    return s


def _resolve(data: dict, path: str, create: bool) -> tuple[dict, str, str]:
    """(parent dict, last key, canonical path) for a --set path."""
    parts = path.split(".")
    if parts[0] == "loops":
        parts = parts[1:]
    loops = {lp.get("id"): lp for lp in data.get("loops", [])}
    if parts[0] in loops:
        node, canon = loops[parts[0]], ["loops", parts[0]]
        parts = parts[1:]
    elif parts[0] in data:
        node, canon = data, []
    else:
        raise SiteFileError([f"--set {path}: {parts[0]!r} is neither a loop id nor a top-level key"])
    for part in parts[:-1]:
        canon.append(part)
        if part in node:
            if not isinstance(node[part], dict) or is_leaf(node[part]):
                raise SiteFileError([f"--set {path}: {'.'.join(canon)} is a value, not a group"])
        elif create:
            node[part] = {}
        else:
            raise SiteFileError([f"--set {path}: no group at {'.'.join(canon)}"])
        node = node[part]
    canon.append(parts[-1])
    return node, parts[-1], ".".join(canon)


def apply_overrides(data: dict, sets: dict[str, Any] | None, unsets: list[str] | None) -> tuple[dict, list[str]]:
    """A copy of `data` with overrides applied, and the override list as text."""
    out = copy.deepcopy(data)
    applied: list[str] = []
    for path in unsets or []:
        node, key, canon = _resolve(out, path, create=False)
        node.pop(key, None)
        applied.append(f"unset {canon}")
    for path, raw in (sets or {}).items():
        val = _parse_value(raw)
        node, key, canon = _resolve(out, path, create=True)
        old = node.get(key)
        if _is_number(val):
            was = f"was {old['v']} from {old.get('source', '?')}" if is_leaf(old) else "not set in the site file"
            node[key] = {"v": val, "source": f"--set override ({was})", "grade": "L", "override": True}
        else:
            if is_leaf(old):
                raise SiteFileError([f"--set {path}: {canon} is a numeric value, got {raw!r}"])
            node[key] = val
        applied.append(f"{canon}={raw}")
    return out, applied


class Node:
    """A view of one group in the site file, logging every value read.

    `fallback` is a second group consulted when a key is absent here: a unit's
    parameters fall back to the site-level block for its technology.
    """

    def __init__(self, data: dict, path: str, used: dict, fallback: "Node | None" = None):
        self._d = data if isinstance(data, dict) else {}
        self.path = path
        self._used = used
        self._fb = fallback

    def _p(self, key: str) -> str:
        return f"{self.path}.{key}" if self.path else key

    def has(self, key: str) -> bool:
        return key in self._d or (self._fb is not None and self._fb.has(key))

    def sub(self, key: str, fallback: "Node | None" = None) -> "Node":
        if key in self._d:
            return Node(self._d[key], self._p(key), self._used, fallback)
        if self._fb is not None and self._fb.has(key):
            return self._fb.sub(key, fallback)
        return Node({}, self._p(key), self._used, fallback)

    def loop(self, lid: str) -> "Node":
        for lp in self._d.get("loops", []):
            if lp.get("id") == lid:
                return Node(lp, self._p(f"loops.{lid}"), self._used)
        raise MissingParameter(self._p(f"loops.{lid}"))

    def loop_ids(self) -> list[str]:
        return [lp["id"] for lp in self._d.get("loops", [])]

    def param(self, key: str) -> Param:
        if key not in self._d:
            if self._fb is not None and self._fb.has(key):
                return self._fb.param(key)
            raise MissingParameter(self._p(key), self._fb._p(key) if self._fb else "")
        node = self._d[key]
        path = self._p(key)
        if not is_leaf(node):
            raise SiteFileError([f"{path}: expected a value {{v, source, grade}}"])
        if node["v"] is None:
            raise PendingReference(path, node.get("pending", "an unrecorded source"), node.get("source", ""))
        p = Param(path, node["v"], node.get("source", ""), node.get("grade", ""),
                  node.get("note", ""), bool(node.get("override")))
        self._used[path] = p
        return p

    def num(self, key: str) -> float:
        return float(self.param(key).value)

    def num_opt(self, key: str) -> float | None:
        """A value that may be absent (absent means 'not applied'); null still refuses."""
        return self.num(key) if self.has(key) else None

    def int(self, key: str) -> int:
        v = self.param(key).value
        if int(v) != v:
            raise SiteFileError([f"{self._p(key)}: expected a whole number, got {v}"])
        return int(v)

    def text(self, key: str, default: str | None = None) -> str:
        if key in self._d:
            return str(self._d[key])
        if self._fb is not None and self._fb.has(key):
            return self._fb.text(key, default)
        if default is None:
            raise MissingParameter(self._p(key))
        return default

    def flag(self, key: str, default: bool | None = None) -> bool:
        if key in self._d:
            v = self._d[key]
            if not isinstance(v, bool):
                raise SiteFileError([f"{self._p(key)}: expected true or false, got {v!r}"])
            return v
        if self._fb is not None and self._fb.has(key):
            return self._fb.flag(key, default)
        if default is None:
            raise MissingParameter(self._p(key))
        return default


class SiteFile:
    def __init__(self, data: dict, directory: Path | None = None, overrides: list[str] | None = None,
                 where: str = ""):
        errs = validate(data)
        if errs:
            raise SiteFileError(errs, where)
        self.data = data
        self.dir = Path(directory) if directory else Path(".")
        self.overrides = overrides or []
        self.used: dict[str, Param] = {}

    @property
    def id(self) -> str:
        return self.data["site"]["id"]

    @property
    def name(self) -> str:
        return self.data["site"].get("name", self.id)

    def root(self) -> Node:
        return Node(self.data, "", self.used)

    def pending(self) -> list[tuple[str, str]]:
        return [(p, n.get("pending", "")) for p, n in walk(self.data) if is_leaf(n) and n["v"] is None]

    def by_grade(self, grade: str) -> list[tuple[str, Any]]:
        if grade not in GRADES:
            raise ValueError(f"unknown grade {grade!r}")
        return [(p, n["v"]) for p, n in walk(self.data) if is_leaf(n) and n.get("grade") == grade]

    def grade_counts(self) -> dict[str, int]:
        out = {g: 0 for g in GRADES}
        for _, n in walk(self.data):
            if is_leaf(n):
                out[n["grade"]] += 1
        return out


def site_path(where: str | os.PathLike) -> Path:
    """A site file from a directory (its site.json), a file (site JSON or a brief), or a bare name under $DTCOOL_SITES_DIR."""
    p = Path(where)
    if not p.exists() and os.environ.get("DTCOOL_SITES_DIR"):
        p = Path(os.environ["DTCOOL_SITES_DIR"]) / where
    if p.is_dir():
        p = p / "site.json"
    if not p.is_file():
        raise FileNotFoundError(f"no site file at {where}")
    return p


def load_data(data: dict, directory=None, sets=None, unsets=None) -> SiteFile:
    """A SiteFile from an in-memory site dict (overrides applied to a copy)."""
    d, applied = apply_overrides(data, sets, unsets)
    return SiteFile(d, directory, applied)


def load_site(where, sets: dict[str, Any] | None = None, unsets: list[str] | None = None) -> SiteFile:
    path = site_path(where)
    with open(path) as fh:
        raw = json.load(fh)
    if path.name.endswith(".brief.json") or raw.get("schema", "").startswith("sd-dc/brief"):
        from .brief import convert
        raw = convert(raw)
    data, applied = apply_overrides(raw, sets, unsets)
    return SiteFile(data, path.parent, applied, where=str(path))
