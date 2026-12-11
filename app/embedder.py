"""Local model server: bge-m3 on CPU. Listens on 127.0.0.1:8601 only. EMBEDDER_FAKE=1 gives word-hash vectors, for tests."""
import hashlib, os, re, threading
from pathlib import Path
import numpy as np
from fastapi import FastAPI
from pydantic import BaseModel, Field

MODEL, REV = "BAAI/bge-m3", "5617a9f61b028005a4858fdac845db406aefb181"
DIR = Path(os.environ.get("MODEL_DIR", Path(__file__).resolve().parent.parent / "models/bge-m3"))
FAKE = os.environ.get("EMBEDDER_FAKE") == "1"
app = FastAPI(); lock = threading.Lock()

def download():
    from huggingface_hub import snapshot_download
    snapshot_download(MODEL, revision=REV, local_dir=DIR, allow_patterns=["onnx/*"])

if __name__ == "__main__":
    download(); print("model ready"); raise SystemExit

if not FAKE:
    import onnxruntime as ort
    from tokenizers import Tokenizer
    if not (DIR / "onnx/model.onnx_data").exists(): raise SystemExit("model missing: run  python app/embedder.py")
    tok = Tokenizer.from_file(str(DIR / "onnx/tokenizer.json"))
    tok.enable_truncation(2048); tok.enable_padding(pad_id=1, pad_token="<pad>")
    opt = ort.SessionOptions(); opt.intra_op_num_threads = int(os.environ.get("EMBEDDER_THREADS", 0))
    sess = ort.InferenceSession(str(DIR / "onnx/model.onnx"), opt, providers=["CPUExecutionProvider"])
    inputs = {i.name for i in sess.get_inputs()}

class Req(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=64)

def encode(texts):
    if FAKE:
        v = np.zeros((len(texts), 1024), np.float32)
        for i, t in enumerate(texts):
            for w in re.findall(r"\w{3,}", t.lower()): v[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % 1024] += 1
        v[:, 0] += 1e-3
    else:
        enc = tok.encode_batch(texts)
        feed = {"input_ids": np.array([e.ids for e in enc], np.int64), "attention_mask": np.array([e.attention_mask for e in enc], np.int64)}
        with lock: v = sess.run(["sentence_embedding"], {k: x for k, x in feed.items() if k in inputs})[0]
    return v / np.linalg.norm(v, axis=1, keepdims=True)

@app.post("/embed")
def embed(r: Req): return {"embeddings": encode(r.texts).tolist()}

@app.get("/health")
def health(): return {"ok": True}
