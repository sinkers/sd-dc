#!/usr/bin/env python3
"""DGX B200 front and rear feature positions, measured from NVIDIA's DGX B200 User Guide figures.

Method `scaled-figure` (SCHEMA.md section 8). The figures are not copied into the repo; fetch them from:
  F1 front (bezel removed): https://docs.nvidia.com/dgx/dgxb200-user-guide/_images/dgx-b200-front-view.png       (827x482 px)
  F2 rear overview:         https://docs.nvidia.com/dgx/dgxb200-user-guide/_images/dgx-b200-rear-panel-modules.png (812x491 px)
  F3 rear motherboard tray: https://docs.nvidia.com/dgx/dgxb200-user-guide/_images/dgx-b200-port-view.png          (919x425 px)
  page: https://docs.nvidia.com/dgx/dgxb200-user-guide/introduction-to-dgxb200.html (accessed 2026-12-06)

Scale and datum
  F1: rack ears span px 21..487 (467 px) = 482.3 mm published max width -> sx = 0.9683 px/mm.
      Body (between ears) px 37..470 = 434 px -> 448.2 mm. Body height px 12..436.5 = 424.5 px = 444 mm published -> sy = 0.9561 px/mm.
      Check: sx/sy = 1.3 % (figure not perfectly square-pixel or edges anti-aliased); body width 448.2 vs 447.1 from F2.
  F2: body px x 22..450 (429 px), y 11..436 (426 px). 444 mm / 426 px -> 0.9595 px/mm (square pixels assumed) -> body width 447.1 mm.
  F3 registered onto F2 by normalised cross-correlation of the tray area (px 90..830 x 128..268), best match r = 0.903 at
      scale 0.5475 and offset (31, 310) in F2 px, so F3 resolution = 1.753 px/mm.
      Check: OSFP cage pitch within a pair 42.5 px = 24.2 mm (OSFP module width 22.58 mm plus cage wall, expected 23-25);
      VGA D-shell 30 px = 17.1 mm (DE-15 shell ~16.9 mm); U.2 carrier faces in F1 68 x 15.5 mm (U.2 15 mm drive).
  Centres read on 3x gridded zooms (+/-2 px) and refined by dark-pixel centroids for isolated cages.
Tolerance (1 sigma-ish, stated in the model): front +/-3 mm, rear motherboard tray +/-2.5 mm, rear PSUs +/-2.5 mm,
  front fan modules +/-4 mm (seams estimated by dividing the fan field evenly).
Output: YAML fragment with faces.front/rear zones and features, interfaces, power_ports.
"""
import sys

import yaml

W_BODY = 447.1   # derived from F2; F1 gives 448.2
H_BODY = 444.0   # published


def f1(px, py):
    return round((px - 37) / 0.9683, 1), round((436.5 - py) / 0.9561, 1)


def f2(px, py):
    return round((px - 22) / 0.9595, 1), round((436 - py) / 0.9595, 1)


def f3(px, py):
    ox, oy = 31 + (px - 90) * 0.5475, 310 + (py - 128) * 0.5475
    return f2(ox, oy)


def mm(px_len, scale):
    return round(px_len / scale, 1)


front, rear = [], []

# ---------- FRONT (F1) ----------
# 20 fan modules: 5 columns x 4 rows filling body px x 37..470, y 12..358 (NVIDIA logo band below)
col_w = (470 - 37) / 5
row_h = (358 - 12) / 4
n = 0
for r in range(4):
    for c in range(5):
        n += 1
        x, y = f1(37 + col_w * (c + 0.5), 12 + row_h * (r + 0.5))
        front.append({"id": f"fan{n}", "kind": "fan", "label": f"Fan module {n}", "x_mm": x, "y_mm": y,
                      "w_mm": mm(col_w - 2, 0.9683), "h_mm": mm(row_h - 2, 0.9561), "tol_mm": 4,
                      "note": "numbering left-to-right, top-to-bottom assumed; NVIDIA's own fan numbering not in the figure"})
