from hashlib import file_digest
from pathlib import Path
from shutil import copyfileobj
from urllib.request import urlopen

base = "https://huggingface.co/SupersonicLabs/Julia-1.5/resolve/2b15c0ad9829a21d3bef81e349e17baa0c4471e8"
model = Path("/work/model")
files = {
    "models.json": None,
    "julia_config.json": None,
    "encoder/config.json": None,
    "tokenizer/tokenizer_config.json": None,
    "tokenizer/tokenizer.json": "609d8f4c067cd3950f88594c5a802616cea245823836ef5848ee4fc40aab5b6f",
    "model.safetensors": "f7e9e3ac7b2cddb83e553fede33bab43144d3e253df3f93d56f708b6ad8d0a26",
    **{
        f"runtime/julia15/{name}.py": None
        for name in ("__init__", "__main__", "encoding", "engine", "runtime", "server")
    },
}
for path, expected in files.items():
    target = model / path
    target.parent.mkdir(parents=True, exist_ok=True)
    with urlopen(f"{base}/{path}?download=true", timeout=90) as response, target.open("wb") as out:
        copyfileobj(response, out, length=2**20)
    if expected:
        with target.open("rb") as source:
            actual = file_digest(source, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"SHA-256 mismatch: {path}")
    print(f"downloaded {path} bytes={target.stat().st_size} sha256_verified={expected is not None}", flush=True)
