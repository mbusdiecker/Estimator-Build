"""Pure-Python RF math for ROMtool.

- FSPL sanity model (free space, dB).
- ITU-R P.1238 indoor path loss model:
      PL = 20*log10(f_MHz) + N*log10(d_m) + Lf*n_floors - 28
  with N per environment (office 30 / commercial 22 / residential 28 by
  default config) and Lf floor penetration loss (dB/floor, config).
- Wall-crossing loss with ITU-R P.2040-style frequency scaling: tabulated loss
  values are referenced at wall_loss_ref_mhz (default 2000 MHz) and scaled
  linearly in the log-frequency domain:
      loss(f) = loss(ref) * log10(f)/log10(ref)
- Composite signal levels by linear (mW-domain) power summation.
- Uplink maximum path loss for a DAS antenna branch (handset -> antenna).
"""

import math


def fspl_db(d_m, f_mhz):
    """Free-space path loss in dB for distance in meters, frequency in MHz.

    Anchors from the SPEC: FSPL(1 m, 2000 MHz) ~= 38.5 dB, FSPL(10 m, 1900 MHz) ~= 58 dB.
    """
    if f_mhz <= 0:
        raise ValueError("frequency must be positive")
    d = float(d_m)
    if d <= 0:
        raise ValueError("distance must be positive")
    return 20.0 * math.log10(d) + 20.0 * math.log10(f_mhz) - 27.55


def itu_p1238_pl_db(f_mhz, d_m, n_exponent, n_floors, floor_loss_db):
    """ITU-R P.1238 indoor path loss (dB).

    n_floors is the number of floor separations between transmitter and the
    prediction point (0 = same floor). Distances below 1 cm are clamped to
    1 cm so log10 stays finite.
    """
    if f_mhz <= 0:
        raise ValueError("frequency must be positive")
    d = max(float(d_m), 0.01)
    return (
        20.0 * math.log10(f_mhz)
        + n_exponent * math.log10(d)
        + float(floor_loss_db) * n_floors
        - 28.0
    )


def scale_wall_loss_db(loss_ref_db, f_mhz, ref_mhz=2000.0):
    """Scale a tabulated (at ref_mhz) wall penetration loss to f_mhz.

    Linear in the log-frequency domain per the SPEC's P.2040-curve rule:
    the dB value is proportional to log10(f). A material tabulated at 15 dB
    for 2 GHz evaluates to 15*log10(700)/log10(2000) ~= 12.9 dB at 700 MHz,
    which tracks the published P.2040 curves for common materials.
    """
    if f_mhz <= 0:
        raise ValueError("frequency must be positive")
    loss_ref_db = float(loss_ref_db)
    if loss_ref_db == 0.0:
        return 0.0
    return loss_ref_db * math.log10(f_mhz) / math.log10(float(ref_mhz))


def material_wall_loss_db(material, f_mhz, ref_mhz=2000.0):
    """Wall penetration loss (dB) of one `wall_materials` entry at f_mhz.

    When the entry carries `loss_table_mhz_db` ([frequency MHz, dB per
    crossing] points, the iBwave material tables), the value interpolates
    linearly in the log10-frequency domain between the table points and
    clamps to the end values outside the table range; this is exactly the
    interpolation scripts/pmf/ibwloss.py applies to the drywall -1 sentinel.
    Without a table the reference loss_db scales to f_mhz (P.2040-style,
    log-frequency linear) at ref_mhz.
    """
    if f_mhz <= 0:
        raise ValueError("frequency must be positive")
    table = (material or {}).get("loss_table_mhz_db")
    if not table:
        return scale_wall_loss_db(float((material or {}).get("loss_db", 0.0)),
                                  f_mhz, ref_mhz)
    pts = sorted((float(f), float(d)) for f, d in table)
    lf = math.log10(float(f_mhz))
    if lf <= math.log10(pts[0][0]):
        return pts[0][1]
    if lf >= math.log10(pts[-1][0]):
        return pts[-1][1]
    for (f0, d0), (f1, d1) in zip(pts, pts[1:]):
        if math.log10(f0) <= lf <= math.log10(f1):
            t = (lf - math.log10(f0)) / (math.log10(f1) - math.log10(f0))
            return d0 + t * (d1 - d0)
    return pts[-1][1]


