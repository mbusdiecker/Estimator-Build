Reference runs for tests/test_seed_nested.py (brief 13 Part AO).

- rect.json / l.json: the two small synthetic floors (rectangle outline in a
  400 x 100 px canvas, L outline in a 200 x 200 px canvas, ppm 10, no walls).
- pmf_even_ref.json / pmf_spread_ref.json: the pre-brief-13 pmf.py runs these
  reference tests compare against (TESTOEM 16.0 dBm, ports 1, kmax 2, nmax 2,
  cov 50, res 2.0, the command of tests/test_seed_modes.py). Captured 08:41 on
  2026-12-01, between the sibling brief 13 attempt's pmf wiring (08:39) and
  its removal, so both carry that attempt's one extra top-level key
  "nudge_frac" (0.25). The sibling changed nothing else on the even and
  spread paths, so the clean copies below are the true pre-brief-13 output:
- pmf_even_ref_clean.json / pmf_spread_ref_clean.json: the refs with
  nudge_frac stripped. Byte-identical to the current pmf.py (post-brief-13
  edits) with --seed even / --seed spread: verified 08:50, 2026-12-01.
- sibling_brief13_backup/: the five files of the first brief 13 attempt
  (seed_modes.py, pmf.py, test_seed_nested.py, run_nested.py,
  make_nested_layouts.py) kept for the review. Its algorithm (free grid
  point farthest from the nearest antenna, Voronoi-mean nudge by
  --nudge-frac) does not match brief 13 Part AN (hex lattice centers
  sqrt(3)*r apart, radius from the engine's link budget, nudge to the
  outline setback sqrt(3)/2*r, flag --nudge edge|off), and its run JSONs
  cannot record circle_r_m / nudge_max_m, so it was replaced.
