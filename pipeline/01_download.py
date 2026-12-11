"""Download the two source datasets (pinned revisions) and the site's tag index into data/raw/. Safe to re-run."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import httpx
from huggingface_hub import snapshot_download

RAW = Path(__file__).resolve().parent.parent / "data/raw"
SITE = "https://parliament-questions.pages.dev"
SOURCES = {
    "ls": ("opensansad/lok-sabha-qa", "3726236b9f85858fbee625fe3eb9383f78270ade"),
    "rs": ("anudit/rajyasabha-qa", "508b2411283162fdd52ee2c3e8ccaefbabfe9581"),
}

def main():
    for key, (repo, rev) in SOURCES.items():
        print(f"{key}: {repo}@{rev[:8]}", flush=True)
        snapshot_download(repo, repo_type="dataset", revision=rev, local_dir=RAW / key, allow_patterns=["*.parquet"])
    client = httpx.Client(timeout=60, transport=httpx.HTTPTransport(retries=3))
    for house, base in (("ls", "data"), ("rs", "data/rs")):
        out = RAW / "site" / house
        out.mkdir(parents=True, exist_ok=True)
        meta = client.get(f"{SITE}/{base}/meta.json").raise_for_status()
        (out / "meta.json").write_bytes(meta.content)
        def get(slug):
            f = out / f"{slug}.json.gz"
            if not f.exists():
                body = client.get(f"{SITE}/{base}/idx/{slug}.json.gz").raise_for_status().content
                tmp = f.with_suffix(".part"); tmp.write_bytes(body); tmp.rename(f)
        with ThreadPoolExecutor(3) as ex:
            list(ex.map(get, [m["slug"] for m in json.loads(meta.content)["ministries"]]))
        print(f"site index {house}: {len(list(out.glob('*.json.gz')))} files", flush=True)

if __name__ == "__main__":
    main()
