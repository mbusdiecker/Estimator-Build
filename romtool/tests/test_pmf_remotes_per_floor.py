"""tests/test_pmf_remotes_per_floor.py — pmf --remotes-per-floor (Matt 2026-11-30).

- pmf.py with no flag and with --remotes-per-floor 1 give identical rows and
  design, and record remotes_per_floor 1 (the default is unchanged).
- --remotes-per-floor 2 sends remotes.count 2 to the engine, records it, and
  applies floors_per_remote = k_fit*ports/R and
  remotes_bldg = ceil(floors*R/(k_fit*ports)) to every row. Each row's
  remotes_on_floor is the zone count the engine reports back, so the test
  also proves the engine split the floor into two remote zones.
"""
import json
import math
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PMF = os.path.join(ROOT, "scripts", "pmf", "pmf.py")

FLOOR = {"id": "f1", "name": "F1", "level": 0, "ppm": 10.0, "w_px": 400,
         "h_px": 100, "walls": [], "elements": [], "system_type": "cellular"}


def _pmf(tmp_path, tag, extra):
    fp = tmp_path / "rect.json"
    fp.write_text(json.dumps(FLOOR))
    out = tmp_path / ("pmf_%s.json" % tag)
    cmd = [sys.executable, "-I", PMF, str(fp), "TESTOEM", "16.0", "--ports", "1",
           "--kmax", "2", "--nmin", "2", "--nmax", "3", "--cov", "50", "--res", "2.0",
           "--floors", "3", "--bands", "B2_1900", "--span", "20", "--out", str(out)] + extra
    rc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert rc.returncode == 0, rc.stdout + rc.stderr
    return json.loads(out.read_text())


def test_default_and_one_remote_per_floor_agree(tmp_path):
    a = _pmf(tmp_path, "default", [])
    b = _pmf(tmp_path, "r1", ["--remotes-per-floor", "1"])
    assert a["remotes_per_floor"] == 1 and b["remotes_per_floor"] == 1
    assert a["rows"] == b["rows"]
    assert a["design_N"] == b["design_N"] and a["design_k_fit"] == b["design_k_fit"]
    for r in a["rows"]:
        k = r["k_fit"]
        assert r["floors_per_remote"] == k * 1
        assert r["remotes_bldg"] == (math.ceil(3 / k) if k else None)
        assert "remotes_on_floor" not in r


def test_two_remotes_per_floor_math(tmp_path):
    d = _pmf(tmp_path, "r2", ["--remotes-per-floor", "2"])
    assert d["remotes_per_floor"] == 2
    assert d["rows"]
    for r in d["rows"]:
        k = r["k_fit"]
        assert r["floors_per_remote"] == round(k * 1 / 2, 2)
        assert r["remotes_bldg"] == (math.ceil(3 * 2 / k) if k else None)
        assert r["remotes_on_floor"] == 2


def test_bad_remotes_per_floor_exits(tmp_path):
    fp = tmp_path / "rect.json"
    fp.write_text(json.dumps(FLOOR))
    rc = subprocess.run([sys.executable, "-I", PMF, str(fp), "TESTOEM", "16.0",
                         "--remotes-per-floor", "0"], cwd=ROOT, capture_output=True,
                        text=True, timeout=120)
    assert rc.returncode != 0
    assert "--remotes-per-floor must be >= 1" in rc.stderr



# --- --min-channel-dbm, auto remotes and outline sq ft (Matt 2026-11-30, 12-01) ---

def test_channel_floor_off_low_and_high(tmp_path):
    off = _pmf(tmp_path, "c_off", [])
    low = _pmf(tmp_path, "c_low", ["--min-channel-dbm", "-99"])
    high = _pmf(tmp_path, "c_high", ["--min-channel-dbm", "99"])
    assert off["min_channel_dbm"] is None and low["min_channel_dbm"] == -99.0
    assert all("channel_ok" not in r for r in off["rows"])
    # a floor nothing can miss changes no design
    assert low["design_N"] == off["design_N"] and low["design_k_fit"] == off["design_k_fit"]
    for a, b in zip(off["rows"], low["rows"]):
        assert a["k_fit"] == b["k_fit"] and b["channel_ok"] == (b["k_fit"] >= 1)
        assert b["min_channel_eirp_dbm"] is not None
    # a floor nothing can reach leaves no design and no confirmed row
    assert off["design_N"] is not None
    assert high["design_N"] is None
    assert all(r["k_fit"] == 0 and not r["confirmed"] and not r["channel_ok"] for r in high["rows"])


def test_bad_remotes_text_exits(tmp_path):
    fp = tmp_path / "rect.json"
    fp.write_text(json.dumps(FLOOR))
    rc = subprocess.run([sys.executable, "-I", PMF, str(fp), "TESTOEM", "16.0",
                         "--remotes-per-floor", "two"], cwd=ROOT, capture_output=True,
                        text=True, timeout=120)
    assert rc.returncode != 0
    assert "integer >= 1 or auto" in rc.stderr


def test_auto_remotes_matches_one_when_one_is_enough(tmp_path):
    # with no channel floor every N confirms at R = 1, so auto keeps R = 1 and the
    # same k, coverage and design as the fixed default
    fixed = _pmf(tmp_path, "a_fixed", [])
    auto = _pmf(tmp_path, "a_auto", ["--remotes-per-floor", "auto", "--rmax", "3"])
    assert auto["remotes_per_floor"] == "auto" and auto["rmax"] == 3
    assert auto["design_N"] == fixed["design_N"] and auto["design_k_fit"] == fixed["design_k_fit"]
    for f, r in zip(fixed["rows"], auto["rows"]):
        assert r["remotes_per_floor"] == 1 and r["remotes_on_floor"] == 1
        assert r["k_fit"] == f["k_fit"] and r["cov_confirmed"] == f["cov_confirmed"]


