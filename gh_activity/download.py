"""Сбор данных: скачивание часовых файлов GH Archive.

Примеры:
    python download.py                      # три дня из config.DAYS (72 файла)
    python download.py --days 2015-01-14    # один день
    python download.py --days 2015-01-14 2015-01-17 --workers 4
Файлы: https://data.gharchive.org/YYYY-MM-DD-H.json.gz  (UTC, час без ведущего нуля).
Скачивание возобновляемое: готовые файлы пропускаются, недокачанные пишутся во временный .part.
"""
import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from config import DATA_DIR, DAYS

BASE_URL = "https://data.gharchive.org/{day}-{hour}.json.gz"


def fetch_one(day: str, hour: int, out_dir, retries: int = 4) -> tuple[str, str]:
    name = f"{day}-{hour}.json.gz"
    dest = out_dir / name
    if dest.exists() and dest.stat().st_size > 0:
        return name, "skip"
    part = dest.with_suffix(dest.suffix + ".part")
    url = BASE_URL.format(day=day, hour=hour)
    last_err = ""
    for attempt in range(1, retries + 1):
        try:
            with requests.get(url, stream=True, timeout=(10, 120)) as r:
                if r.status_code == 404:
                    return name, "404 (нет такого файла)"
                r.raise_for_status()
                with open(part, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1 << 20):
                        f.write(chunk)
            part.replace(dest)
            return name, "ok"
        except Exception as e:  # сеть, таймаут, 5xx
            last_err = f"{type(e).__name__}: {e}"
            time.sleep(2 * attempt)
    return name, f"FAIL {last_err}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", nargs="*", default=list(DAYS), help="даты YYYY-MM-DD")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default=str(DATA_DIR))
    args = ap.parse_args()

    from pathlib import Path
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    jobs = [(d, h) for d in args.days for h in range(24)]
    print(f"Файлов: {len(jobs)} -> {out_dir}")
    failed = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(fetch_one, d, h, out_dir) for d, h in jobs]
        for i, fut in enumerate(as_completed(futs), 1):
            name, status = fut.result()
            if status.startswith(("FAIL", "404")):
                failed += 1
            print(f"[{i}/{len(jobs)}] {name}: {status}", flush=True)
    if failed:
        print(f"Не скачано: {failed}. Запустите команду ещё раз: готовые файлы будут пропущены.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
