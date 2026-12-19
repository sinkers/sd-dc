"""Dependency-free glTF 2.0 / GLB writer and composer for the ref-arch 3D models.

Runs under freecadcmd's interpreter and the system one. Derived from sd-dc model-review/glb.py (same idea:
flat-shaded CAD triangles, one material per colour, shared meshes for repeated parts), extended with:
  * a configurable root transform, set to the ref-arch frame (TOOLKIT.md section 6);
  * non-indexed primitives (no index buffer: smaller files);
  * group nodes (children) so a rack can hold items that hold features;
  * `Composer`, which merges existing GLBs (one copy of each item's meshes) and instances them many times.

Frames. Geometry goes in as the device frame of equipment/SCHEMA.md section 5.1: millimetres, origin at the
front-bottom-left corner of the chassis body, X to the right as seen from the front, Y towards the rear, Z up.
The root node `model_root` carries scale 0.001 and a 180 degree rotation about (0, 1, 1)/sqrt(2), which maps
device (X, Y, Z) to glTF (-X, Z, Y): metres, Y up, the front face in the plane z = 0 facing -Z, rear at +z,
origin at the front-bottom-left corner. Because it is a proper rotation (not a mirror), +X seen from the front
becomes -x in glTF: the body spans x = -W..0. Nothing is baked into the vertex data.
"""
from __future__ import annotations

import json
import math
import struct

FLOAT = 5126
ARRAY_BUFFER = 34962
TRIANGLES = 4
R = math.sqrt(0.5)
DEVICE_TO_GLTF = [0.0, R, R, 0.0]          # quaternion (x, y, z, w): (X, Y, Z) -> (-X, Z, Y)
FRAME_NOTE = ("glTF: metres, Y up, front face in z=0 facing -Z, origin front-bottom-left of the body; root node "
              "model_root = scale 0.001 + rotation (0,0.7071,0.7071,0) applied to device-frame mm (SCHEMA.md 5.1: "
              "X right seen from front, Y rear, Z up), so the body spans x = -W..0, y = 0..H, z = 0..D")


