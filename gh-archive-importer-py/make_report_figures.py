from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import FuncFormatter
from sklearn.metrics import f1_score, roc_auc_score, roc_curve

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train_gharchive as t  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "figures"

# Reference palette (dataviz skill, light mode): slot 1 blue, slot 2 orange; neutral grey for baselines.
BLUE, ORANGE, GREY = "#257de0", "#f47230", "#9c9c9c"
TEXT, TEXT_2, GRID = "#191919", "#666666", "#e5e5e5"

TASK_RU = {"pr": "Слияние PR за 14 дней", "closure": "Закрытие issue за 14 дней", "labels": "Bug / feature"}
DESIGN_RU = {"temporal": "Хронологическое\nразделение", "weekday": "Только\nбудни",
             "unseen repos": "Новые\nрепозитории"}
MODEL_RU = {"majority baseline": "Базовая модель (мажоритарный класс)", "TF-IDF + LR": "TF-IDF + логистическая регрессия",
            "TF-IDF + opening metadata + LR": "TF-IDF + метаданные открытия + ЛР"}
MODEL_COLOR = {"majority baseline": GREY, "TF-IDF + LR": BLUE, "TF-IDF + opening metadata + LR": ORANGE}

# Measured in ClickHouse on 13 Dec 2026 over all PRs opened 2-8 June 2025 (see SARP_DATA_FEASIBILITY.md).
INSTANT_MERGES = [
    ("Все PR (без ботов)\nn = 669 069", 60.8),
    ("Автор — не владелец репозитория\nn = 317 816", 38.5),
    ("+ в репозитории ≥ 10 PR\nn = 117 074", 36.8),
    ("Автор CONTRIBUTOR / NONE, ≥ 10 PR\nn = 62 212", 27.3),
    ("PR из форка, ≥ 10 PR (выбранный фильтр)\nn = 42 360", 20.0),
]

TEMPLATE = re.compile(
    r"^\s*[\[\(]?\s*(bug|feat|feature|enhancement|feature request|fr|rfe)\s*[\]\):]|describe the bug|bug report|"
    r"feature request|is your feature request|to reproduce|steps to reproduce|expected behavio|"
    r"describe the solution|proposed solution|describe alternatives", re.I)


def style() -> None:
    plt.rcParams.update({
        "font.family": "Arial", "font.size": 9, "text.color": TEXT, "axes.labelcolor": TEXT_2,
        "axes.edgecolor": GRID, "axes.linewidth": 0.8, "xtick.color": TEXT_2, "ytick.color": TEXT_2,
        "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "axes.grid.axis": "y",
        "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True, "legend.frameon": False,
        "figure.dpi": 200, "savefig.dpi": 200, "savefig.bbox": "tight", "savefig.facecolor": "white",
    })


def ru(value: float, digits: int = 2) -> str:
    """Russian decimal comma."""
    return f"{value:.{digits}f}".replace(".", ",")


def comma_ticks(ax, axis: str = "y", digits: int = 1) -> None:
    target = ax.yaxis if axis == "y" else ax.xaxis
    target.set_major_formatter(FuncFormatter(lambda v, _: ru(v, digits) if v % 1 else f"{v:.0f}"))


def save(fig, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name)
    plt.close(fig)
    print("wrote", OUT / name)


def bar_label(ax, rects, digits: int = 2) -> None:
    for rect in rects:
        ax.annotate(ru(rect.get_height(), digits), (rect.get_x() + rect.get_width() / 2, rect.get_height()),
                    xytext=(0, 2), textcoords="offset points", ha="center", va="bottom", fontsize=7, color=TEXT)


def fig_instant_merges() -> None:
    labels, values = zip(*INSTANT_MERGES)
    fig, ax = plt.subplots(figsize=(6.5, 2.9))
    y = np.arange(len(values))[::-1]
    ax.barh(y, values, height=0.6, color=BLUE)
    ax.set_yticks(y, labels, fontsize=8)
    ax.set_xlim(0, 70)
    ax.grid(axis="x"), ax.grid(axis="y", visible=False)
    ax.set_xlabel("Доля слитых PR, слитых в течение 5 минут после открытия, %")
    for yi, v in zip(y, values):
        ax.text(v + 1, yi, f"{ru(v, 1)} %", va="center", fontsize=8, color=TEXT)
    save(fig, "fig1_instant_merges.png")


