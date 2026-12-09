"""压测:连续提交 20 个搜索任务,验证队列模式正确处理。

通过标准:
  - 20 个任务全部返回 201(无 409)
  - queue_position 严格 1..20
  - 全部跑完(需要 mock 后端,本脚本仅测 API 端点)

运行:
  /opt/conda/envs/bigsys/bin/python scripts/load_test_search.py

依赖:
  pip install aiohttp
"""
from __future__ import annotations

import asyncio
import sys
import time
from typing import Any

try:
    import aiohttp
except ImportError:
    print("请先安装 aiohttp: pip install aiohttp")
    sys.exit(1)

API_BASE = "http://localhost:8000"
N_TASKS = 20
POLL_TIMEOUT = 30  # 每个任务最多等 30 秒
POLL_INTERVAL = 1  # 1 秒一次


async def submit(session: aiohttp.ClientSession, idx: int) -> dict:
    """提交一个搜索任务。"""
    async with session.post(
        f"{API_BASE}/api/search/crawl",
        json={"keyword": f"压测_{idx}", "max_videos": 1},
        timeout=aiohttp.ClientTimeout(total=10),
    ) as r:
        body = await r.json()
        if r.status != 201:
            raise RuntimeError(f"任务 {idx} 返回 {r.status}: {body}")
        return body


async def get_status(session: aiohttp.ClientSession, task_id: str) -> dict:
    async with session.get(
        f"{API_BASE}/api/search/status/{task_id}",
        timeout=aiohttp.ClientTimeout(total=5),
    ) as r:
        return await r.json()


async def poll_until_done(
    session: aiohttp.ClientSession, task_id: str, idx: int,
) -> dict:
    """轮询直到 status in (done, error, cancelled) 或超时。"""
    t0 = time.time()
    last = None
    while time.time() - t0 < POLL_TIMEOUT:
        data = await get_status(session, task_id)
        last = data
        if data["status"] in ("done", "error", "cancelled"):
            elapsed = time.time() - t0
            print(f"  任务 {idx:2d} ({task_id[:6]}): {data['status']:10s} (耗时 {elapsed:.1f}s)")
            return data
        await asyncio.sleep(POLL_INTERVAL)
    print(f"  任务 {idx:2d} ({task_id[:6]}): TIMEOUT, last={last}")
    return last


async def main() -> int:
    print(f"开始压测:提交 {N_TASKS} 个任务到 {API_BASE}")
    t0 = time.time()

    async with aiohttp.ClientSession() as session:
        # 1. 并发提交
        print(f"\n[1/3] 并发提交 {N_TASKS} 个任务...")
        results = await asyncio.gather(*[submit(session, i) for i in range(N_TASKS)])

        # 2. 验证返回
        print(f"\n[2/3] 验证返回...")
        for r in results:
            assert "task_id" in r, f"缺少 task_id: {r}"
            assert r["status"] in ("queued", "searching"), f"状态异常: {r['status']}"

        # 验证 queue_position 严格 1..N_TASKS
        positions = sorted([r["queue_position"] for r in results])
        expected = list(range(1, N_TASKS + 1))
        if positions != expected:
            print(f"❌ queue_position 错乱: {positions}")
            return 1
        print(f"  ✓ 所有 {N_TASKS} 个任务的 queue_position 严格 1..{N_TASKS}")

        # 3. 轮询等待完成
        print(f"\n[3/3] 轮询等待完成(每任务最多 {POLL_TIMEOUT}s)...")
        final = await asyncio.gather(*[
            poll_until_done(session, r["task_id"], i)
            for i, r in enumerate(results)
        ])

        # 统计
        n_done = sum(1 for d in final if d and d["status"] == "done")
        n_error = sum(1 for d in final if d and d["status"] == "error")
        n_cancelled = sum(1 for d in final if d and d["status"] == "cancelled")
        n_timeout = sum(1 for d in final if d is None or d.get("status") not in ("done", "error", "cancelled"))

        elapsed = time.time() - t0
        print(f"\n{'='*50}")
        print(f"压测完成:  总耗时 {elapsed:.1f}s")
        print(f"  ✅ done:      {n_done}")
        print(f"  ❌ error:     {n_error}")
        print(f"  ⛔ cancelled: {n_cancelled}")
        print(f"  ⏱ timeout:    {n_timeout}")
        print(f"{'='*50}")

        if n_done + n_error + n_cancelled == N_TASKS:
            print("✅ 全部任务有终态(队列模式工作正常)")
            return 0
        if n_timeout > 0:
            print(f"⚠️  有 {n_timeout} 个任务超时(可能后端没在跑或 pipeline 慢)")
            return 2
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
