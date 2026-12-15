"""Анализ: все агрегаты считает ClickHouse, pandas/matplotlib - только поверх готовых таблиц.

Задача 1. Суточный профиль активности (по часам UTC), «рабочие» и «наблюдательные» события.
Задача 2. Всплески и аномалии в 5-минутном ряду (робастный z-score: медиана и MAD).
Задача 3. Сравнение будни / выходной / праздник (нормированные профили, метрики, сходство кривых).

Запуск:  python analyze.py          (результаты в output/: PNG, CSV, REPORT.md)
"""
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.spatial.distance import jensenshannon

import config
from db import DB

SYNTH = os.environ.get("GH_SYNTHETIC") == "1"
TAG = "  [СИНТЕТИЧЕСКИЕ ДАННЫЕ]" if SYNTH else ""

# Палитра: валидированные слоты 1-3 (подходят для всех пар сразу), порядок фиксирован.
C_BLUE, C_ORANGE, C_AQUA = "#257de0", "#f47230", "#00b894"
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
DAY_COLORS = [C_BLUE, C_ORANGE, C_AQUA]      # будний, выходной, праздник
WORK_SQL = ", ".join(f"'{t}'" for t in config.WORK_TYPES)
Z_THRESHOLD, MIN_REL_DEV, WINDOW = 3.5, 0.15, 25   # 25 пятиминуток ≈ 2 часа


def style(ax, ylabel=None, xlabel=None):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color("#b3b3b3")
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=INK2, labelsize=9)
    if ylabel:
        ax.set_ylabel(ylabel, color=INK2, fontsize=9)
    if xlabel:
        ax.set_xlabel(xlabel, color=INK2, fontsize=9)


def title(fig_or_ax, text, sub=None):
    t = text + TAG
    if hasattr(fig_or_ax, "suptitle"):
        fig_or_ax.suptitle(t, x=0.01, ha="left", fontsize=12, color=INK, fontweight="bold")
        if sub:
            fig_or_ax.text(0.01, 0.945, sub, ha="left", fontsize=8.5, color=INK2, transform=fig_or_ax.transFigure)
    else:
        fig_or_ax.set_title(t, loc="left", fontsize=11, color=INK, fontweight="bold")


