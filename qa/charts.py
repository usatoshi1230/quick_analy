"""図の作成（仕様書 5.4）。静的な SVG を出す。図中の文字はパスにして、閲覧側の書体に依存させない。

図の題と図注はレポート側（HTML）で付けるので、ここでは描かない。配色は 1 つの体系に固定する：
系列の区別は決まった順の 8 色、量の大小は青 1 色の濃淡、前期と後期は同じ青の濃淡 2 段。
"""

from __future__ import annotations

import warnings
from pathlib import Path

import matplotlib

matplotlib.use("svg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import PathPatch  # noqa: E402
from matplotlib.path import Path as MPath  # noqa: E402

SURFACE, INK, INK2, MUTED, GRID, AXIS = "#fcfcfb", "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
SEQ = ["#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7", "#3987e5", "#2a78d6", "#256abf",
       "#1c5cab", "#184f95", "#104281", "#0d366b"]
EARLY, LATE = "#86b6ef", "#256abf"      # 前期・後期（同じ青の濃淡）
NEUTRAL = "#c3c2b7"                      # 「その他」「不明」
# 国の色は国ごとに固定する（図が変わっても同じ国は同じ色）
COUNTRY_SLOT = {"JP": 0, "US": 1, "CN": 2, "KR": 3, "TW": 4, "DE": 5, "FR": 6, "GB": 7}
_FONTS = ["Hiragino Sans", "Hiragino Kaku Gothic ProN", "Yu Gothic", "YuGothic", "Meiryo", "Noto Sans CJK JP",
          "Noto Sans JP", "IPAexGothic", "MS Gothic"]
# 出願人名に韓国語や簡体字が入ることがあるので、日本語の書体に無い字はこれらで補う
_FALLBACK = ["Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans CJK KR", "PingFang SC", "Microsoft YaHei",
             "Noto Sans CJK SC", "Arial Unicode MS"]
DPI = 96
WIDTH = 6.9          # A4 縦の本文幅に収まる幅（インチ）
_font_name: str | None = None
_font_family: list[str] = []


def setup() -> str:
    """書体と既定の体裁を設定する。使った書体名を返す。"""
    global _font_name, _font_family
    if _font_name is None:
        have = {f.name for f in font_manager.fontManager.ttflist}
        _font_name = next((f for f in _FONTS if f in have), "DejaVu Sans")
        _font_family = [_font_name] + [f for f in _FALLBACK if f in have]
        if _font_name == "DejaVu Sans":
            warnings.warn("日本語の書体が見つからない。図の日本語が表示されない可能性がある", stacklevel=2)
    plt.rcParams.update({
        "svg.fonttype": "path", "svg.hashsalt": "quick_analy", "font.family": _font_family, "font.size": 8.5,
        "figure.dpi": DPI, "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
        "axes.edgecolor": AXIS, "axes.linewidth": 0.75, "axes.labelcolor": INK2, "axes.labelsize": 8.5,
        "axes.spines.top": False, "axes.spines.right": False, "axes.axisbelow": True,
        "grid.color": GRID, "grid.linewidth": 0.75, "grid.linestyle": "-",
        "xtick.color": INK2, "ytick.color": INK2, "xtick.major.size": 0, "ytick.major.size": 0,
        "xtick.labelsize": 8, "ytick.labelsize": 8, "legend.frameon": False, "legend.fontsize": 8,
        "text.color": INK, "axes.unicode_minus": False,
    })
    return _font_name


def _save(fig, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, format="svg", bbox_inches="tight", pad_inches=0.08, metadata={"Date": None, "Creator": None})
    plt.close(fig)


def _wrap(label: str, width: int = 13, lines: int = 2) -> str:
    """全角 width 文字ぶんの幅で折り返す。半角は 0.55 文字と数え、英語は語の切れ目で折る。"""
    import unicodedata

    def w(ch: str) -> float:
        return 1.0 if unicodedata.east_asian_width(ch) in ("W", "F", "A") else 0.55

    parts, cur, cur_w = [], "", 0.0
    label = "".join(ch for ch in str(label) if unicodedata.category(ch)[0] != "C")      # 制御文字は落とす
    for token in label.replace(" ", " \0").split("\0"):          # 空白の後ろを切れ目にする
        tw = sum(w(c) for c in token)
        if cur and cur_w + tw > width and tw <= width:
            parts.append(cur.rstrip())
            cur, cur_w = "", 0.0
        for ch in token:
            if cur_w + w(ch) > width:
                parts.append(cur.rstrip())
                cur, cur_w = "", 0.0
            cur += ch
            cur_w += w(ch)
    if cur.strip():
        parts.append(cur.rstrip())
    if len(parts) > lines:
        parts = parts[:lines]
        parts[-1] = parts[-1][:-1] + "…"
    return "\n".join(parts)


def _scale(ax) -> tuple[float, float]:
    """データ 1 単位が何ピクセルか（x、y）。レイアウトを確定させてから呼ぶ。"""
    ax.figure.canvas.draw()
    (x0, y0), (x1, y1) = ax.transData.transform([(0, 0), (1, 1)])
    return abs(x1 - x0) or 1.0, abs(y1 - y0) or 1.0


def _bar(ax, x0: float, y0: float, x1: float, y1: float, color: str, end: str | None, scale, r_px: float = 4):
    """棒を 1 本描く。データ側の端（end が right または top）だけ角を丸め、基線側は直角にする。"""
    sx, sy = scale
    rx = min(r_px / sx, abs(x1 - x0) if end == "right" else abs(x1 - x0) / 2)
    ry = min(r_px / sy, abs(y1 - y0) if end == "top" else abs(y1 - y0) / 2)
    k = 0.5523
    M, L, C, Z = MPath.MOVETO, MPath.LINETO, MPath.CURVE4, MPath.CLOSEPOLY
    if end == "right":
        v = [(x0, y0), (x1 - rx, y0), (x1 - rx + k * rx, y0), (x1, y0 + ry - k * ry), (x1, y0 + ry),
             (x1, y1 - ry), (x1, y1 - ry + k * ry), (x1 - rx + k * rx, y1), (x1 - rx, y1), (x0, y1), (x0, y0)]
        c = [M, L, C, C, C, L, C, C, C, L, Z]
    elif end == "top":
        v = [(x0, y0), (x0, y1 - ry), (x0, y1 - ry + k * ry), (x0 + rx - k * rx, y1), (x0 + rx, y1),
             (x1 - rx, y1), (x1 - rx + k * rx, y1), (x1, y1 - ry + k * ry), (x1, y1 - ry), (x1, y0), (x0, y0)]
        c = [M, L, C, C, C, L, C, C, C, L, Z]
    else:
        v = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        c = [M, L, L, L, Z]
    ax.add_patch(PathPatch(MPath(v, c), facecolor=color, edgecolor="none", linewidth=0))


def _legend(ax, handles: list[tuple[str, str]], ncol: int | None = None) -> None:
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(facecolor=c, edgecolor="none", label=lab) for lab, c in handles],
              loc="lower left", bbox_to_anchor=(0, 1.01), ncol=ncol or len(handles), handlelength=1.0,
              handleheight=0.9, columnspacing=1.4, borderaxespad=0, labelcolor=INK2)


