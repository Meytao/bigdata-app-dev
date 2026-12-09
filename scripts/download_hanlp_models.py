"""一次性下载 HanLP 多任务模型(分词/词性/NER)到本地缓存。

运行:
    python scripts/download_hanlp_models.py
    python scripts/download_hanlp_models.py --list     # 仅列出可用的模型

模型位置: $HANLP_HOME(默认 ~/.hanlp/),约 600 MB,下载一次即可。
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

# 让 config 的 HANLP_HOME 生效
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

os.environ.setdefault("HANLP_HOME", str(config.HANLP_HOME))
Path(config.HANLP_HOME).mkdir(parents=True, exist_ok=True)

# 选型:MTL(多任务)ELECTRA-base-zh = 分词 + 词性 + NER + 句法 + 语义,
#      体积 ~600 MB,首次自动下载。
PRIMARY_MODEL = "COARSE_ELECTRA_SMALL_ZH"  # ~80 MB,先装小模型快速验证
FULL_MODEL = "CLOSE_TOK_POS_NER_SRL_DEP_SDP_CON_ELECTRA_BASE_ZH"  # ~600 MB


def list_available() -> None:
    """列出 HanLP 已知的中文预训练模型 ID(供挑选)。"""
    try:
        from hanlp.pretrained import mtls  # type: ignore
    except Exception as e:  # pragma: no cover
        print(f"无法加载 hanlp.pretrained.mtls: {e}")
        return
    ids = sorted(mtls.MTL_CONFIG.keys())
    print(f"HanLP 已知 MTL 模型共 {len(ids)} 个:")
    for mid in ids:
        if "ZH" in mid.upper():
            print(f"  {mid}")


def download(model_id: str, retries: int = 3) -> Path:
    """下载并预热,返回缓存目录路径(失败抛 RuntimeError)。"""
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        t0 = time.time()
        try:
            print(f"[尝试 {attempt}/{retries}] 下载 {model_id} → {config.HANLP_HOME}")
            import hanlp  # type: ignore

            tok = hanlp.load(model_id)
            # 预热跑一次,触发完整下载 + 索引构建
            _ = tok(["测试一下中文分词", "HanLP 模型加载成功"])
            dt = time.time() - t0
            print(f"✓ {model_id} 加载完成,耗时 {dt:.1f}s")
            return Path(config.HANLP_HOME)
        except Exception as e:
            dt = time.time() - t0
            last_err = e
            print(f"✗ 第 {attempt} 次失败({dt:.1f}s): {e}")
            if attempt < retries:
                wait = 5 * attempt
                print(f"  {wait}s 后重试...")
                time.sleep(wait)
    raise RuntimeError(f"下载 {model_id} 失败(已重试 {retries} 次): {last_err}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--model",
        default=FULL_MODEL,
        help=f"模型 ID(默认: {FULL_MODEL});常用小模型: {PRIMARY_MODEL}",
    )
    p.add_argument("--list", action="store_true", help="列出可用模型后退出")
    p.add_argument("--retries", type=int, default=3)
    args = p.parse_args()

    if args.list:
        list_available()
        return 0

    print(f"HANLP_HOME = {config.HANLP_HOME}")
    print(f"目标模型  = {args.model}")
    print(f"磁盘预计  = 80~600 MB(按模型大小)")
    try:
        out = download(args.model, retries=args.retries)
    except RuntimeError as e:
        print(f"\n最终失败: {e}", file=sys.stderr)
        return 1
    print(f"\n模型缓存: {out}")
    print(f"目录内容: {sorted(p.name for p in out.iterdir()) if out.exists() else '(空)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