# 8 U.2 NVMe bays: 4 groups x 2 stacked, read on 3x zoom
for i, (gx, gy) in enumerate([(88, 403.3), (88, 419.2), (170, 403.3), (170, 419.2),
                              (338.5, 403.3), (338.5, 419.2), (416.5, 403.3), (416.5, 419.2)]):
    x, y = f1(gx, gy)
    front.append({"id": f"bay{i}", "kind": "drive_bay", "label": f"U.2 NVMe {i}", "x_mm": x, "y_mm": y,
                  "w_mm": 68.0, "h_mm": 15.5, "form": "U.2 15 mm", "tol_mm": 3,
                  "note": "bay numbering order not shown in the figure; column-major assumed"})
for fid, kind, label, px, py, w, h, extra in [
    ("usb-f1", "usb", "USB (front) 1", 220.7, 420.7, 13.4, 5.5, {}),
    ("usb-f2", "usb", "USB (front) 2", 238.3, 420.7, 13.4, 5.5, {}),
    ("temp", "other", "Ambient temperature sensor", 255.7, 422.7, 4, 2, {}),
    ("vga-f", "video", "VGA (front)", 279.0, 420.0, 19.6, 9.0, {}),
    ("pwr", "button", "Power button / status LED", 479.3, 84.0, 9, 9, {"shape": "round", "colour": "green", "on_ear": True}),
    ("uid", "button", "UID button / LED", 479.3, 104.0, 9, 9, {"shape": "round", "colour": "blue", "on_ear": True}),
    ("fault", "led", "Fault LED", 479.3, 123.3, 6, 6, {"shape": "round", "colour": "amber", "on_ear": True}),
]:
    x, y = f1(px, py)
    d = {"id": fid, "kind": kind, "label": label, "x_mm": x, "y_mm": y, "w_mm": w, "h_mm": h, "tol_mm": 3}
    d.update(extra)
    front.append(d)
for i, (px, py) in enumerate([(28.5, 47), (28.5, 160), (28.5, 290), (28.5, 403),
                              (479.3, 47), (479.3, 160), (479.3, 290), (479.3, 403)]):
    x, y = f1(px, py)
    front.append({"id": f"rack-screw{i + 1}", "kind": "other", "label": "Rack attachment screw", "x_mm": x, "y_mm": y,
                  "w_mm": 11, "h_mm": 11, "shape": "round", "tol_mm": 3})
for side, px0, px1 in (("left", 21, 37), ("right", 470, 487)):
    x0, _ = f1(px0, 0)
    x1, _ = f1(px1, 0)
    front.append({"id": f"ear-{side}", "kind": "ear", "label": f"Rack ear ({side})", "x_mm": round((x0 + x1) / 2, 1),
                  "y_mm": H_BODY / 2, "w_mm": round(x1 - x0, 1), "h_mm": H_BODY, "tol_mm": 2})

front_zones = []
x, y = f1((37 + 470) / 2, (12 + 358) / 2)
front_zones.append({"id": "z-fans", "kind": "fan_zone", "label": "Fan wall (20 modules)", "x_mm": x, "y_mm": y,
                    "w_mm": mm(433, 0.9683), "h_mm": mm(346, 0.9561)})
x, y = f1((37 + 470) / 2, (393 + 431) / 2)
front_zones.append({"id": "z-io", "kind": "drive_zone", "label": "U.2 bays and front I/O", "x_mm": x, "y_mm": y,
                    "w_mm": mm(433, 0.9683), "h_mm": mm(38, 0.9561)})

