import time
from pathlib import Path
import psycopg, yaml
tot = {m: [0, 0.0] for m in ("hybrid", "keyword")}; times = []; qs = yaml.safe_load((Path(__file__).parent / "eval_queries.yaml").read_text())
with psycopg.connect("", autocommit=True) as db:
    for x in qs:
        line = []
        for mode in tot:
            t = time.time()
            rows = db.execute("SELECT subject, snippet, search_mode FROM search_questions(%s, p_house=>%s, p_ministry=>%s, p_from=>%s::date, p_to=>%s::date, p_member=>%s, p_limit=>10, p_mode=>%s)",
                              (x["q"], x.get("house"), x.get("ministry"), x.get("date_from"), x.get("date_to"), x.get("member"), mode)).fetchall()
            ms = (time.time() - t) * 1000
            if mode == "hybrid": times.append(ms)
            good = sum(any(w.lower() in f"{s} {p}".lower() for w in x["expect"]) for s, p, _ in rows); tot[mode][0] += good; line.append(f"{mode} {good}/{len(rows)} {ms:.0f}ms")
            if rows and "unavailable" in rows[0][2]: line.append("SEMANTIC SEARCH UNAVAILABLE")
        print(f"{x['q'][:45]:46}", " | ".join(line))
times.sort(); print("\nrelevant in top 10:", {m: v[0] for m, v in tot.items()}, f"of {len(qs) * 10}; hybrid median {times[len(times)//2]:.0f}ms, slowest {times[-1]:.0f}ms")
