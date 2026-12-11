"""tests/test_uplink_pmf.py -- pmf --uplink on / --sectors (brief 17 Part CC).

Checks on the small synthetic reference floors (the rect floor from
tests/reference_seed13, with the temp-config uplink values brief 17 puts in
the run config):

- with --uplink off, pmf output is byte-identical to the pre-brief-17 runs
  on the reference floors (captured before the brief 17 edits and stored in
  tests/reference_seed17);
- funneling: doubling M raises the recorded system noise figure by
  10*log10(2) = 3.0103 dB and lowers the per-band uplink maximum path loss
  by the same 3.0103 dB (the two runs share the engine call, only M moves:
  floors 12 with --sectors 3 gives M = ceil(12/3) = 4, floors 6 with
  --sectors 3 gives M = 2); and a same-M pair moved by a fixed NF (8 vs
  11 dB) moves both numbers by that fixed 3.0 dB;
- a floor built so the uplink limits (remote NF 60 dB, a synthetic test
  control, so the funneling NF 64.77 dB puts the uplink map far below the
  downlink): the row fails on ul_ok and reports limiting: uplink while the
  downlink coverage itself still passes;
- uplink_max_path_loss_db returns the same value for the same inputs as
  before (the funneling term was added where pmf builds the params, not in
  the formula): the unchanged hand-computed checks.
"""
import json
import math
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PMF = os.path.join(ROOT, "scripts", "pmf", "pmf.py")
REF13 = os.path.join(HERE, "reference_seed13")
REF17 = os.path.join(HERE, "reference_seed17")
DEFAULT_CONFIG = os.path.join(ROOT, "config", "default.json")

_BASE_ARGS = ["TESTOEM", "16.0", "--ports", "1", "--kmax", "2",
              "--nmin", "1", "--nmax", "2", "--floors", "3",
              "--cov", "98", "--res", "2.0", "--bands", "B2_1900", "--span", "20"]


def _ul_config(tmp_path, remote_nf_db=8.0, funneling="on", name="ul_config.json"):
    """A temp config = default.json with the brief 17 uplink values added
    (remote_nf_db 8.0 dB is the TESTOEM stand-in; the test moves it only as a
    labelled test control). Two calls in the same tmp_path must use
    different `name`s: a child would otherwise read the second call's file."""
    cfg = json.load(open(DEFAULT_CONFIG))
    up = dict(cfg["uplink"])
    up["remote_nf_db"] = remote_nf_db
    up["remote_nf_db_grade"] = "B"
    up["remote_nf_db_ref"] = ("test control: TESTOEM stand-in remote uplink "
                              "noise figure %.1f dB (the formula, not the "
                              "value, is under test)" % remote_nf_db)
    up["funneling"] = funneling
    up["funneling_grade"] = "B"
    up["funneling_ref"] = "test control: brief 17 CB noise funneling switch"
    cfg["uplink"] = up
    path = tmp_path / name
    path.write_text(json.dumps(cfg, indent=1))
    return str(path)


def _pmf(tmp_path, tag, extra, config_path, floor="rect"):
    out = tmp_path / ("pmf_%s.json" % tag)
    env = dict(os.environ)
    env["ROMTOOL_CONFIG"] = config_path
    env.pop("PYTHONPATH", None)
    cmd = [sys.executable, "-I", PMF, os.path.join(REF13, "%s.json" % floor)] + _BASE_ARGS + \
        list(extra) + ["--out", str(out)]
    rc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                        timeout=1800, env=env)
    if rc.returncode == 0:
        return rc, json.loads(out.read_text())
    return rc, None


# ---------------------------------------------------- 1. byte-identical off

@pytest.mark.parametrize("floor_name,tag,args", [
    ("rect", "rect", []),
    ("l", "l", ["--seed", "spread"])])
def test_uplink_off_output_unchanged_on_the_reference_floors(tmp_path, floor_name,
                                                             tag, args):
    ref = json.load(open(os.path.join(REF17, "pmf_uplink_off_ref_%s.json" % tag)))
    rc, fresh = _pmf(tmp_path, tag, args, DEFAULT_CONFIG, floor=floor_name)
    assert fresh is not None, rc
    assert fresh == ref
    assert all("ul_" not in k for k in fresh["rows"][0])


# ------------------------------------------------------------- 2. funneling