def material_calibration_db(config, material_name):
    """Flat dB offset (config physics_loss.material_calibration_db[material]).

    Applied wherever the engine reads per-material wall loss (brief 10 Part
    AE0): the drywall entry makes the engine read the fitted 3.87 dB per wall
    at 2145 MHz everywhere, on every frequency, on top of the unchanged
    wall_materials table. Returns 0.0 when the calibration is absent for the
    material, when config carries none, or when the entry is not a number
    (the dict also carries a ref key).
    """
    cal = ((config or {}).get("physics_loss") or {}).get("material_calibration_db") or {}
    off = cal.get(material_name)
    if off is None:
        return 0.0
    try:
        return float(off)
    except (TypeError, ValueError):
        return 0.0


def material_wall_loss_db_cal(material_name, material, f_mhz, config, ref_mhz=None):
    """material_wall_loss_db plus the material's flat calibration offset.

    The engine-side read of per-material wall loss: the table (or loss_db
    scaling) value plus physics_loss.material_calibration_db for the material
    name, a flat dB offset at every frequency (the drywall fit sits on the
    Westell COST 231 map of Sugar House 26-01038 floor 4, report 9 AD.2).
    ref_mhz falls back to config wall_loss_ref_mhz (default 2000) like the
    other engine readers.
    """
    ref = float(ref_mhz) if ref_mhz is not None else float(
        ((config or {}).get("wall_loss_ref_mhz")) or 2000.0)
    return (material_wall_loss_db(material, f_mhz, ref)
            + material_calibration_db(config, material_name))


def vertical_pattern_db(phi_deg, v_bw_deg, tilt_deg=0.0, sla_db=30.0):
    """Vertical pattern loss (dB, <= 0) at the ray's angle below the horizon.

    The 3GPP TR 38.901 Table 7.3-1 form with the tilt written below the
    horizon angle: A_v(theta) = -min(12 ((theta - 90 - tilt) / v_bw)^2, SLA_v),
    theta measured from zenith, so theta - 90 = phi is the ray angle below
    the horizon (negative above it) from a ceiling antenna. phi 0 (horizon)
    gives 0 (peak gain); directly below with v_bw 80 gives -12*(90/80)^2 =
    -15.19 dB; the loss clamps at sla_db. Callers pass the antenna spec's
    v_bw_3db_deg / downtilt_deg; a caller with no v_bw field must not call
    this (antennas without the field keep the peak gain in every direction).
    """
    if float(v_bw_deg) <= 0:
        raise ValueError("v_bw_3db_deg must be > 0")
    x = (float(phi_deg) - float(tilt_deg)) / float(v_bw_deg)
    return -min(12.0 * x * x, float(sla_db))


def antenna_height_above_plane_m(floor, config, dv_m=0.0):
    """Antenna height (m) above the receiver plane on its own floor.

    The antenna is ceiling-mounted: the ceiling height is the zone ceiling
    where the antenna sits in one (dv_m is that zone's height offset over
    autoplace.floor_height_m, from zones.height_offset_fn), else the floor's
    ceiling_height_m, else autoplace.floor_height_m. The receiver plane is
    vertical_pattern.receiver_height_m above the floor (Matt 2026-11-30: the
    iBwave prediction plane is 1.5 m). Negative ceilings (a zone below the
    old default) are treated as 0 above the plane (the pattern at the
    horizon), not folded onto the formula.
    """
    vp = config.get("vertical_pattern") or {}
    rh = float(vp.get("receiver_height_m", 1.5))
    base = float((config.get("autoplace") or {}).get("floor_height_m", 4.0))
    ceiling = floor.get("ceiling_height_m")
    h = (base + float(dv_m or 0.0)) if ceiling is None else float(ceiling)
    return max(h - rh, 0.0)