class GlbBuilder:
    def __init__(self, scale=0.001, rotation=DEVICE_TO_GLTF, generator="sd-dc ref-arch models3d"):
        self.scale, self.rotation, self.generator = scale, rotation, generator
        self.blobs, self.offset = [], 0
        self.views, self.accessors, self.meshes, self.nodes, self.materials = [], [], [], [], []
        self.mat_keys = {}
        self.mesh_tris = []
        self.roots = []          # node indices directly under model_root
        self.extras = {}

    # binary plumbing
    def _append(self, data, target=ARRAY_BUFFER):
        pad = (-self.offset) % 4
        if pad:
            self.blobs.append(b"\0" * pad)
            self.offset += pad
        self.views.append({"buffer": 0, "byteOffset": self.offset, "byteLength": len(data), "target": target})
        self.blobs.append(data)
        self.offset += len(data)
        return len(self.views) - 1

    def _vec3(self, values, bounds):
        view = self._append(struct.pack("<%df" % len(values), *values))
        acc = {"bufferView": view, "componentType": FLOAT, "count": len(values) // 3, "type": "VEC3"}
        if bounds:
            acc["min"] = [min(values[i::3]) for i in range(3)]
            acc["max"] = [max(values[i::3]) for i in range(3)]
        self.accessors.append(acc)
        return len(self.accessors) - 1

    def material(self, colour):
        key = tuple(round(float(c), 3) for c in colour)
        if len(key) == 3:
            key = key + (1.0,)
        if key in self.mat_keys:
            return self.mat_keys[key]
        m = {"name": "c_%02x%02x%02x_%02x" % tuple(int(c * 255) for c in key),
             "pbrMetallicRoughness": {"baseColorFactor": list(key), "metallicFactor": 0.15, "roughnessFactor": 0.65},
             "doubleSided": True}
        if key[3] < 1.0:
            m["alphaMode"] = "BLEND"
        self.materials.append(m)
        self.mat_keys[key] = len(self.materials) - 1
        return self.mat_keys[key]

    def add_mesh(self, name, positions, normals, colour):
        """positions/normals: flat lists, non-indexed triangles. Returns mesh index (or None if empty)."""
        if not positions:
            return None
        pos = self._vec3(positions, True)
        nrm = self._vec3(normals, False)
        self.meshes.append({"name": name, "primitives": [
            {"attributes": {"POSITION": pos, "NORMAL": nrm}, "material": self.material(colour), "mode": TRIANGLES}]})
        self.mesh_tris.append(len(positions) // 9)
        return len(self.meshes) - 1

    def add_node(self, name, mesh=None, translation=None, rotation=None, extras=None, parent=None, scale=None):
        n = {"name": name}
        if mesh is not None:
            n["mesh"] = mesh
        if translation and any(abs(v) > 1e-9 for v in translation):
            n["translation"] = [float(v) for v in translation]
        if rotation and tuple(rotation) != (0, 0, 0, 1):
            n["rotation"] = [float(v) for v in rotation]
        if scale and tuple(scale) != (1, 1, 1):
            n["scale"] = [float(v) for v in scale]
        if extras:
            n["extras"] = extras
        self.nodes.append(n)
        i = len(self.nodes) - 1
        if parent is None:
            self.roots.append(i)
        else:
            self.nodes[parent].setdefault("children", []).append(i)
        return i

    @property
    def triangles(self):
        return sum(self.mesh_tris)

    def build(self):
        root = {"name": "model_root", "children": list(self.roots), "scale": [self.scale] * 3}
        if self.rotation:
            root["rotation"] = list(self.rotation)
        if self.extras:
            root["extras"] = self.extras
        nodes = self.nodes + [root]
        binary = b"".join(self.blobs)
        g = {"asset": {"version": "2.0", "generator": self.generator}, "scene": 0,
             "scenes": [{"nodes": [len(nodes) - 1]}], "nodes": nodes, "meshes": self.meshes,
             "materials": self.materials, "accessors": self.accessors, "bufferViews": self.views,
             "buffers": [{"byteLength": len(binary)}]}
        return pack_glb(g, binary)


def pack_glb(gltf, binary):
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((-len(js)) % 4)
    binary += b"\0" * ((-len(binary)) % 4)
    out = bytearray(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(binary)))
    out += struct.pack("<I4s", len(js), b"JSON") + js
    out += struct.pack("<I4s", len(binary), b"BIN\0") + binary
    return bytes(out)


def read_glb(path):
    data = open(path, "rb").read()
    magic, _ver, _len = struct.unpack_from("<4sII", data, 0)
    assert magic == b"glTF", path
    jl, _ = struct.unpack_from("<I4s", data, 12)
    gltf = json.loads(data[20:20 + jl])
    off = 20 + jl
    binary = b""
    if off < len(data):
        bl, _ = struct.unpack_from("<I4s", data, off)
        binary = data[off + 8: off + 8 + bl]
    return gltf, binary


class Composer(GlbBuilder):
    """Merge item GLBs (written by GlbBuilder, device frame mm under model_root) into one scene.

    `load(path)` copies an item's meshes once and returns a handle; `place(handle, name, translation)` makes a
    group node at `translation` (mm, in the parent's device-style frame) holding a copy of the item's node tree
    (nodes only; meshes are shared). Rotation about the vertical (device Z) axis is supported for 0U items."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.cache = {}
        self.lean = False        # True: drop per-feature extras when copying (names kept; model.json has them)

    def load(self, path):
        if path in self.cache:
            return self.cache[path]
        g, binary = read_glb(path)
        # copy bufferViews/accessors/materials/meshes with index remapping
        view_map = {}
        for i, v in enumerate(g.get("bufferViews", [])):
            chunk = binary[v.get("byteOffset", 0): v.get("byteOffset", 0) + v["byteLength"]]
            view_map[i] = self._append(chunk, v.get("target", ARRAY_BUFFER))
        acc_map = {}
        for i, a in enumerate(g.get("accessors", [])):
            a2 = dict(a)
            a2["bufferView"] = view_map[a["bufferView"]]
            self.accessors.append(a2)
            acc_map[i] = len(self.accessors) - 1
        mat_map = {}
        for i, m in enumerate(g.get("materials", [])):
            mat_map[i] = self.material(m["pbrMetallicRoughness"]["baseColorFactor"])
        mesh_map = {}
        for i, m in enumerate(g.get("meshes", [])):
            prims = []
            for p in m["primitives"]:
                p2 = {"attributes": {k: acc_map[v] for k, v in p["attributes"].items()}, "mode": p.get("mode", 4)}
                if "material" in p:
                    p2["material"] = mat_map[p["material"]]
                if "indices" in p:
                    p2["indices"] = acc_map[p["indices"]]
                prims.append(p2)
            self.meshes.append({"name": m.get("name"), "primitives": prims})
            mesh_map[i] = len(self.meshes) - 1
        nodes = g["nodes"]
        root = next(i for i, n in enumerate(nodes) if n.get("name") == "model_root")
        h = {"nodes": nodes, "mesh_map": mesh_map, "top": nodes[root].get("children", []),
             "extras": nodes[root].get("extras", {})}
        self.cache[path] = h
        return h

    def _copy(self, h, i, parent):
        n = h["nodes"][i]
        k = self.add_node(n.get("name"), h["mesh_map"].get(n.get("mesh")) if "mesh" in n else None,
                          n.get("translation"), n.get("rotation"),
                          None if self.lean and str(n.get("name", "")).startswith(("feat:", "zone:", "part:")) else n.get("extras"),
                          parent, n.get("scale"))
        for c in n.get("children", []):
            self._copy(h, c, k)
        return k

    def place(self, h, name, translation=(0, 0, 0), rotation=None, extras=None, parent=None, skip=None):
        """skip(node) -> True drops that top-level child (e.g. blanks an outer layout replaces)."""
        g = self.add_node(name, None, translation, rotation, extras, parent)
        for c in h["top"]:
            if skip and skip(h["nodes"][c]):
                continue
            self._copy(h, c, g)
        return g


def quat_z(deg):
    """Rotation about the device Z (vertical) axis."""
    a = math.radians(deg) / 2
    return [0.0, 0.0, math.sin(a), math.cos(a)]


def box_tris(x0, y0, z0, x1, y1, z1):
    """Flat-shaded box as non-indexed (positions, normals)."""
    P = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    quads = [((0, 0, -1), (0, 3, 2, 1)), ((0, 0, 1), (4, 5, 6, 7)), ((0, -1, 0), (0, 1, 5, 4)),
             ((0, 1, 0), (2, 3, 7, 6)), ((-1, 0, 0), (3, 0, 4, 7)), ((1, 0, 0), (1, 2, 6, 5))]
    pos, nrm = [], []
    for n, (a, b, c, d) in quads:
        for t in ((a, b, c), (a, c, d)):
            for k in t:
                pos += P[k]
                nrm += n
    return pos, nrm
