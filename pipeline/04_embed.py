"""Embed chunks that have no vector yet. Stop and restart freely.

  python pipeline/04_embed.py check    # is DeepInfra's bge-m3 the same as the one on this machine?
  python pipeline/04_embed.py run      # embed everything via DeepInfra (needs DEEPINFRA_API_KEY)
  python pipeline/04_embed.py run --provider local   # or with the local model server: free, slow on CPU
"""
import argparse, asyncio, os, random, sys, time
import httpx, numpy as np, psycopg

PRICE = 0.01                  # US$ per million tokens for BAAI/bge-m3 on DeepInfra, Dec 2026
CHARS_PER_TOKEN = 3.0         # deliberately pessimistic, for the estimate only
BATCH, PAGE = 64, 4096

GIVE_UP = 30 * 60             # seconds of nothing but 429s

class Pace:
    """Shared by all workers. After a 429 everyone pauses, then carries on with more time between requests; that eases off as requests succeed."""
    def __init__(self): self.gap = self.next = self.until = self.hit_at = 0.0; self.hits = 0; self.ok_at = time.monotonic()
    async def turn(self):
        while (wait := max(self.until, self.next) - time.monotonic()) > 0: await asyncio.sleep(wait)
        now = time.monotonic(); self.next = now + self.gap; return now
    def ok(self, started):
        self.ok_at = time.monotonic()
        if started > self.hit_at: self.hits = 0; self.gap *= 0.99
    def limited(self, started, r):
        now = time.monotonic()
        if now - self.ok_at > GIVE_UP: raise SystemExit(f"Still rate limited after {GIVE_UP // 60} minutes; stopping. Progress is saved: re-run later to continue. DeepInfra said: {r.text[:300]}")
        if started <= self.hit_at: return     # sent before the current pause began, so already accounted for
        self.hits += 1; self.hit_at = now; self.gap = min(max(self.gap * 2, 0.1), 5)
        after = r.headers.get("retry-after", "")
        wait = max(int(after) if after.isdigit() else 0, min(5 * 2 ** (self.hits - 1), 120) * random.uniform(0.8, 1.2)); self.until = now + wait
        print(f"rate limited: pausing {wait:.0f}s, then at most {1 / self.gap:.1f} requests/s. DeepInfra said: {r.text[:200]}", flush=True)

pace = Pace()

async def embed(client, texts, provider):
    attempt = 0
    while True:
        try:
            if provider == "local":
                r = await client.post("http://127.0.0.1:8601/embed", json={"texts": texts}); r.raise_for_status()
                return r.json()["embeddings"], 0
            started = await pace.turn()
            r = await client.post("https://api.deepinfra.com/v1/openai/embeddings", headers={"Authorization": f"Bearer {os.environ['DEEPINFRA_API_KEY']}"},
                                  json={"model": "BAAI/bge-m3", "input": texts, "encoding_format": "float"})
            if r.status_code == 429: pace.limited(started, r); continue     # waits its turn again; not counted as an attempt
            if r.status_code in (400, 401, 402, 403, 404, 422): raise SystemExit(f"DeepInfra said {r.status_code}: {r.text[:300]}")
            r.raise_for_status(); d = r.json(); pace.ok(started)
            return [x["embedding"] for x in sorted(d["data"], key=lambda x: x["index"])], d["usage"]["prompt_tokens"]
        except (httpx.HTTPError, KeyError, ValueError) as e:
            if attempt == 6: raise
            print(f"\nretrying after {type(e).__name__}: {e}", flush=True); await asyncio.sleep(2 ** attempt); attempt += 1

async def check():
    with psycopg.connect("") as db:
        texts = [t for t, in db.execute("SELECT text FROM chunks ORDER BY md5(question_id || chunk_no) LIMIT 200")]
    sims = []
    async with httpx.AsyncClient(timeout=300) as c:
        for i in range(0, len(texts), 20):
            a, b = [np.array((await embed(c, texts[i:i+20], p))[0], dtype=np.float32) for p in ("local", "deepinfra")]
            sims += list((a * b).sum(1) / np.linalg.norm(a, axis=1) / np.linalg.norm(b, axis=1))
    print(f"{len(sims)} chunks: lowest cosine {min(sims):.4f}, mean {np.mean(sims):.4f}")
    if min(sims) < 0.99: sys.exit("MISMATCH: do not run the bulk embedding with DeepInfra")
    print("Match. Safe to run.")

async def run(provider, budget, workers):
    with psycopg.connect("") as db:
        todo, chars = db.execute("SELECT count(*), coalesce(sum(length(c.text)),0) FROM chunks c LEFT JOIN embeddings e USING (question_id, chunk_no) WHERE e.question_id IS NULL").fetchone()
        est = float(chars) / CHARS_PER_TOKEN / 1e6 * PRICE
        print(f"{todo:,} chunks to embed" + (f", at most about ${est:.2f} (limit ${budget})" if provider == "deepinfra" else ""), flush=True)
        if provider == "deepinfra":
            if est > budget: sys.exit("Estimate is over the limit; stopping.")
            if todo and "DEEPINFRA_API_KEY" not in os.environ: sys.exit("Set DEEPINFRA_API_KEY first.")
        done = tokens = 0; t0 = time.time(); last = ("", -1); sem = asyncio.Semaphore(workers)
        async with httpx.AsyncClient(timeout=300, limits=httpx.Limits(max_connections=workers)) as client:
            async def one(b):
                async with sem: return b, *await embed(client, [x[2] for x in b], provider)
            while True:
                page = db.execute("""SELECT c.question_id, c.chunk_no, c.text FROM chunks c LEFT JOIN embeddings e USING (question_id, chunk_no)
                    WHERE e.question_id IS NULL AND (c.question_id, c.chunk_no) > (%s, %s) ORDER BY 1, 2 LIMIT %s""", (*last, PAGE)).fetchall()
                if not page: break
                last = page[-1][:2]
                for f in asyncio.as_completed([one(page[i:i+BATCH]) for i in range(0, len(page), BATCH)]):
                    b, vecs, tok = await f
                    assert len(vecs) == len(b) and all(len(v) == 1024 for v in vecs), "unexpected embedding shape"
                    with db.cursor() as cur:
                        cur.executemany("INSERT INTO embeddings VALUES (%s,%s,%s::halfvec) ON CONFLICT DO NOTHING",
                                        [(x[0], x[1], "[" + ",".join(f"{n:.6g}" for n in v) + "]") for x, v in zip(b, vecs)])
                    db.commit()      # every batch, so stopping loses almost nothing
                    done += len(b); tokens += tok
                spent = tokens / 1e6 * PRICE; rate = done / (time.time() - t0)
                print(f"{done:,}/{todo:,}  {rate:.0f}/s  {(todo - done) / rate / 60:.0f} min left  ${spent:.2f}", flush=True)
                if spent > budget: sys.exit("Spending limit reached; stopping. Re-run with a higher --budget to continue.")
    print("All chunks embedded.")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("cmd", choices=["check", "run"]); ap.add_argument("--provider", choices=["deepinfra", "local"], default="deepinfra")
    ap.add_argument("--budget", type=float, default=20); ap.add_argument("--workers", type=int, default=6); a = ap.parse_args()
    asyncio.run(check() if a.cmd == "check" else run(a.provider, a.budget, a.workers))
