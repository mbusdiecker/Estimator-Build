        # the folded near-far verdict on the floor-plan chain (owner build
        # 2026-11-28): the near arrival is the radio under the nearest
        # antenna (eirp_ue minus the 1.5 m air loss, the grid-chain
        # convention: eirp_ue - port + ring_level), the far requirement is
        # the worst-cell gain solve above. AGC check: the near signal times
        # the required gain must stay under the composite cap with the 5 dB
        # operating margin; the critical per-antenna area is where the
        # headroom reaches zero. Both the zero-branch and the DL-balanced
        # (the band's own spread as the equalization) cases emit.
        f0 = float((b or {}).get("freq_mhz", 772.0))
        ring_lvl = args.port - (32.45 + 20.0 * math.log10(f0)
                                + 20.0 * math.log10(0.0015))
        near_arr_fp = eirp_ue - args.port + ring_lvl
        spread_b = spread if spread is not None else 0.0
        near_out0 = near_arr_fp + args.ul_gain
        near_out_b = (near_arr_fp - spread_b) + args.ul_gain
        def _crit_area(h):
            if fl_area0 <= 0:
                return None
            return round(fl_area0 * (10.0 ** (h / 10.0)), 0)
        h0 = args.ul_out_cap_db - 5.0 - near_out0
        hb = args.ul_out_cap_db - 5.0 - near_out_b
        near_line = None
        if max_in is not None:
            near_line = max_in - 5.0
        fold_fp = {
            "near_arrival_bda_dbm": round(near_arr_fp, 2),
            "far_gain_required_db": round(args.ul_gain, 1),
            "donor_target_dbm": round(target_arr, 2),
            "near_out_unbalanced_dbm": round(near_out0, 2),
            "gain_ceiling_headroom_unbalanced_db": round(h0, 1),
            "critical_antenna_area_unbalanced_sqft": _crit_area(h0),
            "equalization_db": round(spread_b, 1),
            "near_out_balanced_dbm": round(near_out_b, 2),
            "gain_ceiling_headroom_balanced_db": round(hb, 1),
            "critical_antenna_area_balanced_sqft": _crit_area(hb),
            "gain_ceiling_ok_balanced": bool(hb >= 0),
            "near_threshold_line_dbm": near_line,
            "near_threshold_ok_balanced": (bool(near_arr_fp - spread_b <= near_line)
                                           if near_line is not None else None)}
