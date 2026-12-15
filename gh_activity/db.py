"""Тонкая обёртка над ClickHouse.

CH_MODE=server  - обычный сервер через clickhouse-connect (HTTP, порт 8123).
CH_MODE=chdb    - встроенный ClickHouse без сервера (pip install chdb); тот же SQL.
"""
import io
import tempfile
from pathlib import Path

import pandas as pd

import config


class DB:
    def __init__(self):
        self.mode = config.CH_MODE
        if self.mode == "server":
            import clickhouse_connect
            admin = clickhouse_connect.get_client(
                host=config.CH_HOST, port=config.CH_PORT,
                username=config.CH_USER, password=config.CH_PASSWORD)
            admin.command(f"CREATE DATABASE IF NOT EXISTS {config.CH_DATABASE}")
            self.client = clickhouse_connect.get_client(
                host=config.CH_HOST, port=config.CH_PORT,
                username=config.CH_USER, password=config.CH_PASSWORD,
                database=config.CH_DATABASE)
        elif self.mode == "chdb":
            from chdb import session
            Path(config.CH_CHDB_PATH).mkdir(parents=True, exist_ok=True)
            self.client = session.Session(config.CH_CHDB_PATH)
            self.client.query(f"CREATE DATABASE IF NOT EXISTS {config.CH_DATABASE}")
            self.client.query(f"USE {config.CH_DATABASE}")
        else:
            raise ValueError(f"CH_MODE={self.mode!r}: ожидается server или chdb")

    def command(self, sql: str) -> None:
        if self.mode == "server":
            self.client.command(sql)
        else:
            self.client.query(sql)

    def query_df(self, sql: str) -> pd.DataFrame:
        if self.mode == "server":
            return self.client.query_df(sql)
        res = self.client.query(sql, "CSVWithNames")
        text = res.bytes().decode("utf-8")
        if not text.strip():
            return pd.DataFrame()
        return pd.read_csv(io.StringIO(text))

    def scalar(self, sql: str):
        df = self.query_df(sql)
        return None if df.empty else df.iloc[0, 0]

    def insert_rows(self, table: str, rows: list, columns: list[str]) -> None:
        if not rows:
            return
        if self.mode == "server":
            self.client.insert(table, rows, column_names=columns)
        else:
            df = pd.DataFrame(rows, columns=columns)
            with tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp) / "batch.parquet"
                df.to_parquet(p, index=False)
                cols = ", ".join(columns)
                self.client.query(
                    f"INSERT INTO {table} ({cols}) SELECT {cols} FROM file('{p}', 'Parquet')")
