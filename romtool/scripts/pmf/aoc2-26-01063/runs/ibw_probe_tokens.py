import re, struct
data = open("aoc.ibw", "rb").read()
# 1) header: list all "ObjOffset_*" strings with their byte offsets and neighbors
names = [(m.start(), m.group().decode()) for m in re.finditer(rb"ObjOffset_[A-Za-z]+", data[:20000])]
print("section name hits in header region:")
for off, n in names: print("  %6d %s" % (off, n))
seg = data[:12000]
print("hex around first section-name block (0..400):")
print(seg[:400].hex())
# 2) full-file strings scan for design tokens
tokens = [b"SureCall", b"SURECALL", b"S-3", b"S-6", b"S-9", b"A-8", b"A-9", b"A-10", b"A-11",
          b"A-20", b"A-21", b"A-22", b"A-23", b"A-32", b"A-33", b"A-34", b"A-35",
          b"Verizon", b"VERIZON", b"2100", b"dBi", b"dBm", b"Drywall", b"drywall",
          b"Material", b"Attenuation", b"P.1238", b"MultiWall", b"multiwall", b"Antenna",
          b"AntennaPart", b"Splitter", b"Coaxial", b"Cat5", b"Plenum", b"RSRP", b"Body", b"Load"]
found = {}
for t in tokens:
    c = data.count(t)
    if c: found[t.decode()] = c
print("string token counts (ASCII exact):", found)
# UTF-16 form
found16 = {}
for t in tokens:
    t16 = b"".join(bytes([b, 0]) for b in t)
    c = data.count(t16)
    if c: found16[t.decode()] = c
print("string token counts (UTF-16LE):", found16)
# 3) where S-3 / A-8 / SureCall / 2100 live
for tok in (b"SureCall", b"S-3", b"A-8", b"2100"):
    idxs = [m.start() for m in re.finditer(re.escape(tok), data)][:8]
    print(tok, idxs)
