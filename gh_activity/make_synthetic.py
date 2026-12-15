"""СИНТЕТИЧЕСКИЕ данные в формате GH Archive - только для проверки кода, не для выводов.

Создаёт часовые файлы YYYY-MM-DD-H.json.gz с событиями в формате Events API
(суточный цикл, меньше активности в выходной/праздник, один «автомат» с всплеском пушей).
    python make_synthetic.py --out data_synth
    GH_DATA_DIR=data_synth GH_OUT_DIR=output_synth GH_SYNTHETIC=1 CH_MODE=chdb python load_clickhouse.py --reset
"""
import argparse
import gzip
import json
from pathlib import Path

import numpy as np

TYPES = ["PushEvent", "WatchEvent", "CreateEvent", "IssueCommentEvent", "PullRequestEvent",
         "IssuesEvent", "ForkEvent", "DeleteEvent"]
TYPE_P = np.array([0.50, 0.20, 0.10, 0.07, 0.05, 0.03, 0.04, 0.01])
# (масштаб дня, доля «досуговых» событий выше ночью)
DAY_SCALE = {"2015-01-14": 1.0, "2015-01-17": 0.62, "2015-01-01": 0.50}


def hour_weight(h: int, scale: float) -> float:
    return scale * (1.0 + 0.55 * np.sin((h - 9) / 24 * 2 * np.pi))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data_synth")
    ap.add_argument("--base", type=int, default=6000, help="событий в час в будний день")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(42)
    eid = 2489000000
    for day, scale in DAY_SCALE.items():
        for h in range(24):
            n = int(args.base * hour_weight(h, scale))
            secs = np.sort(rng.integers(0, 3600, n))
            types = rng.choice(len(TYPES), n, p=TYPE_P)
            heavy = rng.random(n) < 0.25            # 25% событий - от небольшой группы активных аккаунтов
            actors = np.where(heavy, np.minimum(rng.zipf(1.7, n), 400) + 1000,
                              rng.integers(2000, 40000, n))
            repos = np.where(rng.random(n) < 0.3, np.minimum(rng.zipf(1.5, n), 500) + 5000,
                             rng.integers(6000, 60000, n))
            rows = []
            for s, t, a, r in zip(secs, types, actors, repos):
                eid += 1
                tp = TYPES[t]
                p = {}
                if tp == "PushEvent":
                    p = {"size": int(rng.integers(1, 4))}
                elif tp in ("CreateEvent", "DeleteEvent"):
                    p = {"ref_type": str(rng.choice(["branch", "tag", "repository"]))}
                rows.append({"id": str(eid), "type": tp,
                             "actor": {"id": int(a), "login": f"user{a}"},
                             "repo": {"id": int(r), "name": f"org{r % 997}/repo{r}"},
                             "payload": p,
                             "created_at": f"{day}T{h:02d}:{s // 60:02d}:{s % 60:02d}Z"})
            # аномалия: автомат делает 1500 пушей за 5 минут в будний день в 15:20
            if day == "2015-01-14" and h == 15:
                for k in range(1500):
                    eid += 1
                    sec = 20 * 60 + int(rng.integers(0, 300))
                    rows.append({"id": str(eid), "type": "PushEvent",
                                 "actor": {"id": 777, "login": "pushbot-777"},
                                 "repo": {"id": 4242, "name": "acme/autosync"},
                                 "payload": {"size": 1},
                                 "created_at": f"{day}T{h:02d}:{sec // 60:02d}:{sec % 60:02d}Z"})
            # аномалия-провал: в праздник нет данных 5 минут не моделируем, это настоящие «дыры» часов
            with gzip.open(out / f"{day}-{h}.json.gz", "wt", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r) + "\n")
    print("Готово:", out)


if __name__ == "__main__":
    main()