def test_funneling_doubling_m_moves_both_numbers_by_3_0103(tmp_path):
    """The same engine call with M = 4 and M = 2 (floors 12 and 6, both
    with --sectors 3): the recorded system NF moves by exactly
    10*log10(2) = 3.0103 dB and the per-band uplink maximum path loss by the
    same amount in the other direction."""
    cfg = _ul_config(tmp_path, remote_nf_db=8.0, name="ul_config_m4.json")
    _rc, d4 = _pmf(tmp_path, "m4", ["--floors", "12", "--uplink", "on",
                                    "--sectors", "3"], cfg)
    assert d4 is not None, d4
    _rc, d2 = _pmf(tmp_path, "m2", ["--floors", "6", "--uplink", "on",
                                    "--sectors", "3"],
                   _ul_config(tmp_path, remote_nf_db=8.0, name="ul_config_m2.json"))
    assert d2 is not None, d2
    r4 = next(r for r in d4["rows"] if r["k_fit"] >= 1 and r["nf_m"] is not None)
    r2 = next(r for r in d2["rows"] if r["k_fit"] >= 1 and r["nf_m"] is not None)
    assert r4["nf_m"] == 4 and r4["remotes_bldg"] == 12
    assert r2["nf_m"] == 2 and r2["remotes_bldg"] == 6
    # the recorded NF is the remote figure plus 10*log10(M), exactly
    assert r4["system_nf_db"] == pytest.approx(8.0 + 10.0 * math.log10(4), abs=0.02)
    assert r2["system_nf_db"] == pytest.approx(8.0 + 10.0 * math.log10(2), abs=0.02)
    nf_delta = r4["system_nf_db"] - r2["system_nf_db"]
    pl_delta = r4["ul_max_pl_db"]["B2_1900"] - r2["ul_max_pl_db"]["B2_1900"]
    assert nf_delta == pytest.approx(3.0102999566, abs=0.02)
    assert pl_delta == pytest.approx(-3.0102999566, abs=0.02)


def test_funneling_same_m_fixed_nf_shift(tmp_path):
    """A fixed 3 dB move of the remote figure at the same M shifts the
    recorded NF and the uplink maximum path loss by that same 3 dB."""
    _rc, d8 = _pmf(tmp_path, "s8", ["--uplink", "on", "--sectors", "1"],
                   _ul_config(tmp_path, remote_nf_db=8.0, name="ul_config_8.json"))
    _rc, d11 = _pmf(tmp_path, "s11", ["--uplink", "on", "--sectors", "1"],
                    _ul_config(tmp_path, remote_nf_db=11.0, name="ul_config_11.json"))
    assert d8 is not None and d11 is not None, (d8, d11)
    r8 = next(r for r in d8["rows"] if r["k_fit"] >= 1 and r["nf_m"] is not None)
    r11 = next(r for r in d11["rows"] if r["k_fit"] >= 1 and r["nf_m"] is not None)
    assert r8["nf_m"] == r11["nf_m"] == 3
    assert (r11["system_nf_db"] - r8["system_nf_db"]) == pytest.approx(3.0, abs=0.02)
    assert (r11["ul_max_pl_db"]["B2_1900"]
            - r8["ul_max_pl_db"]["B2_1900"]) == pytest.approx(-3.0, abs=0.02)


# ------------------------------------------------- 3. the uplink limits

def test_a_floor_where_the_uplink_limits(tmp_path):
    """remote NF 60 dB (test control) with funneling on: the design row's
    NF 64.77 dB pushes the uplink map far below the downlink; the row fails
    on ul_ok and reports limiting: uplink while the downlink coverage itself
    is well above the target."""
    cfg = _ul_config(tmp_path, remote_nf_db=60.0, name="ul_config_60.json")
    rc, d = _pmf(tmp_path, "ulim", ["--nmin", "2", "--uplink", "on",
                                    "--sectors", "1"], cfg)
    assert d is not None, rc
    assert d["rows"][0]["cov_at_port"] == 99.9          # the downlink passes
    row = d["rows"][0]
    assert row["ul_cov_min"] < 98.0
    assert row["ul_ok"] is False
    assert row["limiting"] == "uplink"
    assert row["confirmed"] is False                     # the design loses the row
    assert row["ul_max_pl_db"]["B2_1900"] == pytest.approx(67.77, abs=0.5)
    assert row["nf_m"] == 3
    assert row["system_nf_db"] == pytest.approx(60.0 + 10.0 * math.log10(3), abs=0.2)


# ------------------------------------- 4. the unchanged formula itself

def test_uplink_max_path_loss_db_returns_the_same_values():
    from romtool.physics import uplink_max_path_loss_db
    u = {"handset_tx_dbm": 23.0, "edge_rbs": 6, "rb_bw_hz": 180000.0,
         "ul_sinr_db": 0.0, "system_noise_figure_db": 20.0, "margin_db": 0.0}
    want = (23.0 - 10.0 * math.log10(6.0) + 2.0 - 5.0
            - (-174.0 + 10.0 * math.log10(180000.0) + 20.0 + 0.0))
    assert want == pytest.approx(113.667, abs=0.01)
    assert uplink_max_path_loss_db(u, 2.0, 5.0) == pytest.approx(want)
    # a 3.0103 dB (M doubling) move of the NF input lowers the result exactly 3.0103
    assert uplink_max_path_loss_db(dict(u, system_noise_figure_db=20.0 + 3.0102999566),
                                   2.0, 5.0) == pytest.approx(want - 3.0102999566)
    # the other controls behave as before
    assert uplink_max_path_loss_db(dict(u, margin_db=3.0), 2, 5) == pytest.approx(want - 3)
    assert uplink_max_path_loss_db(dict(u, ul_sinr_db=7.0), 2, 5) == pytest.approx(want - 7)
    assert uplink_max_path_loss_db(dict(u, edge_rbs=60), 2, 5) == pytest.approx(want - 10)
    with pytest.raises(ValueError):
        uplink_max_path_loss_db(dict(u, edge_rbs=0))