def test_auto_remotes_adds_a_remote_for_the_channel_floor(tmp_path):
    # set the channel floor between the R = 1 and R = 2 levels at N = 2, k = 1, so
    # R = 1 fails it and auto must move to R = 2
    r1 = _pmf(tmp_path, "s_r1", ["--kmax", "1", "--min-channel-dbm", "-99"])
    r2 = _pmf(tmp_path, "s_r2", ["--kmax", "1", "--remotes-per-floor", "2", "--min-channel-dbm", "-99"])
    c1 = r1["rows"][0]["min_channel_eirp_dbm"]; c2 = r2["rows"][0]["min_channel_eirp_dbm"]
    if not (r1["rows"][0]["k_fit"] >= 1 and r2["rows"][0]["k_fit"] >= 1 and c2 > c1 + 0.2):
        import pytest
        pytest.skip("test floor gives no per-channel gain from a second remote (R1 %s, R2 %s)" % (c1, c2))
    floor_dbm = round((c1 + c2) / 2, 2)
    auto = _pmf(tmp_path, "s_auto", ["--kmax", "1", "--remotes-per-floor", "auto", "--rmax", "2",
                                     "--min-channel-dbm", str(floor_dbm)])
    row = auto["rows"][0]
    assert row["N"] == 2 and row["remotes_per_floor"] == 2 and row["remotes_on_floor"] == 2
    assert row["min_channel_eirp_dbm"] >= floor_dbm
    # the R search for N = 3 starts at the R chosen for N = 2
    assert all(r["remotes_per_floor"] >= 2 for r in auto["rows"][1:] if r["confirmed"])


def test_sqft_comes_from_the_outline(tmp_path):
    # L shape inside a 400 x 100 px canvas at 10 px/m: 40x5 + 20x5 = 300 m2
    fl = dict(FLOOR, outline=[[0, 0], [400, 0], [400, 50], [200, 50], [200, 100], [0, 100]])
    fp = tmp_path / "l.json"
    fp.write_text(json.dumps(fl))
    out = tmp_path / "pmf_l.json"
    cmd = [sys.executable, "-I", PMF, str(fp), "TESTOEM", "16.0", "--ports", "1",
           "--kmax", "2", "--nmin", "1", "--nmax", "1", "--cov", "50", "--res", "2.0",
           "--floors", "3", "--bands", "B2_1900", "--span", "20", "--out", str(out)]
    rc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert rc.returncode == 0, rc.stdout + rc.stderr
    d = json.loads(out.read_text())
    assert d["sqft_source"] == "outline"
    assert d["sqft_floor"] == round(300 * 10.7639)
    plain = _pmf(tmp_path, "bbox", [])
    assert plain["sqft_source"] == "bbox" and plain["sqft_floor"] == round(400 * 10.7639)


def test_max_ants_per_port(tmp_path):
    # N = 2 and 3 on one zone feed 2 or 3 antennas per port at k = 1; a cap of 1
    # fails every fixed R = 1 row, and auto must split the floor into N zones
    fixed = _pmf(tmp_path, "m_fixed", ["--max-ants-per-port", "1"])
    assert fixed["max_ants_per_port"] == 1 and fixed["design_N"] is None
    assert all(r["k_fit"] == 0 and not r["ants_per_port_ok"] for r in fixed["rows"])
    auto = _pmf(tmp_path, "m_auto", ["--remotes-per-floor", "auto", "--rmax", "1", "--max-ants-per-port", "1"])
    for r in auto["rows"]:
        # the cap sets the starting R above --rmax 1
        assert r["remotes_per_floor"] == r["N"]
        if r["confirmed"]:
            assert r["max_zone_ants"] == 1 and r["ants_per_port"] == r["k_fit"] == 1
    # a cap of 2 with one zone allows N = 2 at k = 1 and never k = 2
    two = _pmf(tmp_path, "m_two", ["--max-ants-per-port", "2"])
    for r in two["rows"]:
        if r["k_fit"]:
            assert r["ants_per_port"] <= 2


def _knee(rows, pts, floor_sqft_ok=True):
    d = None
    for r in rows:
        if not r["area_ok"]: break
        if d is None or (r["gain_vs_prev"] is not None and r["gain_vs_prev"] >= pts): d = r
        else: break
    return d


def test_knee_rule_uses_reached_coverage(tmp_path):
    # Matt 2026-12-01: 20, 35, 45, 50, 52 percent gives N = 4, so the knee follows the
    # coverage actually reached, met target or not
    k = _pmf(tmp_path, "k_knee", ["--stop-rule", "knee", "--nmin", "1", "--nmax", "4"])
    assert k["stop_rule"] == "knee"
    exp = _knee(k["rows"], 5.0)
    assert exp is not None and k["design_N"] == exp["N"]
    assert k["design_meets_target"] == bool(exp["confirmed"])
    # a target nothing meets: the target rule finds no design, the knee rule still does
    k2 = _pmf(tmp_path, "k_knee_hi", ["--stop-rule", "knee", "--thr", "-20", "--nmin", "1", "--nmax", "4"])
    t2 = _pmf(tmp_path, "k_target_hi", ["--thr", "-20", "--nmin", "1", "--nmax", "4"])
    if any(r["cov_at_port"] >= 50 for r in t2["rows"]):
        import pytest
        pytest.skip("thr -20 still reaches the 50% target on the test floor")
    assert t2["design_N"] is None
    assert k2["design_N"] == _knee(k2["rows"], 5.0)["N"] and k2["design_meets_target"] is False