# ---------- REAR (F2 + F3) ----------
# PSUs: C20 inlet housings detected as dark runs in F2 rows 398..422; pitch 69.2 px
inlets = [63, 132, 201, 270.5, 340, 409.2]
for i, cx in enumerate(inlets, 1):
    x, y = f2(cx, 410)
    mx, my = f2(cx - 2, 414.5)
    rear.append({"id": f"psu{i}", "kind": "psu", "label": f"PSU {i} (3.3 kW)", "x_mm": mx, "y_mm": my,
                 "w_mm": 72.0, "h_mm": 41.0, "psu_slot": i, "tol_mm": 2.5,
                 "note": "PSU numbering left-to-right as seen from the rear assumed"})
    rear.append({"id": f"psu{i}-inlet", "kind": "power_inlet", "label": f"PSU {i} inlet (C20)", "x_mm": x, "y_mm": y,
                 "w_mm": 34.0, "h_mm": 26.0, "port": f"PSU{i - 1}", "orientation": None, "tol_mm": 2.5})
    lx, ly1 = f2(cx - 26.3, 401)
    _, ly2 = f2(cx - 26.3, 407)
    rear.append({"id": f"psu{i}-led-a", "kind": "led", "label": f"PSU {i} LED (upper)", "x_mm": lx, "y_mm": ly1, "w_mm": 3,
                 "h_mm": 3, "colour": "green", "tol_mm": 3})
    rear.append({"id": f"psu{i}-led-b", "kind": "led", "label": f"PSU {i} LED (lower)", "x_mm": lx, "y_mm": ly2, "w_mm": 3,
                 "h_mm": 3, "colour": "green", "tol_mm": 3})
    hx, hy = f2(cx + 31.3, 412.7)
    rear.append({"id": f"psu{i}-latch", "kind": "latch", "label": f"PSU {i} release latch", "x_mm": hx, "y_mm": hy,
                 "w_mm": 5, "h_mm": 14, "tol_mm": 3})
x, y = f2(30, 428)
rear.append({"id": "serial-tab", "kind": "label", "label": "Pull-out tab with system serial number", "x_mm": x, "y_mm": y,
             "w_mm": 8, "h_mm": 8, "tol_mm": 4})
for i, px in enumerate((222, 243), 1):
    x, y = f2(px, 277)
    rear.append({"id": f"gpu-tray-screw{i}", "kind": "latch", "label": f"GPU tray captive screw {i}", "x_mm": x, "y_mm": y,
                 "w_mm": 9, "h_mm": 9, "shape": "round", "tol_mm": 3,
                 "note": "highlighted (yellow ring) in F2; function inferred: GPU tray retention"})

