import re, zlib, struct
data = open("aoc.ibw", "rb").read()
print("size", len(data))
# appended or inner zip?
idxs = []
start = 0
while True:
    i = data.find(b"PK\x03\x04", start)
    if i < 0: break
    idxs.append(i); start = i + 1
print("PK34 local headers:", len(idxs), idxs[:20])
eos = data.find(b"PK\x05\x06")
print("EOCD at:", eos)
# gzip magic
g = [m.start() for m in re.finditer(b"\x1f\x8b\x08", data)]
print("gzip magics:", len(g), g[:20])
# zlib magics (78 01/9c/da/5e/bb/f9)
z = [m.start() for m in re.finditer(b"\x78[\x01\x5e\x9c\xda\xbb\xf9]", data)]
print("zlib candidates:", len(z), z[:20])
ok = 0
for off in z[:4000]:
    try:
        d = zlib.decompressobj()
        out = d.decompress(data[off:off+200000])
        if len(out) > 500 and out[:1] in (b"<", b"{", b"X", b"\r", b"\n", b" "):
            print("  zlib at", off, "first:", out[:80])
            ok += 1
            if ok > 8: break
    except Exception:
        pass
print("plausible zlib decodes:", ok)
# strings probe
strs = re.findall(rb"[\x20-\x7e]{12,}", data[:6000000])
seen = {}
for s in strs:
    u = s.decode("ascii")
    seen.setdefault(u.split(",")[0][:46], 0)
    seen[u.split(",")[0][:46]] += 1
top = sorted(seen.items(), key=lambda kv: -kv[1])[:40]
for k, v in top: print("%6d  %s" % (v, k))
