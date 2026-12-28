#!/usr/bin/env python3
"""Compare TinyASR with the hub's current speech recognition on FLEURS Korean (CC BY 4.0).
Read-only for the hub: it only calls POST /api/voice/transcribe without save_transcript.
usage: tinyasr_eval.py WORKDIR PEERS_TINYASR MODELS [--hub N] ; hub token in env CLAUDE_PEERS_HUB_TOKEN"""
import csv, json, os, random, re, subprocess, sys, tarfile, time, unicodedata, urllib.request
work, program, models = sys.argv[1:4]
hub_n = int(sys.argv[sys.argv.index("--hub") + 1]) if "--hub" in sys.argv else 0
os.makedirs(work, exist_ok=True)
BASE = "https://huggingface.co/datasets/google/fleurs/resolve/main/data/ko_kr/"
for name in ("test.tsv", "audio/test.tar.gz"):
    path = os.path.join(work, os.path.basename(name))
    if not os.path.exists(path):
        urllib.request.urlretrieve(BASE + name, path + ".part"); os.replace(path + ".part", path)
rows = [r for r in csv.reader(open(os.path.join(work, "test.tsv"), encoding="utf-8"), delimiter="\t", quoting=csv.QUOTE_NONE)]
rows = sorted(rows, key=lambda r: r[1]); random.Random(1229).shuffle(rows); rows = rows[:120]
want = {r[1] for r in rows}
with tarfile.open(os.path.join(work, "test.tar.gz")) as tar:
    for m in tar:
        base = os.path.basename(m.name)
        if m.isfile() and base in want and not os.path.exists(os.path.join(work, base)):
            open(os.path.join(work, base), "wb").write(tar.extractfile(m).read())
def norm(s, spaces=False):
    s = unicodedata.normalize("NFKC", s).lower()
    s = "".join(c if c.isalnum() else (" " if c.isspace() or not spaces else " ") for c in s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.split() if spaces else list(s.replace(" ", ""))
def dist(a, b):
    p = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        q = [i]
        for j, y in enumerate(b, 1): q.append(min(p[j] + 1, q[-1] + 1, p[j - 1] + (x != y)))
        p = q
    return p[-1]
def tiny(path):
    t = time.time()
    # one format for both: 16 kHz mono
    wav = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav", "-"], capture_output=True, check=True).stdout
    out = subprocess.run(["nice", "-n", "10", program, "transcribe", "--models", models, "--lang", "ko", "--threads", "2"], input=wav, capture_output=True)
    d = json.loads(out.stdout); return d.get("text", ""), time.time() - t, d.get("audio_ms", 0) / 1000
def hub(path):
    t = time.time()
    req = urllib.request.Request("http://127.0.0.1:7899/api/voice/transcribe?language=ko", data=open(path, "rb").read(), method="POST",
        headers={"Authorization": "Bearer " + os.environ["CLAUDE_PEERS_HUB_TOKEN"], "Content-Type": "audio/wav"})
    d = json.load(urllib.request.urlopen(req, timeout=40)); return d["text"], time.time() - t, d["provider"] + "/" + d["model"]
def total(items):
    out = {}
    for k in ("tiny", "hub"):
        got = [i for i in items if k in i]
        if not got: continue
        ce = sum(dist(norm(i["ref"]), norm(i[k])) for i in got); cn = sum(len(norm(i["ref"])) for i in got)
        we = sum(dist(norm(i["ref"], True), norm(i[k], True)) for i in got); wn = sum(len(norm(i["ref"], True)) for i in got)
        ts = sorted(i[k + "_s"] for i in got)
        out[k] = {"n": len(got), "CER%": round(100 * ce / cn, 2), "WER%": round(100 * we / wn, 2), "median_s": round(ts[len(ts) // 2], 2), "max_s": round(ts[-1], 2), "empty": sum(not i[k] for i in got)}
    return out
items = []
for n, r in enumerate(rows):
    path = os.path.join(work, r[1]); i = {"file": r[1], "ref": r[2]}
    i["tiny"], i["tiny_s"], i["audio_s"] = tiny(path)
    if n < hub_n: i["hub"], i["hub_s"], i["hub_model"] = hub(path)
    items.append(i)
result = {"all": total(items), "same_clips": total([i for i in items if "hub" in i]), "audio_s": round(sum(i["audio_s"] for i in items)), "hub_model": sorted({i["hub_model"] for i in items if "hub_model" in i}),
  "worst_tiny": sorted(([dist(norm(i["ref"]), norm(i["tiny"])) / max(1, len(norm(i["ref"]))), i["ref"], i["tiny"], i.get("hub")] for i in items), key=lambda x: -x[0])[:6],
  "samples": [[i["ref"], i["tiny"], i.get("hub")] for i in items[:5]]}
json.dump(items, open(os.path.join(work, "items.json"), "w"), ensure_ascii=False, indent=1)
print(json.dumps(result, ensure_ascii=False, indent=1))
