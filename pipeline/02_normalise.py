"""Merge both houses into data/questions.parquet + data/questions.csv.gz, and write data/report.json.

  python pipeline/02_normalise.py            # full data from data/raw (run 01_download.py first)
  python pipeline/02_normalise.py --sample   # the few hundred rows in data/sample
"""
import argparse, collections, csv, glob, gzip, html, io, json, re
from pathlib import Path
import pyarrow as pa, pyarrow.parquet as pq

DATA = Path(__file__).resolve().parent.parent / "data"
SCHEMA = pa.schema([
    ("id", pa.string()), ("house", pa.string()), ("lok", pa.int32()), ("session", pa.int32()), ("qno", pa.int32()),
    ("type", pa.string()), ("date", pa.string()), ("subject", pa.string()), ("ministry", pa.string()),
    ("ministry_original", pa.string()), ("members", pa.list_(pa.string())), ("party", pa.string()),
    ("schemes", pa.list_(pa.string())), ("question_text", pa.string()), ("answer_text", pa.string()),
    ("lang", pa.string()), ("has_text", pa.bool_()), ("legacy_font", pa.bool_()), ("pdf_url", pa.string()), ("source", pa.string()),
])
SOURCE = {"LS": "opensansad/lok-sabha-qa", "RS": "anudit/rajyasabha-qa"}

# ---------- text ----------
TAGS = re.compile(r"<!--.*?-->|</?(?:p|br|div|span|b|i|u|strong|em|table|tr|td|th|tbody)\b[^>]*>", re.S | re.I)
ANSWER = re.compile(r"\bA ?N ?S ?W ?E ?R\b(?!ED)")           # upper case heading only
LEGACY = re.compile(r"[¼½¾]|\bj\{kk\b|\bea=h\b|ea=ky;")        # Hindi in pre-Unicode fonts

def clean(s):
    if not s: return ""
    s = html.unescape(TAGS.sub(" ", s)).replace("\x00", "").replace("\r", "\n")
    s = re.sub(r"[ \t ]+", " ", s)
    return re.sub(r" ?\n[ \n]*\n", "\n\n", s).strip()

def squash(s): return re.sub(r"\s+", " ", s or "").strip()

def language(s):
    """'en', 'hi', or None when there is nothing readable (the RS 'hindi' column is often English, or stray digits)."""
    deva = len(re.findall(r"[ऀ-ॿ]", s)); latin = len(re.findall(r"[A-Za-z]", s))
    if deva >= 80 and deva > latin: return "hi"
    words = len(re.findall(r"\b(?:the|of|and|to|in|is|whether|for|be|are|by)\b", s, re.I))
    return "en" if latin >= 60 and words >= 5 else None

def split_qa(s):
    """Question and answer, split at the ANSWER heading. Whole text goes in the answer if there is no heading."""
    start = re.search(r"pleased to state", s, re.I)
    m = ANSWER.search(s, start.end() if start else 0)
    return (s[:m.start()].strip(), s[m.start():].strip()) if m else ("", s)

# ---------- input ----------
def rows(house, sample):
    if sample:
        for f in sorted(glob.glob(str(DATA / f"sample/{house}/*.json"))):
            for r in json.load(open(f))["rows"]: yield r["row"]
    else:
        files = sorted((DATA / f"raw/{house}").rglob("*.parquet"))
        if not files: raise SystemExit(f"no parquet files in data/raw/{house}: run 01_download.py first")
        for f in files:
            if ".cache" in f.parts: continue
            for b in pq.ParquetFile(f).iter_batches(500): yield from b.to_pylist()

def from_ls(r):
    q, a = clean(r["question_text"]), clean(r["answer_text"])
    if not a: q, a = split_qa(q or clean(r["full_text"]))
    url = squash(r["pdf_url"])
    return dict(id=r["id"], house="LS", lok=r["lok_no"], session=r["session_no"], qno=r["ques_no"], type=r["type"].strip().lower(),
                date=str(r["date"])[:10], subject=squash(r["subject"]), ministry_original=squash(r["ministry"]),
                members=[squash(m) for m in r["members"] or [] if squash(m)], question_text=q, answer_text=a,
                pdf_url=url if url.startswith("http") else None)

def from_rs(r):
    text = ""
    for col in ("english", "hindi"):                  # a column counts only if it holds readable text
        t = clean(r[col])
        if language(t): text = t; break
    q, a = split_qa(text) if text else ("", "")
    return dict(id=f"RS-{r['qslno']}", house="RS", lok=None, session=r["ses_no"], qno=r["qno"], type=r["qtype"].strip().lower(),
                date=str(r["adate"])[:10], subject=squash(r["qtitle"]), ministry_original=squash(r["min_name"]),
                members=[squash(r["name"])] if squash(r["name"]) else [], question_text=q, answer_text=a, pdf_url=None)

