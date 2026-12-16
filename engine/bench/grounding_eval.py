"""Phase 0 bake-off: click accuracy and latency of a local model on desktop screenshots.

Data: ScreenSpot-v2 desktop split (OS-Copilot/ScreenSpot-v2, Apache-2.0),
filtered to macOS by default. Each sample is a screenshot, an instruction and
a target box; a click counts as a hit when it lands inside the box.

Each screenshot is downscaled to a given width before it is sent, because the
image size sets the prompt token count and therefore the time to first token.

Usage:
    uv run python bench/grounding_eval.py \
        --model mlx-community/Holo-3.1-4B-4bit --widths 1024,1280,1440 --n 60
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import time
import zipfile
from pathlib import Path

from huggingface_hub import hf_hub_download
from PIL import Image

from skyfall_engine.adapters import holo

DATASET = "OS-Copilot/ScreenSpot-v2"
CACHE = Path.home() / ".cache" / "skyfall" / "screenspot_v2"


def load_samples(platform: str | None, n: int, seed: int) -> list[dict]:
    ann_path = hf_hub_download(DATASET, "screenspot_desktop_v2.json", repo_type="dataset")
    samples = json.loads(Path(ann_path).read_text())
    if platform:
        samples = [s for s in samples if s["data_source"] == platform]
    random.Random(seed).shuffle(samples)
    return samples[:n] if n else samples


def fetch_images(filenames: list[str]) -> Path:
    """Fetch only the named screenshots and return the folder holding them.

    The dataset ships one 1.3 GB zip. Reading it through HfFileSystem lets
    zipfile pull just the members it needs with HTTP range requests.
    """
    from huggingface_hub import HfFileSystem

    CACHE.mkdir(parents=True, exist_ok=True)
    missing = {f for f in filenames if not (CACHE / f).exists()}
    if not missing:
        return CACHE
    print(f"fetching {len(missing)} screenshots from {DATASET} ...")
    fs = HfFileSystem()
    with fs.open(f"datasets/{DATASET}/screenspotv2_image.zip", "rb", block_size=4 * 1024 * 1024) as fh:
        with zipfile.ZipFile(fh) as zf:
            for info in zf.infolist():
                name = Path(info.filename).name  # flatten: never trust archive paths
                if name in missing:
                    (CACHE / name).write_bytes(zf.read(info))
                    missing.discard(name)
    if missing:
        raise FileNotFoundError(f"not in archive: {sorted(missing)[:5]}")
    return CACHE


def percentile(values: list[float], p: float) -> float:
    values = sorted(values)
    k = (len(values) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def run(model_id: str, samples: list[dict], images: Path, width: int, max_tokens: int) -> dict:
    import mlx.core as mx
    from mlx_vlm import apply_chat_template, load, stream_generate

    model, processor = load(model_id)
    rows = []
    for i, s in enumerate(samples):
        img = Image.open(images / s["img_filename"]).convert("RGB")
        orig_w, orig_h = img.size
        scale = min(1.0, width / orig_w)
        sent = img.resize((round(orig_w * scale), round(orig_h * scale)), Image.LANCZOS)

        prompt = apply_chat_template(
            processor,
            model.config,
            holo.localization_prompt(s["instruction"]),
            num_images=1,
            enable_thinking=False,
        )
        t0 = time.perf_counter()
        t_first = None
        text, last = "", None
        for chunk in stream_generate(
            model,
            processor,
            prompt,
            image=[sent],
            max_tokens=max_tokens,
            temperature=0.0,
            enable_thinking=False,
        ):
            if t_first is None:
                t_first = time.perf_counter() - t0
            text += chunk.text
            last = chunk
        t_total = time.perf_counter() - t0

        point = holo.parse_point(text)
        hit = False
        if point is not None:
            # Scale the normalised point straight to the original image's pixels.
            px, py = holo.to_pixels(point, orig_w, orig_h)
            bx, by, bw, bh = s["bbox"]
            hit = bx <= px <= bx + bw and by <= py <= by + bh
        rows.append(
            {
                "file": s["img_filename"],
                "type": s["data_type"],
                "sent_size": list(sent.size),
                "hit": hit,
                "parsed": point is not None,
                "first_token_s": t_first,
                "total_s": t_total,
                "prompt_tokens": last.prompt_tokens if last else 0,
                "gen_tokens": last.generation_tokens if last else 0,
                "gen_tps": last.generation_tps if last else 0.0,
                "raw": text[:120],
            }
        )
        if i == 0:
            print(f"  first sample (includes warm-up): {t_total:.2f}s  ->  {text[:80]!r}")

    timed = rows[1:] if len(rows) > 1 else rows  # drop the warm-up sample from timings
    summary = {
        "model": model_id,
        "width": width,
        "n": len(rows),
        "accuracy": sum(r["hit"] for r in rows) / len(rows),
        "accuracy_text": _acc(rows, "text"),
        "accuracy_icon": _acc(rows, "icon"),
        "parse_rate": sum(r["parsed"] for r in rows) / len(rows),
        "prompt_tokens_median": statistics.median(r["prompt_tokens"] for r in timed),
        "first_token_p50_s": percentile([r["first_token_s"] for r in timed], 0.5),
        "total_p50_s": percentile([r["total_s"] for r in timed], 0.5),
        "total_p95_s": percentile([r["total_s"] for r in timed], 0.95),
        "gen_tps_median": statistics.median(r["gen_tps"] for r in timed),
        "peak_memory_gb": mx.get_peak_memory() / 1e9,
    }
    del model, processor
    mx.clear_cache()
    mx.reset_peak_memory()
    return {"summary": summary, "rows": rows}


def _acc(rows: list[dict], kind: str) -> float | None:
    sub = [r for r in rows if r["type"] == kind]
    return sum(r["hit"] for r in sub) / len(sub) if sub else None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", action="append", required=True, help="MLX model id; repeat to compare")
    ap.add_argument("--widths", default="1024,1280,1440", help="comma-separated widths to downscale to")
    ap.add_argument("--n", type=int, default=60, help="samples per run (0 = all)")
    ap.add_argument("--platform", default="macos", help="macos, windows, or '' for all desktop")
    ap.add_argument("--max-tokens", type=int, default=32)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="bench/results/grounding.json")
    args = ap.parse_args()

    samples = load_samples(args.platform or None, args.n, args.seed)
    images = fetch_images([s["img_filename"] for s in samples])
    results = []
    for model_id in args.model:
        for width in (int(w) for w in args.widths.split(",")):
            print(f"{model_id} @ width {width} ({len(samples)} samples)")
            res = run(model_id, samples, images, width, args.max_tokens)
            s = res["summary"]
            print(
                f"  accuracy {s['accuracy']:.1%}  total p50 {s['total_p50_s']:.2f}s  "
                f"p95 {s['total_p95_s']:.2f}s  first token {s['first_token_p50_s']:.2f}s  "
                f"{s['prompt_tokens_median']:.0f} prompt tok  {s['gen_tps_median']:.0f} tok/s  "
                f"peak {s['peak_memory_gb']:.1f} GB"
            )
            results.append(res)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=1))
    print(f"\nwrote {out}\n")
    print("| model | width | accuracy | text | icon | total p50 | total p95 | prompt tok | tok/s | peak GB |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for res in results:
        s = res["summary"]
        fmt = lambda v: "n/a" if v is None else f"{v:.1%}"  # noqa: E731
        print(
            f"| {s['model'].split('/')[-1]} | {s['width']} | {s['accuracy']:.1%} | {fmt(s['accuracy_text'])} | "
            f"{fmt(s['accuracy_icon'])} | {s['total_p50_s']:.2f}s | {s['total_p95_s']:.2f}s | "
            f"{s['prompt_tokens_median']:.0f} | {s['gen_tps_median']:.0f} | {s['peak_memory_gb']:.1f} |"
        )


if __name__ == "__main__":
    main()