def md_table(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    out = ["| " + " | ".join(map(str, cols)) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        out.append("| " + " | ".join(str(v) for v in r.values) + " |")
    return "\n".join(out)


# ----------------------------------------------------------------------------- SQL
def prepare(db: DB):
    db.command("DROP TABLE IF EXISTS heavy_actors")
    db.command("""
        CREATE TABLE heavy_actors ENGINE = MergeTree ORDER BY (day_label, actor_id) AS
        SELECT pa.day_label AS day_label, pa.actor_id AS actor_id
        FROM (SELECT day_label, actor_id, count() AS c FROM events
              WHERE actor_id != 0 GROUP BY day_label, actor_id) AS pa
        INNER JOIN (SELECT day_label, quantile(0.99)(c) AS t FROM
              (SELECT day_label, actor_id, count() AS c FROM events
               WHERE actor_id != 0 GROUP BY day_label, actor_id)
              GROUP BY day_label) AS th USING (day_label)
        WHERE pa.c > th.t
    """)


def hourly(db: DB, filtered: bool) -> pd.DataFrame:
    flt = "AND (day_label, actor_id) NOT IN (SELECT day_label, actor_id FROM heavy_actors)" if filtered else ""
    return db.query_df(f"""
        SELECT day_label, hour,
               count() AS events,
               uniqExactIf(actor_id, actor_id != 0) AS users,
               countIf(type IN ({WORK_SQL})) AS work_events
        FROM events WHERE day_label != '' {flt}
        GROUP BY day_label, hour ORDER BY day_label, hour""")


def by_type_hour(db: DB) -> pd.DataFrame:
    return db.query_df("""
        SELECT day_label, type, hour, count() AS events FROM events
        WHERE day_label != '' GROUP BY day_label, type, hour""")


def five_min(db: DB) -> pd.DataFrame:
    df = db.query_df("""
        SELECT day_label, toString(toStartOfInterval(created_at, INTERVAL 5 MINUTE)) AS bin,
               type, count() AS events
        FROM events WHERE day_label != '' GROUP BY day_label, bin, type""")
    df["bin"] = pd.to_datetime(df["bin"])
    return df


# ----------------------------------------------------------------------------- Задача 1
def task1(db, days, hr_all, hr_flt, th, out):
    notes = []
    for i, (day, label) in enumerate(days):
        a = hr_all[hr_all.day_label == label].set_index("hour").reindex(range(24))
        f = hr_flt[hr_flt.day_label == label].set_index("hour").reindex(range(24))
        fig, axes = plt.subplots(3, 1, figsize=(8, 8.2), sharex=True)
        title(fig, f"Суточный профиль активности: {day} ({label}), часы UTC")
        ax = axes[0]
        ax.plot(a.index, a.events, color=C_BLUE, lw=2)
        ax.plot(f.index, f.events, color=C_ORANGE, lw=2)
        ax.text(23.2, a.events.iloc[-1], "все аккаунты", color=INK, fontsize=8.5, va="center")
        ax.text(23.2, f.events.iloc[-1], "без топ-1%\nпо активности", color=INK, fontsize=8.5, va="center")
        style(ax, "событий в час")
        ax.set_title("События по часам", loc="left", fontsize=9.5, color=INK)
        ax = axes[1]
        ax.plot(a.index, a.users, color=C_BLUE, lw=2)
        style(ax, "уникальных аккаунтов")
        ax.set_title("Уникальные аккаунты по часам", loc="left", fontsize=9.5, color=INK)
        ax = axes[2]
        ax.plot(a.index, 100 * a.work_events / a.events, color=C_BLUE, lw=2)
        ax.plot(f.index, 100 * f.work_events / f.events, color=C_ORANGE, lw=2)
        style(ax, "доля, %", "час суток (UTC)")
        ax.set_title("Доля «рабочих» событий (push, PR, issues, комментарии)", loc="left", fontsize=9.5, color=INK)
        ax.set_xticks(range(0, 24, 2))
        fig.tight_layout(rect=(0, 0, 0.9, 0.96))
        fig.savefig(out / f"fig1_profile_{day}.png", dpi=150)
        plt.close(fig)

        # тепловая карта: тип события x час, доля внутри типа
        d = th[th.day_label == label]
        top = d.groupby("type").events.sum().nlargest(10).index
        m = d[d.type.isin(top)].pivot_table(index="type", columns="hour", values="events", fill_value=0)
        m = m.reindex(columns=range(24), fill_value=0).loc[top]
        share = m.div(m.sum(axis=1), axis=0) * 100
        fig, ax = plt.subplots(figsize=(9, 4.6))
        im = ax.imshow(share.values, aspect="auto", cmap="Blues")
        ax.set_yticks(range(len(share)))
        ax.set_yticklabels(share.index, fontsize=8.5, color=INK)
        ax.set_xticks(range(0, 24, 2))
        ax.set_xticklabels(range(0, 24, 2), fontsize=8.5, color=INK2)
        ax.set_xlabel("час суток (UTC)", color=INK2, fontsize=9)
        for s in ax.spines.values():
            s.set_visible(False)
        cb = fig.colorbar(im, ax=ax, pad=0.02)
        cb.set_label("% суточных событий типа", color=INK2, fontsize=9)
        title(ax, f"Тип события × час: {day} ({label})")
        fig.tight_layout()
        fig.savefig(out / f"fig1_heatmap_{day}.png", dpi=150)
        plt.close(fig)

        tot = a.events.sum()
        notes.append(dict(day=day, label=label, events=int(tot), peak_hour=int(a.events.idxmax()),
                          min_hour=int(a.events.idxmin()),
                          peak_to_min=round(a.events.max() / max(a.events.min(), 1), 2),
                          night_share=round(100 * a.events.loc[0:5].sum() / tot, 1)))
    return pd.DataFrame(notes)


# ----------------------------------------------------------------------------- Задача 2
def detect(series: pd.Series) -> pd.DataFrame:
    """Робастный z-score по скользящему окну: (x - медиана) / (1.4826 * MAD)."""
    med = series.rolling(WINDOW, center=True, min_periods=7).median()
    mad = (series - med).abs().rolling(WINDOW, center=True, min_periods=7).median()
    scale = np.maximum(1.4826 * mad, 1.0)
    z = (series - med) / scale
    rel = (series - med) / np.maximum(med, 1.0)
    flag = (z.abs() > Z_THRESHOLD) & (rel.abs() > MIN_REL_DEV) & series.notna()
    return pd.DataFrame({"value": series, "median": med, "z": z, "rel_dev": rel, "flag": flag})


def explain(db: DB, label: str, bins: list) -> pd.DataFrame:
    if not bins:
        return pd.DataFrame()
    inlist = ", ".join(f"'{pd.Timestamp(b).strftime('%Y-%m-%d %H:%M:%S')}'" for b in bins)
    base = f"""FROM events WHERE day_label = '{label}'
               AND toString(toStartOfInterval(created_at, INTERVAL 5 MINUTE)) IN ({inlist})"""
    tot = db.query_df(f"SELECT toString(toStartOfInterval(created_at, INTERVAL 5 MINUTE)) AS bin, "
                      f"count() AS n, uniqExact(actor_id) AS actors {base} GROUP BY bin")
    act = db.query_df(f"SELECT toString(toStartOfInterval(created_at, INTERVAL 5 MINUTE)) AS bin, "
                      f"actor_login, count() AS c {base} GROUP BY bin, actor_login")
    rep = db.query_df(f"SELECT toString(toStartOfInterval(created_at, INTERVAL 5 MINUTE)) AS bin, "
                      f"repo_name, count() AS c {base} GROUP BY bin, repo_name")
    typ = db.query_df(f"SELECT toString(toStartOfInterval(created_at, INTERVAL 5 MINUTE)) AS bin, "
                      f"type, count() AS c {base} GROUP BY bin, type")
    rows = []
    for _, r in tot.iterrows():
        b = r["bin"]
        def top(df, col):
            s = df[df.bin == b].sort_values("c", ascending=False).iloc[0]
            return s[col], s["c"] / r["n"]
        (al, ash), (rn, rsh), (tn, tsh) = top(act, "actor_login"), top(rep, "repo_name"), top(typ, "type")
        verdict = ("один аккаунт" if ash > 0.3 else "один репозиторий" if rsh > 0.3
                   else "много участников")
        rows.append(dict(bin=b, n_events=int(r["n"]), n_actors=int(r["actors"]),
                         top_actor=al, top_actor_share=round(ash, 3), top_repo=rn,
                         top_repo_share=round(rsh, 3), top_type=tn, top_type_share=round(tsh, 3),
                         verdict=verdict))
    return pd.DataFrame(rows)


def task2(db, days, fm, out):
    all_rows, expl_all = [], []
    fig, axes = plt.subplots(len(days), 1, figsize=(9, 2.9 * len(days)), sharex=False)
    axes = np.atleast_1d(axes)
    title(fig, "Число событий в 5-минутных интервалах и найденные аномалии")
    for ax, (day, label) in zip(axes, days):
        d = fm[fm.day_label == label]
        t0 = pd.Timestamp(day)
        idx = pd.date_range(t0, periods=288, freq="5min")
        tot = d.groupby("bin").events.sum().reindex(idx)
        present_hours = set(d.bin.dt.hour.unique())
        tot[[ts.hour not in present_hours for ts in idx]] = np.nan   # дыра в данных, не «провал»
        tot = tot.fillna(0).where(pd.Series([ts.hour in present_hours for ts in idx], index=idx))
        res = detect(tot)
        res["series"], res["day"] = "все события", day
        flagged = res[res.flag]
        all_rows.append(flagged.reset_index(names="bin").assign(series="все события", day=day, label=label))
        # то же по трём самым массовым типам
        for tp in d.groupby("type").events.sum().nlargest(3).index:
            s = d[d.type == tp].groupby("bin").events.sum().reindex(idx).fillna(0)
            s = s.where(pd.Series([ts.hour in present_hours for ts in idx], index=idx))
            r2 = detect(s)
            all_rows.append(r2[r2.flag].reset_index(names="bin").assign(series=tp, day=day, label=label))
        ax.plot(res.index, res.value, color=C_BLUE, lw=1.4)
        ax.plot(res.index, res["median"], color=INK2, lw=1, ls="--")
        up, dn = flagged[flagged.z > 0], flagged[flagged.z < 0]
        ax.scatter(up.index, up.value, s=36, color=C_ORANGE, zorder=3, edgecolor="white", linewidth=1.2)
        ax.scatter(dn.index, dn.value, s=36, color=C_AQUA, zorder=3, edgecolor="white", linewidth=1.2)
        style(ax, "событий / 5 мин")
        ax.set_title(f"{day} ({label}): всплесков {len(up)}, провалов {len(dn)}", loc="left", fontsize=9.5, color=INK)
        ax.set_xlim(idx[0], idx[-1])
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%H:%M"))
        ax.xaxis.set_major_locator(matplotlib.dates.HourLocator(interval=2))
        if ax is axes[0]:
            ax.legend(handles=[
                plt.Line2D([], [], color=C_BLUE, lw=1.6, label="ряд"),
                plt.Line2D([], [], color=INK2, lw=1, ls="--", label="скользящая медиана (≈2 ч)"),
                plt.Line2D([], [], color=C_ORANGE, marker="o", ls="", label="всплеск"),
                plt.Line2D([], [], color=C_AQUA, marker="o", ls="", label="провал")],
                fontsize=8, frameon=False, ncol=4, loc="upper left", bbox_to_anchor=(0, 1.32))
        # причины для самых сильных аномалий общего ряда
        top = flagged.reindex(flagged.z.abs().sort_values(ascending=False).index).head(10)
        ex = explain(db, label, list(top.index))
        if not ex.empty:
            ex.insert(0, "day", day)
            expl_all.append(ex)
    axes[-1].set_xlabel("время суток (UTC)", color=INK2, fontsize=9)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(out / "fig2_anomalies.png", dpi=150)
    plt.close(fig)

    anomalies = pd.concat(all_rows, ignore_index=True) if all_rows else pd.DataFrame()
    expl = pd.concat(expl_all, ignore_index=True) if expl_all else pd.DataFrame()
    if not anomalies.empty:
        anomalies.to_csv(out / "anomalies.csv", index=False, float_format="%.3f")
    if not expl.empty:
        expl.to_csv(out / "anomalies_explained.csv", index=False)

        # кто даёт всплеск: доля топ-аккаунта в самых сильных интервалах
        e = expl.sort_values("top_actor_share", ascending=False).head(12).iloc[::-1]
        fig, ax = plt.subplots(figsize=(9, 4.8))
        ax.barh([f"{r.bin[5:16]}  {r.top_actor}" for r in e.itertuples()], 100 * e.top_actor_share,
                color=C_BLUE, height=0.6)
        style(ax, None, "доля топ-аккаунта среди событий интервала, %")
        ax.grid(axis="x", color=GRID)
        ax.grid(axis="y", visible=False)
        title(ax, "Аномальные интервалы: какой аккаунт даёт наибольшую долю")
        fig.tight_layout()
        fig.savefig(out / "fig2_top_actors.png", dpi=150)
        plt.close(fig)
    return anomalies, expl


# ----------------------------------------------------------------------------- Задача 3
def task3(days, hr_all, hr_flt, out):
    def profiles(hr):
        res = {}
        for day, label in days:
            a = hr[hr.day_label == label].set_index("hour").reindex(range(24)).fillna(0)
            res[label] = a
        return res
    A, F = profiles(hr_all), profiles(hr_flt)
    ref = days[0][1]
    norm = lambda a: (a.events / a.events.sum()).values
    metrics = []
    for day, label in days:
        a, f = A[label], F[label]
        metrics.append(dict(
            день=day, категория=label, событий=int(a.events.sum()),
            уникальных_аккаунтов_за_час_макс=int(a.users.max()),
            событий_на_аккаунт_в_час=round(a.events.sum() / max(a.users.sum(), 1), 2),
            доля_рабочих_событий_pct=round(100 * a.work_events.sum() / a.events.sum(), 1),
            доля_ночью_UTC_0_6_pct=round(100 * a.events.loc[0:5].sum() / a.events.sum(), 1),
            час_пика_UTC=int(a.events.idxmax()),
            корр_с_будним=round(float(np.corrcoef(norm(a), norm(A[ref]))[0, 1]), 3),
            JS_до_будн=round(float(jensenshannon(norm(a), norm(A[ref]), base=2)), 3),
            корр_с_будним_без_топ1pct=round(float(np.corrcoef(norm(f), norm(F[ref]))[0, 1]), 3),
            JS_до_будн_без_топ1pct=round(float(jensenshannon(norm(f), norm(F[ref]), base=2)), 3)))
    m = pd.DataFrame(metrics)
    m.to_csv(out / "day_comparison.csv", index=False)

    fig, axes = plt.subplots(3, 1, figsize=(8.5, 9.6), sharex=True)
    title(fig, "Будни, выходной, праздник: профили по часам (UTC)")
    panels = [(A, "Доля суточных событий по часам, все аккаунты (сумма за день = 100%)", "events"),
              (F, "То же без топ-1% самых активных аккаунтов дня", "events"),
              (A, "Доля «рабочих» событий в часе, все аккаунты", "work")]
    for ax, (src, ttl, kind), ylab in zip(axes, panels, ["% событий дня", "% событий дня", "доля, %"]):
        for k, (day, label) in enumerate(days):
            a = src[label]
            y = 100 * a.events / a.events.sum() if kind == "events" else 100 * a.work_events / a.events
            ax.plot(a.index, y, color=DAY_COLORS[k % 3], lw=2, label=f"{label} ({day})")
        style(ax, ylab)
        ax.set_title(ttl, loc="left", fontsize=9.5, color=INK)
    axes[-1].set_xlabel("час суток (UTC)", color=INK2, fontsize=9)
    axes[-1].set_xticks(range(0, 24, 2))
    axes[0].legend(fontsize=8.5, frameon=False, ncol=3, loc="upper left", bbox_to_anchor=(0, 1.38))
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(out / "fig3_day_comparison.png", dpi=150)
    plt.close(fig)
    return m


# ----------------------------------------------------------------------------- main
def main() -> int:
    out = config.OUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    db = DB()
    present = set(db.query_df("SELECT DISTINCT day_label FROM events WHERE day_label != ''")["day_label"]) \
        if db.scalar("SELECT count() FROM events") else set()
    days = [(d, l) for d, l in config.DAYS.items() if l in present]
    if not days:
        print("В таблице events нет данных за дни из config.DAYS. Запустите download.py и load_clickhouse.py.")
        return 1
    print("Дни в анализе:", days)

    prepare(db)
    hr_all, hr_flt, th, fm = hourly(db, False), hourly(db, True), by_type_hour(db), five_min(db)
    n1 = task1(db, days, hr_all, hr_flt, th, out)
    anomalies, expl = task2(db, days, fm, out)
    cmp_ = task3(days, hr_all, hr_flt, out)

    # полнота данных: часы без событий (значит, не хватает файла)
    gaps = [(d, sorted(set(range(24)) - set(hr_all[hr_all.day_label == l].hour))) for d, l in days]
    lines = ["# Отчёт: активность на GitHub в течение дня" + TAG, ""]
    if SYNTH:
        lines += ["> **Данные синтетические** (make_synthetic.py), сгенерированы для проверки кода. "
                  "Выводы о реальном GitHub из них делать нельзя.", ""]
    lines += ["## Данные", f"Дни: {', '.join(f'{d} ({l})' for d, l in days)}. Время везде UTC.",
              f"Событий в анализе: {int(hr_all.events.sum()):,}".replace(",", " "), ""]
    for d, g in gaps:
        if g:
            lines.append(f"- **{d}: нет данных за часы {g}** (не скачан файл?). Эти часы исключены из поиска аномалий.")
    lines += ["", "## Задача 1. Суточный профиль", md_table(n1), "",
              "Графики: `fig1_profile_*.png`, `fig1_heatmap_*.png`.",
              "Чтобы часовой пояс не терялся, помните: UTC смешивает все страны. Ночной минимум/максимум по UTC "
              "не означает, что конкретные люди работают ночью по своему времени.", "",
              "## Задача 2. Аномалии",
              f"Метод: скользящая медиана и MAD (окно ≈ 2 ч, 5-минутные интервалы), порог |z| > {Z_THRESHOLD} "
              f"и отклонение от медианы > {int(MIN_REL_DEV*100)}%.", ""]
    if anomalies.empty:
        lines.append("Аномалий не найдено.")
    else:
        cnt = anomalies.groupby(["day", "series"]).size().reset_index(name="найдено")
        lines += [md_table(cnt), ""]
        if not expl.empty:
            lines += ["Самые сильные аномалии общего ряда и их источник (полная таблица: `anomalies_explained.csv`):", "",
                      md_table(expl.head(15)[["day", "bin", "n_events", "n_actors", "top_actor",
                                              "top_actor_share", "top_type", "verdict"]]), ""]
    lines += ["Графики: `fig2_anomalies.png`, `fig2_top_actors.png`.", "",
              "## Задача 3. Будни / выходной / праздник", md_table(cmp_), "",
              "Корреляция (корр) и расстояние Йенсена-Шеннона (JS) сравнивают форму нормированной суточной кривой с будним днём; вариант «без топ-1%» убирает влияние единичных автоматов. ",
              "**Ограничение:** по одному дню на категорию это описательное сравнение, а не статистическая проверка "
              "гипотезы: разницу между конкретными днями нельзя отделить от случайных различий между днями. "
              "Для проверки нужны хотя бы 2-3 дня на категорию.", "",
              "График: `fig3_day_comparison.png`."]
    (out / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Готово: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
