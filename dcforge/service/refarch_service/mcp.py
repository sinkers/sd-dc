"""MCP tools on the service functions: JSON-RPC 2.0, no SDK (same approach as sd-dc cable-sizing/mcp_server.py).

`handle(svc, actor, message)` answers one JSON-RPC message for an authenticated user; app.py serves it at POST /mcp
(Streamable HTTP, bearer API token or session cookie) and mcp_stdio.py over stdio. Every tool calls a Service
method, so permissions and results are the REST API's.
"""
from __future__ import annotations

import json
import traceback

from .service import VERSION, ServiceError

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "refarch", "version": VERSION}

_REQ = {"type": "object", "description": (
    "Generator request (TOOLKIT.md section 3): {arch, variant, gpu, node, nodes | sus, rack_kw, nodes_per_rack, "
    "bf3_mode, hall {...}, facility {...}, power {...}}. Only arch and nodes (or sus) are required.")}
_OV = {"type": "object", "properties": {
    "scope": {"type": "string", "enum": ["equipment", "device", "rack", "rule", "architecture"]},
    "target": {"type": "string", "description": "equipment id, device id, rack id, architecture id; omit for rule"},
    "path": {"type": "string", "description": "dotted field path, e.g. electrical.max_system_w or power.distribution_factor"},
    "value": {}, "note": {"type": "string"}}, "required": ["scope", "path", "value"]}

TOOLS = [
    {"name": "list_architectures", "description": "Reference architectures in the catalogue, with their default node, "
     "server options and scalable-unit definition.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "list_servers", "description": "GPU servers (any vendor), filtered by GPU platform (b300, gb300 ...), "
     "cooling (air, dlc), vendor, and optionally compatibility with an architecture.",
     "inputSchema": {"type": "object", "properties": {"gpu": {"type": "string"}, "cooling": {"type": "string"},
                                                      "vendor": {"type": "string"}, "arch": {"type": "string"}}}},
    {"name": "compatibility", "description": "Which servers can fill an architecture's node role, with reasons.",
     "inputSchema": {"type": "object", "properties": {"arch": {"type": "string"}}, "required": ["arch"]}},
    {"name": "search_equipment", "description": "Search the equipment catalogue (and your private items).",
     "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}, "category": {"type": "string"},
                                                      "vendor": {"type": "string"}}}},
    {"name": "generate_layout", "description": "Generate a rack layout with your overrides applied and save it as a "
     "private layout. Returns its id, a summary (racks, kW, checks, how many figures are estimates) and links.",
     "inputSchema": {"type": "object", "properties": {"request": _REQ, "title": {"type": "string"},
                                                      "overrides": {"type": "array", "items": _OV,
                                                                    "description": "one-off overrides for this call"}},
                     "required": ["request"]}},
    {"name": "get_layout", "description": "Part of a saved layout: summary, totals, checks, rack_types, racks, "
     "rack:<id>, devices, bom, facility, hall, fabric_sizing, power_distribution, mgmt, storage, software, cables, "
     "estimates, overrides, request, full.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}, "part": {"type": "string"}},
                     "required": ["id"]}},
    {"name": "explain_check", "description": "Explain one check of a saved layout (index or words of its name).",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}, "check": {"type": "string"}},
                     "required": ["id", "check"]}},
    {"name": "override", "description": "Set (or with delete=true remove) one of your overrides. scope equipment: "
     "target = equipment id, path = field; scope architecture: target = architecture id; scope rule: path = request "
     "default (power.distribution_factor, facility.growth, hall.cold_aisle_mm ...). layout_id limits it to one layout.",
     "inputSchema": {"type": "object", "properties": {**_OV["properties"], "layout_id": {"type": "integer"},
                                                      "evidence": {"type": "object"}, "id": {"type": "integer"},
                                                      "delete": {"type": "boolean"}}}},
    {"name": "submit_correction", "description": "Submit one of your overrides (override_id) or a value as a "
     "correction to the shared catalogue, with evidence; a reviewer approves it and it becomes a pull request.",
     "inputSchema": {"type": "object", "properties": {
         "override_id": {"type": "integer"}, "scope": {"type": "string"}, "target": {"type": "string"},
         "path": {"type": "string"}, "value": {},
         "basis": {"type": "string", "enum": ["published", "quoted", "distributor", "derived", "estimate", "allowance",
                                              "not_published"]},
         "evidence": {"type": "object", "properties": {"url": {"type": "string"}, "document": {"type": "string"},
                                                       "page": {"type": "string"}, "note": {"type": "string"}}}},
         "required": ["basis", "evidence"]}},
    {"name": "export", "description": "Export a saved layout: json or request now; pdf and pptx later.",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}, "format": {"type": "string"}},
                     "required": ["id"]}},
]