def grouped_panels(results: list[dict], metric: str, ylabel: str, name: str, with_baseline: bool) -> None:
    fig, axes = plt.subplots(3, 1, figsize=(6.5, 6.4), sharex=True)
    for ax, task in zip(axes, TASK_RU):
        rows = [r for r in results if r["task"] == task]
        models = [m for m in MODEL_RU if any(r["model"] == m for r in rows)
                  and (with_baseline or m != "majority baseline")]
        designs = list(DESIGN_RU)
        width = 0.8 / len(models)
        for i, model in enumerate(models):
            values = [next(r[metric] for r in rows if r["design"] == d and r["model"] == model) for d in designs]
            x = np.arange(len(designs)) + (i - (len(models) - 1) / 2) * width
            rects = ax.bar(x, values, width=width * 0.92, color=MODEL_COLOR[model], label=MODEL_RU[model])
            bar_label(ax, rects)
        if metric == "roc_auc":
            ax.axhline(0.5, color=TEXT_2, linewidth=0.8, linestyle=(0, (4, 3)))
        ax.set_xticks(np.arange(len(designs)), [DESIGN_RU[d].replace("\n", " ") for d in designs], fontsize=8)
        ax.set_title(TASK_RU[task], fontsize=9, color=TEXT, loc="left")
        ax.set_ylim(0, 1.12)
        ax.set_ylabel(ylabel)
        comma_ticks(ax)
    handles, labels = [], []
    for ax in axes:
        for h, l in zip(*ax.get_legend_handles_labels()):
            if l not in labels:
                handles.append(h), labels.append(l)
    if metric == "roc_auc":
        handles.append(plt.Line2D([], [], color=TEXT_2, linewidth=0.8, linestyle=(0, (4, 3))))
        labels.append("Случайное угадывание (0,5)")
    fig.legend(handles, labels, loc="lower center", ncol=2, fontsize=8, bbox_to_anchor=(0.5, -0.06))
    fig.tight_layout(h_pad=1.2)
    save(fig, name)


def fig_roc_curves() -> dict:
    fig, axes = plt.subplots(1, 3, figsize=(6.5, 2.5), sharey=True)
    out = {}
    for ax, (task, use_meta) in zip(axes, (("pr", True), ("closure", True), ("labels", False))):
        rows = t.load(t.DATA / t.TASKS[task]["file"])
        train, test = t.designs(rows, task)["temporal"]
        p = t.fit_predict(train, test, task, use_meta)
        y = np.array([r[t.TASKS[task]["target"]] == t.TASKS[task]["positive"] for r in test], dtype=int)
        fpr, tpr, _ = roc_curve(y, p)
        auc = roc_auc_score(y, p)
        out[task] = auc
        ax.plot([0, 1], [0, 1], color=TEXT_2, linewidth=0.8, linestyle=(0, (4, 3)))
        ax.plot(fpr, tpr, color=ORANGE if use_meta else BLUE, linewidth=2)
        ax.text(0.97, 0.05, f"ROC-AUC = {ru(auc, 3)}", ha="right", fontsize=8, color=TEXT)
        comma_ticks(ax, "y"), comma_ticks(ax, "x")
        ax.set_title(TASK_RU[task], fontsize=9)
        ax.set_xlabel("Доля ложноположительных")
        ax.set_xlim(0, 1), ax.set_ylim(0, 1)
        ax.set_aspect("equal")
        ax.grid(axis="both")
    axes[0].set_ylabel("Доля истинноположительных")
    save(fig, "fig2_roc_curves.png")
    return out


def fig_templates() -> dict:
    rows = t.load(t.DATA / "gha_issue_labels.csv")
    has = lambda r: bool(TEMPLATE.search(r["title"]) or TEMPLATE.search(r["body"][:t.BODY_CHARS]))
    train = [r for r in rows if r["split"] == "train"]
    test = [r for r in rows if r["split"] == "test"]
    y_of = lambda part: np.array([r["label"] == "bug" for r in part], dtype=int)
    p = t.fit_predict(train, test, "labels", False)
    y, marked = y_of(test), np.array([has(r) for r in test])
    clean_train, clean_test = [r for r in train if not has(r)], [r for r in test if not has(r)]
    p_clean, y_clean = t.fit_predict(clean_train, clean_test, "labels", False), y_of(clean_test)
    groups = {
        f"С шаблоном\n(n = {marked.sum():,})".replace(",", " "): (y[marked], p[marked]),
        f"Без шаблона\n(n = {(~marked).sum():,})".replace(",", " "): (y[~marked], p[~marked]),
        f"Обучение и тест\nбез шаблонов (n = {len(clean_test):,})".replace(",", " "): (y_clean, p_clean),
    }
    stats = {name: (f1_score(yy, pp >= 0.5, average="macro"), roc_auc_score(yy, pp)) for name, (yy, pp) in groups.items()}
    fig, ax = plt.subplots(figsize=(6.5, 2.6))
    x = np.arange(len(stats))
    for i, (metric, color, label) in enumerate(((0, BLUE, "Macro F1"), (1, ORANGE, "ROC-AUC"))):
        rects = ax.bar(x + (i - 0.5) * 0.36, [v[metric] for v in stats.values()], width=0.33, color=color, label=label)
        bar_label(ax, rects, 3)
    ax.set_xticks(x, list(stats), fontsize=8)
    ax.set_ylim(0, 1.1)
    ax.set_ylabel("Значение метрики")
    comma_ticks(ax)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.22), fontsize=8, ncol=2)
    save(fig, "fig5_templates.png")
    share = float(np.mean([has(r) for r in rows]))
    return {"share_with_markers": share, **{k.split("\n")[0]: v for k, v in stats.items()}}


def main() -> int:
    style()
    results = json.loads((ROOT / "data" / "gha_results.json").read_text(encoding="utf-8"))
    fig_instant_merges()
    grouped_panels(results, "roc_auc", "ROC-AUC", "fig3_roc_auc.png", with_baseline=False)
    grouped_panels(results, "macro_f1", "Macro F1", "fig4_macro_f1.png", with_baseline=True)
    print("ROC-AUC (temporal):", fig_roc_curves())
    print("Templates:", fig_templates())
    return 0


if __name__ == "__main__":
    sys.exit(main())
