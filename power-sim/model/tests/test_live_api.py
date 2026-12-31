"""The live API over HTTP: topology, views, commands and the event stream."""

import json
import threading
import urllib.request

import pytest

from dtpower.server import make_server


@pytest.fixture(scope="module")
def base():
    httpd = make_server("127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def get(base, path):
    with urllib.request.urlopen(base + path, timeout=30) as r:
        return json.loads(r.read())


def post(base, path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_topology_and_views(base):
    t = get(base, "/api/live/topology")
    assert len(t["nodes"]) == 1193 and len(t["racks"]) == 192
    assert t["freq_events"] and "start" in t["commands"]
    s = get(base, "/api/live/summary")
    assert s["job"]["gpus"] == 13824 and s["grid"]["kw"] > 5000
    a = get(base, "/api/live/assets?sheet=110/11%20kV%20INTAKE")
    assert "TX-HV-A" in a and all(t_["sheet"] == "110/11 kV INTAKE" for t_ in t["nodes"] if t_["id"] in a)
    r = get(base, "/api/live/rack/H3-C07")
    assert len(r["gpus"]) == 72
    assert len(get(base, "/api/live/racks")) == 192
    assert set(get(base, "/api/live/rollup/block")) == {"B1", "B2", "B3", "B4"}


def test_commands_and_settings(base):
    assert post(base, "/api/live/command", {"cmd": "start"})[0] == 200
    assert post(base, "/api/live/command", {"cmd": "nonsense"})[0] == 400
    assert post(base, "/api/live/configure", {"speed": 2})[1]["settings"]["speed"] == 2
    assert post(base, "/api/live/configure", {"bogus": 1})[0] == 400
    assert post(base, "/api/live/reset", {})[0] == 200
    assert get(base, "/api/live/summary")["job"]["state"] == "idle"


def test_stream_pushes_frames(base):
    with urllib.request.urlopen(base + "/api/live/stream?hz=10&racks=1&rack=H1-C01", timeout=30) as r:
        assert r.headers["Content-Type"] == "text/event-stream"
        frames = []
        for line in r:
            if line.startswith(b"data: "):
                frames.append(json.loads(line[6:]))
            if len(frames) == 2:
                break
    assert frames[1]["summary"]["t"] >= frames[0]["summary"]["t"]
    assert len(frames[0]["racks"]) == 192 and frames[0]["rack"]["id"] == "H1-C01"


def test_component_drill_down_shows_the_model_the_step_uses(base):
    # a rack's power shelves: the fitted loss curve, its operating point on it, and the store controller
    sh = get(base, "/api/live/component/H3-C07%2Fshelves")
    assert sh["kind"] == "power_shelf" and sh["rack"] == "H3-C07"
    assert any("k0 =" in e["text"] for e in sh["equations"])
    state = {p["key"]: p["value"] for p in sh["state"]}
    assert state["ac"] >= state["psu"] > 0 and 90 < state["eff"] < 99
    x, eff = sh["curve"]["op"]
    near = min(sh["curve"]["points"], key=lambda p: abs(p[0] - x))
    assert abs(near[1] - eff) < 0.3                      # the operating point sits on the curve
    # a transformer and a UPS: their own coefficients; the trace fills once the component is open
    tx = get(base, "/api/live/component/TX-HV-A")
    assert tx["kind"] == "transformer" and tx["racks_total"] > 0 and tx["upstream"]
    ups = next(n["id"] for n in get(base, "/api/live/topology")["nodes"] if n["kind"] == "ups")
    u = get(base, f"/api/live/component/{ups}")
    assert u["kind"] == "ups" and u["params"] and u["curve"]["points"]
    import time
    time.sleep(1.0)
    assert len(get(base, "/api/live/component/TX-HV-A")["trace"]["rows"]) > 1


def test_hall_view_over_http(base):
    h = get(base, "/api/live/hall/H1")
    assert h["hall"] == "H1" and len(h["racks"]) == 48
    assert {"cdus", "fan_walls", "busways", "workloads", "totals", "basis"} <= set(h)
    with pytest.raises(urllib.error.HTTPError):
        get(base, "/api/live/hall/H9")