def _call(svc, actor, name, a):
    if name == "list_architectures":
        return svc.list_architectures(actor)
    if name == "list_servers":
        return svc.list_servers(actor, a.get("gpu"), a.get("cooling"), a.get("vendor"), a.get("arch"))
    if name == "compatibility":
        return svc.compatibility(actor, a["arch"])
    if name == "search_equipment":
        return svc.search_equipment(actor, a.get("q"), a.get("category"), a.get("vendor"), 50)
    if name == "generate_layout":
        return svc.generate(actor, a["request"], overrides=a.get("overrides"), save={"title": a.get("title")})
    if name == "get_layout":
        return svc.get_layout(actor, int(a["id"]), a.get("part") or "summary")
    if name == "explain_check":
        return svc.explain_check(actor, int(a["id"]), a["check"])
    if name == "override":
        if a.get("delete"):
            return svc.delete_override(actor, int(a["id"]))
        return svc.set_override(actor, a.get("scope"), a.get("target"), a.get("path"), a.get("value"), a.get("note"),
                                a.get("evidence"), a.get("layout_id"))
    if name == "submit_correction":
        return svc.submit_correction(actor, a.get("override_id"), a.get("scope"), a.get("target"), a.get("path"),
                                     a.get("value"), a.get("basis"), a.get("evidence"))
    if name == "export":
        out = svc.export(actor, int(a["id"]), a.get("format") or "json")
        return out
    raise KeyError(name)


def _result(rid, result):
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid, code, msg):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}}


def handle(svc, actor, msg):
    """One JSON-RPC message -> response dict, or None for a notification."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _error(None, -32600, "invalid request")
    rid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if rid is None and method and method.startswith("notifications/"):
        return None
    if method == "initialize":
        pv = params.get("protocolVersion")
        return _result(rid, {"protocolVersion": pv if pv in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                             "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER_INFO,
                             "instructions": "dcforge rack layouts: list_architectures, list_servers, then "
                                             "generate_layout; get_layout(part=estimates) lists figures that are not "
                                             "published. Overrides are yours; submit_correction sends one for review."})
    if method == "ping":
        return _result(rid, {})
    if method == "tools/list":
        return _result(rid, {"tools": TOOLS})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in {t["name"] for t in TOOLS}:
            return _error(rid, -32602, f"unknown tool {name}")
        try:
            out = _call(svc, actor, name, args)
            svc._event(actor, "mcp.call", detail={"tool": name})
            return _result(rid, {"content": [{"type": "text", "text": json.dumps(out, default=str)}],
                                 "structuredContent": out if isinstance(out, dict) else {"items": out},
                                 "isError": False})
        except ServiceError as e:
            return _result(rid, {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True})
        except (KeyError, TypeError, ValueError) as e:
            return _result(rid, {"content": [{"type": "text", "text": f"bad arguments: {e}"}], "isError": True})
        except Exception:  # pragma: no cover
            traceback.print_exc()
            return _result(rid, {"content": [{"type": "text", "text": "internal error"}], "isError": True})
    return _error(rid, -32601, f"method not found: {method}")