def _ink_on(color: str) -> str:
    """塗りの上に置く文字の色（明るい塗りには黒、暗い塗りには白）。"""
    r, g, b = (int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return INK if lum > 0.55 else "#ffffff"


# --------------------------------------------------------------------------- 年ごとの棒
def year_columns(path: Path, years: list[int], series: dict[str, list[float]], ylabel: str,
                 partial_from: int | None = None) -> None:
    """年ごとの縦棒。series が 1 つなら単色、複数なら積み上げ。partial_from 以降の年は薄く描く。"""
    setup()
    fig, ax = plt.subplots(figsize=(WIDTH, 2.7), layout="constrained")
    names = list(series)
    totals = [sum(series[n][i] for n in names) for i in range(len(years))]
    ax.set_xlim(years[0] - 0.7, years[-1] + 0.7)
    ax.set_ylim(0, max(totals + [1]) * 1.12)
    step = max(1, len(years) // 12)
    ax.set_xticks([y for y in years if (y - years[0]) % step == 0])
    ax.set_ylabel(ylabel)
    ax.grid(axis="y")
    ax.spines["left"].set_visible(False)
    scale = _scale(ax)
    w = min(0.72, 24 / scale[0])
    gap = 2 / scale[1]
    for i, y in enumerate(years):
        base = 0.0
        faded = partial_from is not None and y >= partial_from
        live = [n for n in names if series[n][i] > 0]
        for j, n in enumerate(names):
            v = series[n][i]
            if v <= 0:
                continue
            color = SERIES[j] if len(names) > 1 else SERIES[0]
            if faded:
                color = SEQ[2] if len(names) == 1 else color + "66"
            top = n == live[-1]
            _bar(ax, y - w / 2, base + (gap if base else 0), y + w / 2, base + v, color, "top" if top else None, scale)
            base += v
    peak = max(range(len(years)), key=lambda i: totals[i])
    for i in {peak, len(years) - 1}:
        ax.annotate(f"{totals[i]:,.0f}", (years[i], totals[i]), xytext=(0, 3), textcoords="offset points",
                    ha="center", va="bottom", fontsize=8, color=INK2)
    handles = [(n, SERIES[j]) for j, n in enumerate(names)] if len(names) > 1 else []
    if partial_from is not None and any(y >= partial_from for y in years):
        handles.append(("未公開の出願を含む年", SEQ[2] if len(names) == 1 else NEUTRAL))
    if handles:
        _legend(ax, handles)
    _save(fig, path)


# --------------------------------------------------------------------------- 横棒（ランキング）
def rank_bars(path: Path, names: list[str], totals: list[float], xlabel: str,
              inner: list[float] | None = None, labels: tuple[str, str] | None = None) -> None:
    """横棒のランキング。inner を渡すと、全体（薄い青）の中に内数（濃い青）を重ねて描く。"""
    setup()
    n = len(names)
    fig, ax = plt.subplots(figsize=(WIDTH, 0.5 + 0.27 * n), layout="constrained")
    ax.set_xlim(0, max(totals + [1]) * 1.14)
    ax.set_ylim(n - 0.4, -0.6)
    ax.set_yticks(range(n))
    ax.set_yticklabels([_wrap(s, 16, 1) for s in names])
    ax.set_xlabel(xlabel)
    ax.grid(axis="x")
    ax.spines["bottom"].set_visible(False)
    scale = _scale(ax)
    h = min(0.62, 24 / scale[1])
    for i, t in enumerate(totals):
        if t > 0:
            _bar(ax, 0, i - h / 2, t, i + h / 2, EARLY if inner else SERIES[0], "right", scale)
        if inner and inner[i] > 0:
            _bar(ax, 0, i - h / 2, inner[i], i + h / 2, LATE, "right" if inner[i] >= t else None, scale)
        ax.annotate(f"{t:,.0f}", (t, i), xytext=(4, 0), textcoords="offset points", ha="left", va="center",
                    fontsize=8, color=INK2)
    if inner and labels:
        _legend(ax, [(labels[0], EARLY), (labels[1], LATE)])
    _save(fig, path)


def paired_bars(path: Path, names: list[str], first: list[float], second: list[float], xlabel: str,
                labels: tuple[str, str] = ("前期", "後期")) -> None:
    """ラベルごとに前期と後期を並べた横棒。"""
    setup()
    n = len(names)
    fig, ax = plt.subplots(figsize=(WIDTH, 0.6 + 0.42 * n), layout="constrained")
    ax.set_xlim(0, max(first + second + [1]) * 1.14)
    ax.set_ylim(n - 0.45, -0.55)
    ax.set_yticks(range(n))
    ax.set_yticklabels([_wrap(s, 16, 2) for s in names])
    ax.set_xlabel(xlabel)
    ax.grid(axis="x")
    ax.spines["bottom"].set_visible(False)
    scale = _scale(ax)
    h = min(0.34, 20 / scale[1])
    gap = 2 / scale[1]
    for i in range(n):
        for v, color, off in ((first[i], EARLY, -1), (second[i], LATE, 1)):
            y0 = i - h - gap / 2 if off < 0 else i + gap / 2
            if v > 0:
                _bar(ax, 0, y0, v, y0 + h, color, "right", scale)
            ax.annotate(f"{v:.1f}", (v, y0 + h / 2), xytext=(4, 0), textcoords="offset points", ha="left",
                        va="center", fontsize=7.5, color=INK2)
    _legend(ax, [(labels[0], EARLY), (labels[1], LATE)])
    _save(fig, path)


# --------------------------------------------------------------------------- 線
def lines(path: Path, xlabels: list[str], series: dict[str, list[float]], ylabel: str) -> None:
    """折れ線（2〜3 系列）。右端に値を書く。"""
    setup()
    fig, ax = plt.subplots(figsize=(WIDTH, 2.6), layout="constrained")
    xs = list(range(len(xlabels)))
    hi = max([v for vals in series.values() for v in vals] + [1])
    ax.set_xlim(-0.4, len(xs) - 0.4 + 0.5)
    ax.set_ylim(0, hi * 1.15)
    ax.set_xticks(xs)
    ax.set_xticklabels(xlabels)
    ax.set_ylabel(ylabel)
    ax.grid(axis="y")
    ax.spines["left"].set_visible(False)
    for j, (name, vals) in enumerate(series.items()):
        ax.plot(xs, vals, color=SERIES[j], linewidth=2, solid_joinstyle="round", solid_capstyle="round",
                marker="o", markersize=7, markeredgecolor=SURFACE, markeredgewidth=1.5, label=name, zorder=3)
        ax.annotate(f"{vals[-1]:.1f}", (xs[-1], vals[-1]), xytext=(8, 0), textcoords="offset points",
                    ha="left", va="center", fontsize=8, color=INK2)
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.01), ncol=len(series), borderaxespad=0, labelcolor=INK2,
              handlelength=1.6)
    _save(fig, path)


