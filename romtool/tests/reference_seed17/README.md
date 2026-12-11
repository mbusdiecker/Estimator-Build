Reference runs for tests/test_uplink_pmf.py (brief 17 Part CC).

- pmf_uplink_off_ref_rect.json / pmf_uplink_off_ref_l.json: the pmf.py runs
  captured BEFORE the brief 17 edits (2026-12-01), from the current
  scripts/pmf/pmf.py with the --uplink-off path:
    rect:  TESTOEM 16.0 --ports 1 --kmax 2 --nmin 1 --nmax 2 --cov 98
           --res 2.0 --floors 3 --bands B2_1900 --span 20 (--seed even)
    l:     the same args plus --seed spread (the spread seed on the l floor)
  floors from tests/reference_seed13 (rect.json, l.json), temp config
  config/default.json through ROMTOOL_CONFIG. The test replays the same
  commands with --uplink off and compares the parsed JSON for equality;
  byte-identical output for --uplink off keeps every pre-brief-17 run valid.