# Motherboard tray features from F3 (centres; widths in F3 px / 1.753)
S3 = 1.753
mb = [
    # id, kind, label, px, py, w_px, h_px, port, extra
    ("s3-p2", "port", "Slot 3 NIC port 2 (QSFP, 100GbE)", 181.8, 144.3, 32, 14, "ens6f1", {"connector": "QSFP"}),
    ("s3-p1", "port", "Slot 3 NIC port 1 (QSFP, 100GbE)", 220.4, 144.2, 32, 14, "ens6f0", {"connector": "QSFP"}),
    ("s1-p2", "port", "Slot 1 BlueField-3 port 2 (QSFP112)", 182.2, 182.3, 32, 14, "bf0p1", {"connector": "QSFP"}),
    ("s1-p1", "port", "Slot 1 BlueField-3 port 1 (QSFP112)", 221.0, 182.1, 32, 14, "bf0p0", {"connector": "QSFP"}),
    ("s1-oob", "port", "Slot 1 BlueField-3 OOB 1GbE RJ45 (remote management)", 285.4, 184.1, 30, 20, "bf0-oob", {"connector": "RJ45"}),
    ("s2-p2", "port", "Slot 2 BlueField-3 port 2 (QSFP112)", 640.7, 182.3, 32, 14, "bf1p1", {"connector": "QSFP"}),
    ("s2-p1", "port", "Slot 2 BlueField-3 port 1 (QSFP112)", 680.5, 182.2, 32, 14, "bf1p0", {"connector": "QSFP"}),
    ("s2-oob", "port", "Slot 2 BlueField-3 OOB 1GbE RJ45", 741.2, 184.7, 30, 20, "bf1-oob", {"connector": "RJ45"}),
    ("osfp1", "port", "OSFP1 (2x 400G CX-7, P1/P2)", 395.8, 186.0, 41, 18, None, {"connector": "OSFP"}),
    ("osfp2", "port", "OSFP2 (2x 400G CX-7, P1/P2)", 438.3, 186.0, 41, 18, None, {"connector": "OSFP"}),
    ("osfp3", "port", "OSFP3 (2x 400G CX-7, P1/P2)", 483.3, 186.0, 41, 18, None, {"connector": "OSFP"}),
    ("osfp4", "port", "OSFP4 (2x 400G CX-7, P1/P2)", 526.2, 186.0, 41, 18, None, {"connector": "OSFP"}),
    ("bmc", "port", "BMC 1GbE RJ45 (remote system management)", 373.2, 242.0, 26, 22, "bmc", {"connector": "RJ45"}),
    ("lan", "port", "LAN 10GbE RJ45 (remote host OS management)", 410.2, 242.8, 28, 21, "eno3", {"connector": "RJ45"}),
    ("usb-r1", "usb", "USB (rear) 1", 179.9, 244.3, 22, 9, None, {}),
    ("usb-r2", "usb", "USB (rear) 2", 215.0, 244.4, 22, 9, None, {}),
    ("vga-r", "video", "VGA (rear)", 272.3, 245.5, 30, 17, None, {}),
    ("com", "serial", "Serial I/O port (DB-9)", 687.6, 246.1, 29, 17, "con0", {}),
    ("uid-r", "button", "UID push button and LED", 440.0, 246.7, 8, 8, None, {"shape": "round", "colour": "blue"}),
    ("pwr-r", "button", "Power button", 479.3, 247.3, 8, 8, None, {"shape": "round", "colour": "green"}),
    ("bmc-reset", "button", "BMC reset button", 496.0, 247.3, 7, 7, None, {"shape": "round", "colour": "red"}),
    ("code-display", "display", "4-digit 7-segment POST code display", 534.3, 240.6, 61, 29, None, {}),
    ("mb-screw-l", "latch", "Motherboard tray captive screw (left)", 442.7, 226.7, 12, 12, None, {"shape": "round"}),
    ("mb-screw-r", "latch", "Motherboard tray captive screw (right)", 483.3, 225.0, 12, 12, None, {"shape": "round"}),
    ("slot1-screw", "latch", "Slot 1/3 carrier thumbscrew (+1)", 335.0, 181.7, 10, 10, None, {"shape": "round"}),
    ("slot3-screw", "latch", "Slot 1/3 carrier thumbscrew (+3)", 335.0, 138.3, 10, 10, None, {"shape": "round"}),
    ("slot2-screw", "latch", "Slot 2/4 carrier thumbscrew (+2)", 795.0, 181.7, 10, 10, None, {"shape": "round"}),
    ("slot4-screw", "latch", "Slot 2/4 carrier thumbscrew (+4)", 795.0, 138.3, 10, 10, None, {"shape": "round"}),
    ("slot4-m2", "module_bay", "Slot 4: M.2 carrier (2x 1.92 TB NVMe boot)", 676.7, 145.0, 180, 23, None, {}),
]
for fid, kind, label, px, py, wpx, hpx, port, extra in mb:
    x, y = f3(px, py)
    d = {"id": fid, "kind": kind, "label": label, "x_mm": x, "y_mm": y, "w_mm": mm(wpx, S3), "h_mm": mm(hpx, S3),
         "tol_mm": 2.5}
    if port:
        d["port"] = port
    if kind == "port":
        d["orientation"] = None
    d.update(extra)
    rear.append(d)

rear_zones = []
for zid, kind, label, px0, py0, px1, py1 in [
    ("z-gpu-tray", "zone", "GPU tray (honeycomb exhaust)", 22, 11, 450, 304),
    ("z-mb-tray", "io_zone", "Motherboard tray (I/O)", 22, 304, 450, 391),
    ("z-psu", "psu_zone", "Power supply bay (6x 3.3 kW)", 22, 393, 450, 436),
]:
    x0, y1 = f2(px0, py0)
    x1, y0 = f2(px1, py1)
    rear_zones.append({"id": zid, "kind": kind, "label": label, "x_mm": round((x0 + x1) / 2, 1),
                       "y_mm": round((y0 + y1) / 2, 1), "w_mm": round(x1 - x0, 1), "h_mm": round(y1 - y0, 1)})