def trajectory(path: Path, xs: list[float], ys: list[float], years: list[int], xlabel: str, ylabel: str) -> None:
    """ライフサイクル図：出願人数（横）× 出願件数（縦）の軌跡。始点・終点・5 年ごとに年を書く。"""
    setup()
    from matplotlib import patheffects
    from matplotlib.ticker import MaxNLocator
    fig, ax = plt.subplots(figsize=(WIDTH, 3.4), layout="constrained")
    ax.set_xlim(0, max(xs + [1]) * 1.15)
    ax.set_ylim(0, max(ys + [1]) * 1.15)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    ax.grid(True)
    ax.plot(xs, ys, color=SERIES[0], linewidth=2, solid_joinstyle="round", solid_capstyle="round", zorder=2)
    ax.plot(xs, ys, linestyle="none", marker="o", markersize=7, color=SERIES[0], markeredgecolor=SURFACE,
            markeredgewidth=1.5, zorder=3)
    for i, y in enumerate(years):
        if i in (0, len(years) - 1) or y % 5 == 0:
            ax.annotate(str(y), (xs[i], ys[i]), xytext=(0, 8), textcoords="offset points", ha="center", va="bottom",
                        fontsize=8, color=INK2, zorder=4,
                        path_effects=[patheffects.withStroke(linewidth=2.5, foreground=SURFACE)])
    _save(fig, path)


