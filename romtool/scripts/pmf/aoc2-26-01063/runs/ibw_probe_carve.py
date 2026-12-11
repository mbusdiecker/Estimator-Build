import io, zipfile, zlib, os, re
data = open("aoc.ibw", "rb").read()
z = zipfile.ZipFile(io.BytesIO(data[19439300:19480000]))
for n in ("manifest.json", "Unorganized/OutdoorDataSerializationSettings"):
    print("===", n, "===")
    print(z.read(n).decode("utf-8", "replace")[:700])
d = z.read("Unorganized/CentralizedArchiveData")
print("CentralizedArchiveData head:", d[:60].hex(), repr(d[:80]))
d2 = z.read("Unorganized/Calculations/Backup/Data.bin")
print("Calculations/Backup/Data.bin head:", d2[:60])
# raw deflate scan
cands = [m.start() for m in re.finditer(b"\x78[\x01\x5e\x9c\xda\xbb\xf9]", data)]
print("scanning", len(cands), "raw-deflate candidates")
hits = []
for off in cands:
    try:
        out = zlib.decompressobj(-15).decompress(data[off:off+3000000], 8000000)
        if len(out) > 1000:
            hits.append((off, len(out), out[:64]))
    except Exception:
        pass
print("raw-deflate hits:", len(hits))
for off, ln, head in hits[:25]:
    print("  off", off, "len", ln, "head", head[:56])
    open("aoc_defl_%d.bin" % off, "wb").write(
        zlib.decompressobj(-15).decompress(data[off:off+3000000], 20000000))
# png/jpeg carve points
pngs = [m.start() for m in re.finditer(b"\x89PNG\r\n\x1a\n", data)]
jpgs = [m.start() for m in re.finditer(b"\xff\xd8\xff", data)]
print("PNG starts:", pngs[:10], "count", len(pngs))
print("JPG starts:", len(jpgs))
os.makedirs("aoc_img", exist_ok=True)
from PIL import Image
for i, off in enumerate(pngs):
    end = data.find(b"IEND", off)
    if end > 0:
        blob = data[off:end+8]
        try:
            im = Image.open(io.BytesIO(blob)); im.load()
            im.save("aoc_img/png_%02d_off%d_size%dx%d.png" % (i, off, im.width, im.height))
            print("png", i, off, im.size)
        except Exception as e:
            print("png", i, off, "unreadable", e)
