"""Pods running different workloads: training jobs, vLLM inference, idle."""

import pytest

from dtpower.live.runtime import LiveSite
from dtpower.live.workloads import LiveInference


def run(site, seconds):
    for _ in range(int(seconds / site.p["dt_s"])):
        site.step()


@pytest.fixture()
def site():
    return LiveSite()


def by_id(site):
    return {w["id"]: w for w in site.summary()["workloads"]}


def test_one_training_job_over_every_pod_by_default(site):
    ws = by_id(site)
    assert list(ws) == ["train-1"]
    assert ws["train-1"]["pods"] == [1, 2, 3, 4] and ws["train-1"]["racks"] == 192


def test_a_pod_can_serve_inference_while_the_rest_train(site):
    r = site.command("assign", pod=4, workload="vllm-1", type="inference", label="vLLM serving")
    assert r["ok"]
    site.command("start")                                   # training jobs only
    site.command("serve", workload="vllm-1")
    run(site, 40)
    ws = by_id(site)
    assert ws["train-1"]["pods"] == [1, 2, 3] and ws["train-1"]["state"] == "train"
    inf = ws["vllm-1"]
    assert inf["pods"] == [4] and inf["state"] == "serving" and inf["racks"] == 48
    assert inf["rps"] > 0 and inf["tok_out_s"] > 0 and inf["ttft_ms"] > 0
    racks = {row[0]: row for row in site.racks()}
    b4 = [r["id"] for r in site.g.racks if r["block"] == 4]
    assert all(racks[x][5] == "serving" and racks[x][6] == "vllm-1" for x in b4)
    lvl = racks[b4[0]][3]
    assert 30 < lvl < 100                                   # between idle and full power
    # a GPU failure in the training job does not stop the inference pod
    site.command("fail")
    run(site, 1)
    ws = by_id(site)
    assert ws["train-1"]["state"] == "failed" and ws["vllm-1"]["state"] == "serving"


def test_inference_power_follows_offered_load():
    def mean_level(load):
        inf = LiveInference(48, idle=0.3, params={"load_pct": load, "burst_pct": 0}, seed=1)
        inf.start(0)
        xs = []
        for k in range(1200):
            inf.step(k * 0.05, 0.05)
            if k > 600:
                xs.append(inf.level)
        return sum(xs) / len(xs)

    lo, hi = mean_level(20), mean_level(90)
    assert 0.3 < lo < hi <= 1.0


def test_overload_builds_a_queue_and_ttft_grows():
    inf = LiveInference(4, idle=0.3, params={"load_pct": 140, "burst_pct": 0}, seed=2)
    inf.start(0)
    for k in range(2400):
        inf.step(k * 0.05, 0.05)
    assert inf.m["queue_tok"] > 0 and inf.m["ttft_ms"] > 1000


def test_draining_returns_to_idle(site):
    site.command("assign", pod=2, workload="vllm-1", type="inference")
    site.command("serve", workload="vllm-1")
    run(site, 20)
    site.command("serve", workload="vllm-1", on=False)
    run(site, 30)
    assert by_id(site)["vllm-1"]["state"] == "idle"


def test_a_second_training_job(site):
    site.command("assign", pod=3, workload="train-2", type="training", label="Fine-tune")
    site.command("assign", pod=4, workload="train-2")
    site.command("start", workload="train-2")
    run(site, 30)
    ws = by_id(site)
    assert ws["train-1"]["state"] == "idle" and ws["train-2"]["state"] == "train"
    assert ws["train-2"]["racks"] == 96