# --------------------------------------------------------------------------- 構成比（横の帯）
def share_bars(path: Path, rows: list[str], cats: list[str], shares: list[list[float]],
               colors: list[str] | None = None) -> None:
    """行ごとの構成比（合計 100%）を横の帯で描く。帯に収まる区分だけ、中に割合を書く。"""
    setup()
    colors = colors or [SERIES[i] if i < len(SERIES) else NEUTRAL for i in range(len(cats))]
    fig, ax = plt.subplots(figsize=(WIDTH, 0.75 + 0.42 * len(rows)), layout="constrained")
    ax.set_xlim(0, 100)
    ax.set_ylim(len(rows) - 0.5, -0.5)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels(rows)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.set_xlabel("構成比（%）")
    ax.spines["bottom"].set_visible(False)
    scale = _scale(ax)
    h = min(0.6, 28 / scale[1])
    gap = 2 / scale[0]
    for i, row in enumerate(shares):
        left = 0.0
        for j, v in enumerate(row):
            if v <= 0:
                continue
            x0, x1 = left + (gap / 2 if left else 0), left + v - gap / 2
            if x1 > x0:
                _bar(ax, x0, i - h / 2, x1, i + h / 2, colors[j], None, scale)
                if (x1 - x0) * scale[0] > 30:
                    ax.text(x0 + 4 / scale[0], i, f"{v:.0f}%", ha="left", va="center", fontsize=7.5,
                            color=_ink_on(colors[j]))
            left += v
    _legend(ax, list(zip(cats, colors)), ncol=len(cats))
    _save(fig, path)


