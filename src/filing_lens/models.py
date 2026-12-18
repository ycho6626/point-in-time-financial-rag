"""Small CPU models, pinned by revision and verified before inference."""

import hashlib
from pathlib import Path

import httpx
import numpy as np

MODELS = {
    "encoder": (
        "sentence-transformers/all-MiniLM-L6-v2",
        "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
        {
            "onnx/model.onnx": "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452",
            "tokenizer.json": "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
        },
    ),
    "reranker": (
        "cross-encoder/ms-marco-MiniLM-L-6-v2",
        "233902d25c440f23af6f7d6e94d2946bac0bee0a",
        {
            "onnx/model.onnx": "5d3e70fd0c9ff14b9b5169a51e957b7a9c74897afd0a35ce4bd318150c1d4d4a",
            "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
        },
    ),
    "qwen": (
        "mlx-community/Qwen3-1.7B-4bit",
        "3b1b1768f8f8cf8351c712464f906e86c2b8269e",
        {
            "config.json": "507a6701220524eb8b283425bf0856a9ae4f21f4052e563896ddd668994b1dc7",
            "model.safetensors": "0e86d9677e519323849eac1bc272caae88567a481ff188c431f70be543d9995f",
            "model.safetensors.index.json": "1e3058d4ba4b04e4de35b74467725cbef90ff022198404218e48f21adc9cfa15",
            "tokenizer.json": "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4",
            "tokenizer_config.json": "253153d0738ceb4c668d2eff957714dd2bea0b56de772a9fdccd96cbf517e6a0",
        },
    ),
}


def weights(name: str, *, download: bool = False) -> Path:
    folder = Path("models", name)
    repo, revision, paths = MODELS[name]
    for remote, checksum in paths.items():
        target = folder / Path(remote).name
        path = target
        if not target.exists():
            if not download:
                raise FileNotFoundError(f"Run filing-lens models {name} first")
            folder.mkdir(exist_ok=True, parents=True)
            url = f"https://huggingface.co/{repo}/resolve/{revision}/{remote}"
            path = target.with_suffix(".part")
            with httpx.stream("GET", url, follow_redirects=True, timeout=120) as response:
                response.raise_for_status()
                with path.open("wb") as out:
                    for chunk in response.iter_bytes():
                        out.write(chunk)
        with path.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != checksum:
                raise ValueError(f"Model integrity check failed for {path}")
        if path != target:
            path.replace(target)
    return folder


class MiniLM:
    def __init__(self, name: str):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        folder = weights(name)
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        self.tokenizer.enable_truncation(max_length=256 if name == "encoder" else 512)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        self.session = ort.InferenceSession(
            str(folder / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )

    def predict(self, inputs: list[str] | list[tuple[str, str]]) -> np.ndarray:
        batches = []
        for start in range(0, len(inputs), 16):
            batch = self.tokenizer.encode_batch(inputs[start : start + 16])
            arrays = {
                "input_ids": np.array([x.ids for x in batch], dtype=np.int64),
                "attention_mask": np.array([x.attention_mask for x in batch], dtype=np.int64),
                "token_type_ids": np.array([x.type_ids for x in batch], dtype=np.int64),
            }
            out = self.session.run(None, arrays)[0]
            if out.ndim == 3:
                # MiniLM sentence embeddings use mean pooling over non-padding tokens.
                mask = arrays["attention_mask"][:, :, None].astype(np.float32)
                out = (out * mask).sum(axis=1) / mask.sum(axis=1)
                out /= np.linalg.norm(out, axis=1, keepdims=True).clip(min=1e-12)
            else:
                out = out[:, 0]
            batches.append(out)
        return np.concatenate(batches)
