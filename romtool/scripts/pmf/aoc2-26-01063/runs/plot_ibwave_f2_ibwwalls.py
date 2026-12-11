"""Brief 18b: engine-vs-iBwave PNG for the ibwwalls 12-antenna run (Part EB).

Reads runs/ibwave_f2_ibwwalls_engine_map.json (both reflgain states) and
paints the engine's reflgain-on map in the iBwave legend colors, two rows
(reflgain on / off), beside Matt's screenshot -- same convention as brief
18's runs/ibwave_f2_engine_vs_ibwave.png (not edited).

Output: runs/ibwave_f2_ibwwalls_engine_vs_ibwave.png
"""
import json
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE_JSON = os.path.join(HERE, "ibwave_f2_ibwwalls_engine_map.json")
BINS_JSON = os.path.join(HERE, "ibwave_f2_ibwave_bins.json")
OUT_PNG = os.path.join(HERE, "ibwave_f2_ibwwalls_engine_vs_ibwave.png")


def main():
    eng = json.load(open(ENGINE_JSON))
    bins = json.load(open(BINS_JSON))
    gw, gh = eng["grid"]["cols"], eng["grid"]["rows"]
    mask_rows = eng["in_outline_mask"]
    mask = [[c == "1" for c in row] for row in mask_rows]

    THRESH = bins["legend"]["rows_thresholds_dbm"]
    chips = bins["legend"]["chip_colors_12"]
    charc = [38, 38, 38]

    def color_of(v):
        if v is None or v <= THRESH[12]:
            return (225, 225, 225)
        for k in range(12):
            if v > THRESH[k + 1]:
                c = chips[k]
                if k == 11:
                    c = charc
                return tuple(int(x) for x in c)
        return (225, 225, 225)

    def render(rsrp):
        img = Image.new("RGB", (gw, gh))
        px = img.load()
        for r in range(gh):
            for c in range(gw):
                if not mask[r][c]:
                    px[c, r] = (225, 225, 225)
                else:
                    px[c, r] = color_of(rsrp[r][c])
        return img

    shot = Image.open(bins["source"]["screenshot"]).convert("RGB")
    shot_small = shot.resize((shot.size[0] // 2, shot.size[1] // 2))

    h0 = max(gh * 6, shot_small.size[1])
    panels = []
    labels = []
    for state in ("reflgain_on", "reflgain_off"):
        rsrp = eng["results"][state]["rsrp_grid"]
        img = render(rsrp)
        scale = h0 / gh
        big = img.resize((int(gw * scale), h0), Image.NEAREST)
        panels.append(big)
        labels.append("Engine map, ibw walls, %s (shift %s)" %
                      (state, "n/a"))

    Wp = panels[0].size[0] + panels[1].size[0] + shot_small.size[0] + 60
    Hp = h0 + 46
    canvas = Image.new("RGB", (Wp, Hp), (255, 255, 255))
    x = 10
    canvas.paste(panels[0], (x, 34)); x += panels[0].size[0] + 20
    canvas.paste(panels[1], (x, 34)); x += panels[1].size[0] + 20
    canvas.paste(shot_small, (x, 34))
    d = ImageDraw.Draw(canvas)
    d.text((10, 8), "Engine (reflgain ON), iBwave walls, AOC2 f2 AWS 2100", fill=(20, 20, 20))
    d.text((panels[0].size[0] + 30, 8), "Engine (reflgain OFF)", fill=(20, 20, 20))
    d.text((x, 8), "Matt's iBwave legend render (screenshot)", fill=(20, 20, 20))
    d.text((10, Hp - 22),
           "gray = outside outline/no data | colors = iBwave legend chips | "
           "brief 18b Part EB, aoc2_f2_walls_ibw.json", fill=(20, 20, 20))
    canvas.save(OUT_PNG)
    print("wrote " + OUT_PNG)


if __name__ == "__main__":
    main()