# --------------------------------------------------------------------------- ヒートマップ
def heatmap(path: Path, rows: list[str], cols: list[str], matrix: list[list[float | None]],
            fmt: str = "{:.0f}", vmax: float | None = None, xlabel: str = "", ylabel: str = "") -> None:
    """行 × 列の表を、青 1 色の濃淡で塗る。値はセルの中に書く。None のセルは描かない。"""
    setup()
    nr, nc = len(rows), len(cols)
    vals = [v for r in matrix for v in r if v is not None]
    vmax = vmax or max(vals + [1])
    width = min(WIDTH, 1.9 + 0.8 * nc)
    per_line = max(3, int((width - 1.9) / nc * 72 / 8.6))          # 1 セルの幅に入る文字数
    heads = [_wrap(c, per_line, 4) for c in cols]
    head_lines = max((h.count("\n") + 1 for h in heads), default=1)
    fig, ax = plt.subplots(figsize=(width, 0.5 + 0.15 * head_lines + 0.33 * nr), layout="constrained")
    ax.set_xlim(-0.5, nc - 0.5)
    ax.set_ylim(nr - 0.5, -0.5)
    ax.set_xticks(range(nc))
    ax.set_xticklabels(heads, rotation=0, linespacing=1.15)
    ax.xaxis.tick_top()
    ax.set_yticks(range(nr))
    ax.set_yticklabels([_wrap(r, 16, 1) for r in rows])
    for s in ax.spines.values():
        s.set_visible(False)
    if xlabel:
        ax.set_xlabel(xlabel)
        ax.xaxis.set_label_position("top")
    if ylabel:
        ax.set_ylabel(ylabel)
    scale = _scale(ax)
    gx, gy = 1 / scale[0], 1 / scale[1]
    for i in range(nr):
        for j in range(nc):
            v = matrix[i][j]
            if v is None:
                continue
            level = 0 if vmax <= 0 else min(len(SEQ) - 3, int(round((v / vmax) * (len(SEQ) - 3))))
            color = "#f0efec" if v == 0 else SEQ[level]
            _bar(ax, j - 0.5 + gx, i - 0.5 + gy, j + 0.5 - gx, i + 0.5 - gy, color, None, scale)
            ax.text(j, i, fmt.format(v), ha="center", va="center", fontsize=7.5,
                    color=MUTED if v == 0 else _ink_on(color))
    _save(fig, path)