# ---------- the site's party / scheme tags ----------
def norm(s): return re.sub(r"[^a-z0-9ऀ-ॿ]+", "", (s or "").lower())

def site_index(house, sample):
    base = DATA / ("sample" if sample else "raw") / "site" / house
    meta = json.loads((base / "meta.json").read_bytes())
    scheme = {s["id"]: s["name"] for s in meta["schemes"]}; ministry = {m["slug"]: m["name"] for m in meta["ministries"]}
    idx, dup = {}, set()
    for slug, name in ministry.items():
        f = base / f"{slug}.json.gz"
        if not f.exists(): continue
        b = f.read_bytes()
        for r in json.loads(gzip.decompress(b) if b[:2] == b"\x1f\x8b" else b):
            d = str(r[4]); key = (r[1] or None, r[2], "unstarred" if r[3] else "starred", r[9], f"{d[:4]}-{d[4:6]}-{d[6:]}", norm(r[5]))
            if key in idx: dup.add(key)
            idx[key] = (name, r[7] or None, [scheme[t] for t in r[8]])
    for k in dup: del idx[k]                          # ambiguous: better no tag than a wrong one
    return idx

def key_of(q): return (q["lok"], q["session"], q["type"], q["qno"], q["date"], norm(q["subject"]))

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--sample", action="store_true"); sample = ap.parse_args().sample
    report = {}
    with pq.ParquetWriter(DATA / "questions.parquet", SCHEMA, compression="zstd") as out, \
         gzip.open(DATA / "questions.csv.gz", "wt", encoding="utf-8", newline="", compresslevel=6) as cf:
        w = csv.DictWriter(cf, SCHEMA.names); w.writeheader()
        for house, conv in (("ls", from_ls), ("rs", from_rs)):
            idx = site_index(house, sample); n = collections.Counter()
            # pass 1: which current ministry name does the site use for each original label? (covers rows with no match)
            votes = collections.defaultdict(collections.Counter)
            if idx:
                for r in meta_rows(house, sample):
                    hit = idx.get(r["key"])
                    if hit: votes[r["ministry"]][hit[0]] += 1
            group = {k: c.most_common(1)[0][0] for k, c in votes.items()}
            seen, buf = set(), []
            def flush():
                if not buf: return
                out.write_table(pa.Table.from_pylist(buf, SCHEMA))
                for q in buf: w.writerow({**q, "members": "; ".join(q["members"]), "schemes": "; ".join(q["schemes"])})
                buf.clear()
            for r in rows(house, sample):
                n["source_rows"] += 1; q = conv(r)
                if q["id"] in seen: n["duplicates_dropped"] += 1; continue
                seen.add(q["id"])
                hit = idx.get(key_of(q)); mo = q["ministry_original"]
                q["ministry"] = hit[0] if hit else group.get(mo) or mo.title().replace(" And ", " and ").replace(" Of ", " of ")
                q["party"], q["schemes"] = (hit[1], hit[2]) if hit else (None, [])
                body = q["question_text"] + "\n" + q["answer_text"]
                q["lang"] = language(body); q["has_text"] = q["lang"] is not None
                q["legacy_font"] = bool(LEGACY.search(body)); q["source"] = SOURCE[q["house"]]
                n["kept"] += 1; n["site_matched"] += bool(hit); n["no_text"] += not q["has_text"]; n[f"lang_{q['lang']}"] += 1
                n["legacy_font"] += q["legacy_font"]; n["split_qa"] += bool(q["question_text"] and q["answer_text"])
                buf.append({k: q[k] for k in SCHEMA.names})
                if len(buf) >= 2000: flush()
            flush(); report[house] = dict(n); print(house, dict(n), flush=True)
    (DATA / "report.json").write_text(json.dumps(report, indent=1))

def meta_rows(house, sample):
    """Light pass over metadata columns only."""
    cols = {"ls": ["lok_no", "session_no", "type", "ques_no", "date", "subject", "ministry"],
            "rs": ["ses_no", "qtype", "qno", "adate", "qtitle", "min_name"]}[house]
    def it():
        if sample: yield from rows(house, True); return
        for f in sorted((DATA / f"raw/{house}").rglob("*.parquet")):
            if ".cache" in f.parts: continue
            for b in pq.ParquetFile(f).iter_batches(5000, columns=cols): yield from b.to_pylist()
    for r in it():
        if house == "ls": k = (r["lok_no"], r["session_no"], r["type"].strip().lower(), r["ques_no"], str(r["date"])[:10], norm(squash(r["subject"]))); m = r["ministry"]
        else: k = (None, r["ses_no"], r["qtype"].strip().lower(), r["qno"], str(r["adate"])[:10], norm(squash(r["qtitle"]))); m = r["min_name"]
        yield {"key": k, "ministry": squash(m)}

if __name__ == "__main__":
    main()
