"""すべての自動試験を、ファイルごとに同時に動かす。詳しい内容は generated/logs/ に残る。

    uv run --locked python -B tools/test_all.py          # すべて
    uv run --locked python -B tools/test_all.py app      # 名前に app を含む組だけ
"""

import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "generated" / "logs"
MAX_AT_ONCE = max(2, min(8, (os.cpu_count() or 4) // 2))  # パソコンの半分までを使う
APP_GROUPS = 4
LIMIT = int(os.environ.get("LABDATA_TEST_SECONDS", 90))  # 1組の秒数の上限。遅いパソコンでは延ばす


def suites() -> dict:
    found = {}
    # 時間のかかる組から始める。Edgeの試験はクラスごとに、別のサーバーと別のEdgeで動く
    for path in sorted((ROOT / "app" / "e2e").glob("test_*.py")):
        for name in re.findall(r"^class (\w+)\(.*(?:TestCase|Base)\)", path.read_text(encoding="utf-8"), re.M):
            if not name.endswith("Base"):
                found[f"edge-{path.stem}-{name}"] = ["-m", "unittest", "discover", "-s", "app", "-p", path.name, "-t", "app", "-k", f"*.{name}.*"]
    parts = sorted(p.stem for p in (ROOT / "app" / "catalog" / "tests").glob("test_*.py"))
    for i in range(APP_GROUPS):
        found[f"app-{i + 1}"] = ["app/manage.py", "test", *(f"catalog.tests.{p}" for p in parts[i::APP_GROUPS])]
    for path in sorted((ROOT / "tools" / "tests").glob("test_*.py")):
        found[f"tools-{path.stem}"] = ["-m", "unittest", "discover", "-s", "tools/tests", "-p", path.name]
    return found


def run(item) -> tuple:
    name, command = item
    began = time.monotonic()
    try:
        # 止まったときは、どこで止まったかを残して終わらせる
        env = {**os.environ, "LABDATA_TEST_LIMIT": str(LIMIT - 10)}
        r = subprocess.run([sys.executable, "-X", "utf8", "-X", "faulthandler", "-B", *command], cwd=ROOT, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=env, timeout=LIMIT)
    except subprocess.TimeoutExpired as e:
        text = "".join(p.decode("utf-8", "replace") if isinstance(p, bytes) else p or "" for p in (e.stdout, e.stderr))
        (LOGS / f"{name}.txt").write_text(text + "\n時間切れ", encoding="utf-8")
        return name, 1, 0, 0, time.monotonic() - began, ["時間切れ"]
    text = r.stdout + r.stderr
    (LOGS / f"{name}.txt").write_text(text, encoding="utf-8")
    count = re.search(r"Ran (\d+) test", text)
    skipped = re.search(r"skipped=(\d+)", text)
    return (name, r.returncode, int(count[1]) if count else 0, int(skipped[1]) if skipped else 0, time.monotonic() - began,
            re.findall(r"^(?:FAIL|ERROR): (\w+)", text, re.M))


def main() -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    wanted = {k: v for k, v in suites().items() if not sys.argv[1:] or any(w in k for w in sys.argv[1:])}
    groups: dict = {}
    bad = False
    with ThreadPoolExecutor(MAX_AT_ONCE) as pool:
        for name, code, count, skipped, seconds, failed in pool.map(run, wanted.items()):
            failed_now = code != 0 or count == 0
            bad = bad or failed_now
            print(f"{'失敗' if failed_now else '成功'} {name}: {count}件、飛ばし{skipped}件、{seconds:.0f}秒 {' '.join(failed)}", flush=True)
            total = groups.setdefault(name.split("-")[0], [0, 0])
            total[0] += count
            total[1] += skipped
    print("合計 " + "、".join(f"{k} {n}件（飛ばし{s}件）" for k, (n, s) in groups.items()))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
