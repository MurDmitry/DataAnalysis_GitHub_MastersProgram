"""Общие настройки проекта."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("GH_DATA_DIR", ROOT / "data"))      # сырые .json.gz
PARQUET_DIR = DATA_DIR / "parquet"                                  # (не обязательно) промежуточные файлы
OUT_DIR = Path(os.environ.get("GH_OUT_DIR", ROOT / "output"))       # графики и таблицы

# Три категории дней для проверки гипотезы «будни / выходные / праздник» (2015 год).
# 2015-01-01 четверг (Новый год), 2015-01-14 среда, 2015-01-17 суббота.
DAYS = {
    "2015-01-14": "будний",
    "2015-01-17": "выходной",
    "2015-01-01": "праздник",
}

# ClickHouse
CH_MODE = os.environ.get("CH_MODE", "server")          # server | chdb (встроенный, без сервера)
CH_HOST = os.environ.get("CH_HOST", "localhost")
CH_PORT = int(os.environ.get("CH_PORT", "8123"))
CH_USER = os.environ.get("CH_USER", "default")
CH_PASSWORD = os.environ.get("CH_PASSWORD", "")
CH_DATABASE = os.environ.get("CH_DATABASE", "gh")
CH_CHDB_PATH = os.environ.get("CH_CHDB_PATH", str(ROOT / "chdb_data"))

# Типы событий, которые считаем «рабочими» и «наблюдательными» (прокси, не прямое измерение).
WORK_TYPES = ["PushEvent", "PullRequestEvent", "IssuesEvent", "IssueCommentEvent",
              "CommitCommentEvent", "PullRequestReviewCommentEvent"]
WATCH_TYPES = ["WatchEvent", "ForkEvent", "FollowEvent", "MemberEvent"]
