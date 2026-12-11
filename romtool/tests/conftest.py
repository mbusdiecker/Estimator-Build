import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


@pytest.fixture(scope="session", autouse=True)
def _zero_margin_config(tmp_path_factory):
    """Run the suite on the shipped config with coverage_margin set to 0.

    The engine tests pin antenna counts and autoplace/predict agreement that
    were tuned on raw thresholds; they test mechanics, not the design margin.
    The shipped margin (body loss + fast fading, owner 2026-11-29) has its own
    tests in test_coverage_margin.py, which load DEFAULT_CONFIG_PATH directly."""
    import json
    from romtool.config import DEFAULT_CONFIG_PATH
    with open(DEFAULT_CONFIG_PATH, encoding="utf-8") as fh:
        cfg = json.load(fh)
    cfg["coverage_margin"] = dict(cfg.get("coverage_margin") or {}, body_loss_db=0.0, fast_fading_db=0.0, calibration_db=0.0)
    path = tmp_path_factory.mktemp("cfg") / "test-config-no-margin.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    old = os.environ.get("ROMTOOL_CONFIG")
    os.environ["ROMTOOL_CONFIG"] = str(path)
    yield str(path)
    if old is None:
        os.environ.pop("ROMTOOL_CONFIG", None)
    else:
        os.environ["ROMTOOL_CONFIG"] = old


@pytest.fixture(scope="session")
def client(tmp_path_factory, _zero_margin_config):
    db_file = tmp_path_factory.mktemp("db") / "test-romtool.db"
    os.environ["ROMTOOL_DB"] = str(db_file)
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c
    os.environ.pop("ROMTOOL_DB", None)


@pytest.fixture(scope="module")
def cfg():
    from romtool.config import load_config

    return load_config()
