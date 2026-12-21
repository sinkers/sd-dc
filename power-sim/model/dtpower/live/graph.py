"""The live site graph: every electrical asset from grid to rack, in solve order.

Loaded from data/site/rd110_40mw.json, which power-sim/tools/build_site_graph.py
writes from the IndustroML model and the dcforge racks. Below the busways the
graph continues into the racks; inside a rack it is generated (see rack.py).
"""

from __future__ import annotations

import json
import os
from collections import defaultdict, deque
from pathlib import Path

# the site to load: DTPOWER_SITE names another graph file (a private site kept outside this repo)
DATA = Path(os.environ.get("DTPOWER_SITE") or Path(__file__).resolve().parents[1] / "data" / "site" / "rd110_40mw.json")


class SiteGraph:
    def __init__(self, path: Path | str = DATA):
        g = json.loads(Path(path).read_text())
        self.source = g["source"]
        self.estimates = g["estimates"]
        self.nodes: dict[str, dict] = {n["id"]: n for n in g["nodes"]}
        self.racks: list[dict] = g["racks"]
        self.support: list[dict] = g["support"]
        self.rack_index = {r["id"]: i for i, r in enumerate(self.racks)}
        # a rack entry may stand for `count` identical racks run in lock-step (large sites)
        self.count = [int(r.get("count", 1)) for r in self.racks]
        self.profile: dict = g.get("profile", {})

        # which sources are carrying load: the normal ones, until switching changes it
        self.closed: set[tuple[str, str]] = set()     # (child, source) standby sources switched in
        self.opened: set[tuple[str, str]] = set()     # (child, source) normal sources switched out
        self.rebuild()

        # topological order over every edge (standby included), parents first
        indeg = {k: 0 for k in self.nodes}
        kids = defaultdict(list)
        for n in self.nodes.values():
            for s in n["sources"]:
                indeg[n["id"]] += 1
                kids[s["id"]].append(n["id"])
        q = deque(k for k, d in indeg.items() if d == 0)
        order = []
        while q:
            k = q.popleft()
            order.append(k)
            for c in kids[k]:
                indeg[c] -= 1
                if indeg[c] == 0:
                    q.append(c)
        if len(order) != len(self.nodes):
            raise ValueError("site graph has a loop")
        self.order = order
        self.roots = [k for k in order if not self.nodes[k]["sources"]]

        # rack feeds hang off the busways: an AI rack takes a quarter of its input
        # from each of its four busways (two shelves on each); a support rack spreads
        # over the four busways of its group
        self.busway_racks: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for i, r in enumerate(self.racks):
            for f in r["feeds"]:
                self.busway_racks[f["node"]].append((i, self.count[i] * f["feeds"] / r["shelves"]))
        self.busway_support: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for j, s in enumerate(self.support):
            for b in s["busways"]:
                self.busway_support[b].append((j, 1.0 / len(s["busways"])))

        self.ups = [k for k in order if self.nodes[k]["kind"] == "ups"]
        self.plant = [k for k in order if "plant_kw" in self.nodes[k]]
        self.blocks = sorted({n["block"] for n in self.nodes.values() if n.get("block")})

    def active(self, nid: str) -> list[dict]:
        """The sources carrying nid's load now."""
        return self._active[nid]

    def _compute_active(self, nid: str) -> list[dict]:
        return [s for s in self.nodes[nid]["sources"]
                if ((not s["standby"]) or (nid, s["id"]) in self.closed) and (nid, s["id"]) not in self.opened]

    def rebuild(self) -> None:
        """Children with their load shares, from the sources that are active now."""
        self._active = {k: self._compute_active(k) for k in self.nodes}
        self.children: dict[str, list[tuple[str, float, dict]]] = defaultdict(list)
        for n in self.nodes.values():
            act = self._active[n["id"]]
            for s in act:
                self.children[s["id"]].append((n["id"], 1.0 / len(act), s))

    def switch(self, child: str, source: str, closed: bool) -> None:
        s = next(x for x in self.nodes[child]["sources"] if x["id"] == source)
        key = (child, source)
        if s["standby"]:
            (self.closed.add if closed else self.closed.discard)(key)
        else:
            (self.opened.discard if closed else self.opened.add)(key)
        self.rebuild()

    def energized(self, out_of_service: set, generators_on: set = frozenset()) -> dict[str, bool]:
        """Which assets have a live supply, through the sources active now."""
        live: dict[str, bool] = {}
        for k in self.order:
            n = self.nodes[k]
            if k in out_of_service:
                live[k] = False
            elif not n["sources"]:
                live[k] = n["kind"] == "utility_supply" or k in generators_on
            else:
                live[k] = any(live.get(s["id"], False) for s in self.active(k))
        return live

    def upstream(self, nid: str, standby: bool = False) -> list[str]:
        """Every asset that feeds nid, nearest first."""
        out, seen, q = [], {nid}, deque([nid])
        while q:
            cur = q.popleft()
            for s in (self.nodes[cur]["sources"] if standby else self.active(cur)):
                if s["id"] not in seen:
                    seen.add(s["id"])
                    out.append(s["id"])
                    q.append(s["id"])
        return out

    def downstream(self, nid: str) -> list[str]:
        out, seen, q = [], {nid}, deque([nid])
        while q:
            for c, _, _ in self.children.get(q.popleft(), []):
                if c not in seen:
                    seen.add(c)
                    out.append(c)
                    q.append(c)
        return out

    def racks_below(self, nid: str) -> list[int]:
        """AI racks fed (in part) from nid."""
        ids = {nid, *self.downstream(nid)}
        return sorted({i for b in ids for i, _ in self.busway_racks.get(b, [])})