def vertical_pattern_for(config, antenna_spec):
    """(v_bw_deg, tilt_deg, sla_db) from an antenna spec + config, or None
    when the spec carries no v_bw_3db_deg (the antenna behaves as today)."""
    if not isinstance(antenna_spec, dict):
        return None
    v_bw = antenna_spec.get("v_bw_3db_deg")
    if v_bw is None:
        return None
    vp = config.get("vertical_pattern") or {}
    return (float(v_bw), float(antenna_spec.get("downtilt_deg") or 0.0),
            float(vp.get("sla_db", 30.0)))


def element_pattern_spec(config, el):
    """(v_bw_deg, tilt_deg) for one antenna element from config, or None.

    Explicit v_bw_3db_deg on the element wins; otherwise the config antennas
    spec of the element's antenna_id (pmf runs pass it as a part). Elements
    with no v_bw_3db_deg anywhere keep today's behavior (peak gain in every
    direction). Returns None as well when config is falsy.
    """
    if not config or not isinstance(el, dict):
        return None
    if el.get("v_bw_3db_deg") is not None:
        spec = {"v_bw_3db_deg": el["v_bw_3db_deg"],
                "downtilt_deg": el.get("downtilt_deg") or 0.0}
    elif el.get("antenna_id"):
        spec = (config.get("antennas") or {}).get(el["antenna_id"]) or None
    else:
        return None
    pat = vertical_pattern_for(config, spec)
    if pat is None:
        return None
    return pat[0], pat[1]


def antenna_spec_pattern(config, antenna_id):
    """(v_bw_deg, tilt_deg) of one config antennas entry, or None."""
    return vertical_pattern_for(config, (config.get("antennas") or {}).get(antenna_id))


def dbm_to_mw(dbm):
    return 10.0 ** (float(dbm) / 10.0)


def mw_to_dbm(mw):
    return 10.0 * math.log10(float(mw))


def composite_dbm(dbm_values):
    """Composite level of co-channel contributions: linear (mW) summation.

    Returns None if there are no contributions.
    """
    vals = [float(v) for v in dbm_values if v is not None]
    if not vals:
        return None
    return mw_to_dbm(sum(dbm_to_mw(v) for v in vals))


def uplink_max_path_loss_db(params, antenna_gain_dbi=0.0, l_dist_db=0.0):
    """Uplink maximum path loss (dB) for a DAS antenna branch.

    params carries the config `uplink` values: handset_tx_dbm, edge_rbs,
    rb_bw_hz, ul_sinr_db, system_noise_figure_db, margin_db. A cell-edge
    handset puts handset_tx_dbm - 10*log10(edge_rbs) on the resource blocks it
    transmits on; the antenna must receive one resource block above the noise
    floor -174 dBm/Hz + 10*log10(rb_bw_hz) + system_noise_figure_db plus
    ul_sinr_db, less margin_db, through the same passive distribution loss
    (L_dist) the downlink sees:

        UL max PL = handset_tx_dbm - 10*log10(edge_rbs) + antenna_gain_dbi
                    - L_dist - (-174 + 10*log10(rb_bw_hz)
                                + system_noise_figure_db + ul_sinr_db)
                    - margin_db
    """
    handset = float(params.get("handset_tx_dbm", 23.0))
    rbs = float(params.get("edge_rbs", 6.0))
    rb_bw = float(params.get("rb_bw_hz", 180000.0))
    sinr = float(params.get("ul_sinr_db", 0.0))
    nf = float(params.get("system_noise_figure_db", 20.0))
    margin = float(params.get("margin_db", 0.0))
    if handset < 0:
        raise ValueError("uplink.handset_tx_dbm must be >= 0")
    if rbs < 1 or rb_bw <= 0:
        raise ValueError("uplink.edge_rbs must be >= 1 and rb_bw_hz > 0")
    return (handset - 10.0 * math.log10(rbs) + float(antenna_gain_dbi)
            - float(l_dist_db)
            - (-174.0 + 10.0 * math.log10(rb_bw) + nf + sinr)
            - margin)
