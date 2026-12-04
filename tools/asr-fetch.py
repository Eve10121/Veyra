r"""一次性拉取语音识别需要的资源（之后完全离线）。

拿两样东西，都放到 `runtime\asr\`（和 `runtime\webview\` 一样不进版本库）：

1. `lib\`    —— transformers.js 的浏览器包（从 npmmirror 拿，国内快）
2. `models\whisper-base\` —— ONNX 量化模型 + tokenizer + 配置（从 hf-mirror 拿）

    & '.python\python.exe' tools\asr-fetch.py            # 默认 base
    & '.python\python.exe' tools\asr-fetch.py --model tiny

为什么要这个脚本：仓库不带二进制，但语音输入必须离线可用；把「从哪拿、放哪、
校验什么」写成脚本，换机器时跑一次就够。HF 的 JSON 文件会被 UA 拦（403），
所以这里一律带浏览器 UA。
"""

from __future__ import annotations

import argparse
import io
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASR_DIR = ROOT / "runtime" / "asr"
LIB_DIR = ASR_DIR / "lib"
MODEL_DIR = ASR_DIR / "models"

NPM_VERSION = "2.17.2"
NPM_URL = f"https://registry.npmmirror.com/@xenova/transformers/-/transformers-{NPM_VERSION}.tgz"

# 浏览器里实际要用的那几个文件（tarball 里路径 -> 放到 lib 下的名字）
# 单线程 SIMD 是保底；threaded 是开了跨源隔离（COOP/COEP）之后用的，快 2~4 倍
LIB_MEMBERS = {
    "package/dist/transformers.min.js": "transformers.min.js",
    "package/dist/ort-wasm-simd.wasm": "ort-wasm-simd.wasm",
    "package/dist/ort-wasm-simd-threaded.wasm": "ort-wasm-simd-threaded.wasm",
}

MODEL_FILES = (
    "config.json",
    "generation_config.json",
    "preprocessor_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "onnx/encoder_model_quantized.onnx",
    "onnx/decoder_model_merged_quantized.onnx",
)

# 这些是必需的，缺一个就跑不起来
REQUIRED = (
    "config.json",
    "tokenizer.json",
    "onnx/encoder_model_quantized.onnx",
    "onnx/decoder_model_merged_quantized.onnx",
)

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}


def opener() -> urllib.request.OpenerDirector:
    # 本机 NO_PROXY 有过坑，这里一律直连
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch(url: str, target: Path, label: str) -> bool:
    if target.is_file() and target.stat().st_size > 0:
        print(f"  跳过（已存在） {label}")
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    started = time.time()
    try:
        request = urllib.request.Request(url, headers=UA)
        with opener().open(request, timeout=60) as response, tmp.open("wb") as fh:
            total = 0
            while True:
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                fh.write(chunk)
                total += len(chunk)
        tmp.replace(target)
        seconds = max(0.001, time.time() - started)
        print(f"  {label:46s} {total / 1048576:6.1f} MB  {seconds:5.1f}s")
        return True
    except Exception as exc:  # noqa: BLE001 - 拉不下来要如实说
        tmp.unlink(missing_ok=True)
        print(f"  {label:46s} 失败：{type(exc).__name__}: {exc}")
        return False


def fetch_lib() -> bool:
    LIB_DIR.mkdir(parents=True, exist_ok=True)
    wanted = {name: LIB_DIR / name for name in LIB_MEMBERS.values()}
    missing = [name for name, path in wanted.items() if not (path.is_file() and path.stat().st_size > 0)]
    if not missing:
        print("   跳过（已存在） transformers.js + ort-wasm-simd.wasm")
        return True
    print(f"  拉 transformers.js {NPM_VERSION}（缺 {', '.join(missing)}）...")
    try:
        request = urllib.request.Request(NPM_URL, headers=UA)
        with opener().open(request, timeout=120) as response:
            blob = response.read()
    except Exception as exc:  # noqa: BLE001
        print(f"   失败：{type(exc).__name__}: {exc}")
        return False

    ok = True
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for member, name in LIB_MEMBERS.items():
            target = LIB_DIR / name
            if target.is_file() and target.stat().st_size > 0:
                continue
            try:
                data = tar.extractfile(member)
            except KeyError:
                print(f"   tarball 里没有 {member}")
                ok = False
                continue
            if data is None:
                ok = False
                continue
            target.write_bytes(data.read())
            print(f"   {name:46s} {target.stat().st_size / 1048576:6.1f} MB")
    return ok


def fetch_model(model: str) -> bool:
    target = MODEL_DIR / f"whisper-{model}"
    target.mkdir(parents=True, exist_ok=True)
    base = f"https://hf-mirror.com/Xenova/whisper-{model}/resolve/main/"
    print(f"  拉模型 whisper-{model}（{target}）")
    good = True
    for name in MODEL_FILES:
        dest = target / name
        if not fetch(base + name, dest, name):
            good = good and (name not in REQUIRED)
    return good


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="拉取离线语音识别资源")
    parser.add_argument("--model", default="small", choices=("tiny", "base", "small"))
    args = parser.parse_args(argv)

    print(f"目标目录：{ASR_DIR}")
    ok_lib = fetch_lib()
    ok_model = fetch_model(args.model)

    missing = [n for n in REQUIRED if not (MODEL_DIR / f"whisper-{args.model}" / n).is_file()]
    if missing:
        print("\n缺少必需文件：" + "、".join(missing))
        return 1
    if not ok_lib:
        print("\ntransformers.js 没拿全")
        return 1
    print("\n完成。页面里“语音输入”打开就能用了。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