# Links from interface / power-port names (as in the model file, NVIDIA naming) to positioned features.
interfaces = []
for k in range(8):
    interfaces.append({"name": f"ib{k}", "feature": f"rear.osfp{k // 2 + 1}"})
for card, slot in ((0, 1), (1, 2)):
    for p in (0, 1):
        interfaces.append({"name": f"bf{card}p{p}", "feature": f"rear.s{slot}-p{p + 1}"})
    interfaces.append({"name": f"bf{card}-oob", "label": f"Slot {slot} BF-3 OOB 1GbE", "type": "1000base-t", "group": "bmc",
                       "class": "dpu-oob", "mgmt_only": True, "speed_gbps": 1, "face": "rear", "feature": f"rear.s{slot}-oob",
                       "note": "BlueField-3 out-of-band management port (RJ45), per the figure callout for Slot 1; DPU-mode only use"})
for p in (0, 1):
    interfaces.append({"name": f"ens6f{p}", "feature": f"rear.s3-p{p + 1}"})
interfaces.append({"name": "bmc", "feature": "rear.bmc"})
interfaces.append({"name": "eno3", "feature": "rear.lan"})
power_ports = [{"name": f"PSU{i - 1}", "feature": f"rear.psu{i}-inlet"} for i in range(1, 7)]
console_ports = [{"name": "con0", "feature": "rear.com"}]

FIG = {"front": {"src": "nv-dgxb200-ug-intro", "ref": "Front Panel, With the Bezel Removed",
                 "url": "https://docs.nvidia.com/dgx/dgxb200-user-guide/_images/dgx-b200-front-view.png",
                 "orthographic": True, "labelled": True, "px_per_mm": {"x": 0.9683, "y": 0.9561},
                 "scale_ref": "rack ears 467 px = 482.3 mm overall width; body 424.5 px = 444 mm height",
                 "check": "body width 448.2 mm here vs 447.1 mm from the rear figure (+1.1 mm); sx/sy differ 1.3 %"},
       "rear": {"src": "nv-dgxb200-ug-intro", "ref": "Rear Panel Modules + Motherboard Connections and Controls",
                "url": "https://docs.nvidia.com/dgx/dgxb200-user-guide/_images/dgx-b200-rear-panel-modules.png",
                "url_detail": "https://docs.nvidia.com/dgx/dgxb200-user-guide/_images/dgx-b200-port-view.png",
                "orthographic": True, "labelled": True, "px_per_mm": 0.9595, "detail_px_per_mm": 1.753,
                "scale_ref": "body height 426 px = 444 mm (published); detail figure registered by cross-correlation r = 0.903",
                "check": "OSFP pitch in pair 24.2 mm (expected 23-25); VGA shell 17.1 mm (DE-15 16.9 mm); PSU pitch 72.1 mm x 6 = 433 mm of 447 mm body"}}

out = {"physical_body_derived": {"w_mm": W_BODY, "h_mm": H_BODY},
       "faces": {"front": {"src": ["nv-dgxb200-ug-intro"], "conf": "derived", "method": "scaled-figure", "tol_mm": 3,
                           "figure": FIG["front"], "zones": front_zones, "features": front},
                 "rear": {"src": ["nv-dgxb200-ug-intro"], "conf": "derived", "method": "scaled-figure", "tol_mm": 2.5,
                          "figure": FIG["rear"], "zones": rear_zones, "features": rear}},
       "sources": [{"key": "nv-dgxb200-ug-intro", "kind": "user_guide",
                    "title": "NVIDIA DGX B200 User Guide: Introduction to the NVIDIA DGX B200 System (front panel, rear panel modules, motherboard connections figures)",
                    "url": "https://docs.nvidia.com/dgx/dgxb200-user-guide/introduction-to-dgxb200.html",
                    "accessed": "2026-12-06", "public": True}],
       "interfaces": interfaces, "power_ports": power_ports, "console_ports": console_ports}
yaml.safe_dump(out, sys.stdout, sort_keys=False, width=140, allow_unicode=True)
