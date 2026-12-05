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
        import logging
        logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)      # 補助の書体に太字が無いという通知を出さない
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


# =========================================================================== 俯瞰版で使う図（仕様書 2.5 の P-17〜P-25）
# 配色の追加：増減・厚薄は青（増えた・厚い）と赤（減った・薄い）の 2 色で、中央は灰。
# 言いたいところだけに色を付け、それ以外は灰色にする。
DIV = ["#c8393a", "#ef9a98", "#efefef", "#86b6ef", "#256abf"]
UP, DOWN, QUIET = "#256abf", "#c8393a", "#b5b4ab"
ZONE_OPEN, ZONE_HELD = "#256abf", "#eb6834"          # 機会マップ：参入余地、先行者の牙城


def _div_color(t: float) -> str:
    """-1（赤）〜 0（灰）〜 +1（青）を色にする。"""
    t = max(-1.0, min(1.0, float(t)))
    pos = (t + 1) / 2 * (len(DIV) - 1)
    i = min(int(pos), len(DIV) - 2)
    f = pos - i
    a, b = DIV[i], DIV[i + 1]
    return "#" + "".join(f"{round(int(a[k:k + 2], 16) * (1 - f) + int(b[k:k + 2], 16) * f):02x}" for k in (1, 3, 5))


def wrap2(label: str, width: int) -> str:
    """幅を超える見出しを、助詞や中黒の位置で 2 行に分ける。"""
    label = str(label)
    if len(label) <= width:
        return label
    mid = len(label) / 2
    cands = [i for i, ch in enumerate(label) if ch == "の" and 1 < i < len(label) - 1]
    cands += [i + 1 for i, ch in enumerate(label) if ch in "・／ ×" and 0 < i < len(label) - 2]
    cut = min(cands, key=lambda i: abs(i - mid)) if cands else int(mid + 0.5)
    return label[:cut].rstrip() + "\n" + label[cut:].lstrip()


def _area(values, lo: float = 60.0, hi: float = 1000.0) -> list[float]:
    vmax = max(list(values) + [1])
    return [lo + (hi - lo) * (v / vmax) for v in values]


def _place_labels(ax, xs, ys, sizes, names, others=(), fontsize: float = 7.5, width: int = 24) -> list[str]:
    """円の横に名前を置く。ほかの円や先に置いた名前と重なるときは、右→左→上→下→斜めの順に試す。
    どこにも置けない名前は省き、省いた名前を返す（図注に書けるように）。others は名前を置かない円（x, y, 面積）。"""
    import math
    import unicodedata
    fig = ax.figure
    fig.canvas.draw()
    k = fig.dpi / 72
    pts = ax.transData.transform(list(zip(xs, ys))) if len(xs) else []
    radii = [math.sqrt(s) / 2 * k for s in sizes]
    boxes = [(x - r, y - r, x + r, y + r) for (x, y), r in zip(pts, radii)]
    for ox, oy, osz in others:
        (px, py), r = ax.transData.transform((ox, oy)), math.sqrt(osz) / 2 * k
        boxes.append((px - r, py - r, px + r, py + r))
    ax0, ay0, ax1, ay1 = ax.bbox.extents
    placed, skipped = [], []

    def hit(a, b) -> bool:
        return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])

    for i in range(len(names)):
        name = _wrap(names[i], width, 1)
        em = sum(1.0 if unicodedata.east_asian_width(ch) in ("W", "F", "A") else 0.6 for ch in name)
        w, h, (x, y), r, gap = em * fontsize * k, fontsize * 1.35 * k, pts[i], radii[i], 3 * k
        cands = [("left", "center", x + r + gap, y), ("right", "center", x - r - gap, y),
                 ("center", "bottom", x, y + r + gap), ("center", "top", x, y - r - gap)]
        cands += [("left", "center", x + r * 0.7 + gap, y + sg * (r * 0.7 + h * 0.9)) for sg in (1, -1)]
        cands += [("right", "center", x - r * 0.7 - gap, y + sg * (r * 0.7 + h * 0.9)) for sg in (1, -1)]
        best = None
        for ha, va, tx, ty in cands:
            x0 = tx if ha == "left" else (tx - w if ha == "right" else tx - w / 2)
            y0 = ty - h / 2 if va == "center" else (ty if va == "bottom" else ty - h)
            box = (x0, y0, x0 + w, y0 + h)
            inside = x0 >= ax0 - 6 * k and x0 + w <= ax1 and y0 >= ay0 and y0 + h <= ay1
            if inside and not any(hit(box, b) for j, b in enumerate(boxes) if j != i) and not any(hit(box, b) for b in placed):
                best = (ha, va, tx, ty, box)
                break
        if best is None:
            skipped.append(names[i])
            continue
        ha, va, tx, ty, box = best
        placed.append(box)
        ax.annotate(name, (xs[i], ys[i]), xytext=((tx - x) / k, (ty - y) / k), textcoords="offset points",
                    ha=ha, va=va, fontsize=fontsize, color=INK2)
    return skipped


def bubble_map(path: Path, xs: list[float], ys: list[float], sizes: list[float], names: list[str], xlabel: str,
               ylabel: str, hline: float = 0.0, vline: float | None = None, corners: dict | None = None,
               colors: list[str] | None = None, numbers: dict[int, int] | None = None, hline_label: str = "",
               shade: bool = False, label_only: list[int] | None = None, min_span: float = 1.0,
               floor: float | None = None) -> list[str]:
    """2 軸に円を置く図（ポジショニング、機会マップ、量 × 質）。円の大きさは sizes。

    hline・vline で 4 つの象限に分け、corners（tl/tr/bl/br）に象限の名前を書く。値は文字列か（見出し、説明、色）。
    numbers を渡すと、その円には名前の代わりに番号を書く（名前は図の下の一覧に出す）。省いた名前を返す。"""
    setup()
    fig, ax = plt.subplots(figsize=(WIDTH, 4.2))
    colors = colors or [SERIES[0]] * len(xs)
    area = _area(sizes, 130 if numbers else 60, 950)
    if vline is None:
        ax.set_xlim(0, max(xs + [1]) * 1.22)
    else:
        half = max(max(xs) - vline, vline - min(xs)) * 1.3 + 2
        ax.set_xlim(vline - half, vline + half)
    span = max(max(abs(y - hline) for y in ys) * 1.35, min_span)
    lo = hline - span if floor is None else max(hline - span, floor)
    ax.set_ylim(lo, hline + span * (1.35 if corners else 1.0))
    if shade and vline is not None:
        ax.axhspan(hline, ax.get_ylim()[1], xmin=0, xmax=0.5, color=ZONE_OPEN, alpha=0.06, zorder=0)
    ax.axhline(hline, color=AXIS, lw=1.0, zorder=1)
    if vline is not None:
        ax.axvline(vline, color=AXIS if shade else GRID, lw=1.0 if shade else 0.75, ls="-" if shade else (0, (4, 3)), zorder=1)
    ax.scatter(xs, ys, s=area, color=colors, alpha=0.86, edgecolor=SURFACE, linewidth=1.5, zorder=3)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(axis="y")
    pos = {"tl": (0.01, 0.98, "left", "top"), "tr": (0.99, 0.98, "right", "top"),
           "bl": (0.01, 0.02, "left", "bottom"), "br": (0.99, 0.02, "right", "bottom")}
    for key, val in (corners or {}).items():
        x, y, ha, va = pos[key]
        if isinstance(val, str):
            ax.text(x, y, val, transform=ax.transAxes, ha=ha, va=va, fontsize=8, color=MUTED)
        else:
            head, sub, color = val
            ax.text(x, y, head, transform=ax.transAxes, ha=ha, va=va, fontsize=9, color=color, fontweight="bold")
            ax.text(x, y - 0.055, sub, transform=ax.transAxes, ha=ha, va=va, fontsize=7.5, color=color)
    if hline_label:
        ax.text(0.99, hline, hline_label + "  ", transform=ax.get_yaxis_transform(), ha="right", va="top", fontsize=7.5, color=MUTED)
    numbers = numbers or {}
    for i, no in numbers.items():
        ax.text(xs[i], ys[i], str(no), ha="center", va="center", fontsize=7.5, fontweight="bold", color="#ffffff", zorder=5)
    idx = [i for i in (label_only if label_only is not None else range(len(xs))) if i not in numbers]
    rest = [(xs[i], ys[i], area[i]) for i in range(len(xs)) if i not in idx]
    skipped = _place_labels(ax, [xs[i] for i in idx], [ys[i] for i in idx], [area[i] for i in idx], [names[i] for i in idx], rest)
    _save(fig, path)
    return skipped


def bump(path: Path, xlabels: list[str], ranks: dict[str, list[int | None]], cap: int = 10) -> None:
    """順位の入れ替わり。区間ごとの順位を線で結ぶ。cap より下はまとめて「cap+1 位以下」に置く。"""
    import math
    setup()
    fig, ax = plt.subplots(figsize=(WIDTH, 3.9))
    xs = list(range(len(xlabels)))
    for i, (name, rs) in enumerate(ranks.items()):
        ys = [min(r, cap + 1) if r else math.nan for r in rs]
        ax.plot(xs, ys, color=SERIES[i % len(SERIES)], lw=2, marker="o", ms=6.5, mec=SURFACE, mew=1.5, zorder=3 + len(ranks) - i)
        valid = [(x, y) for x, y in zip(xs, ys) if not math.isnan(y)]
        if valid:
            ax.annotate(_wrap(name, 10, 1), valid[-1], xytext=(9, 0), textcoords="offset points", ha="left", va="center",
                        fontsize=8, color=INK2)
            if valid[0][0] == 0:
                ax.annotate(_wrap(name, 10, 1), valid[0], xytext=(-9, 0), textcoords="offset points", ha="right",
                            va="center", fontsize=8, color=INK2)
    ax.set_ylim(cap + 1.6, 0.4)
    ax.set_yticks(list(range(1, cap + 2)))
    ax.set_yticklabels([f"{i} 位" for i in range(1, cap + 1)] + [f"{cap + 1} 位以下"])
    ax.set_xticks(xs)
    ax.set_xticklabels(xlabels)
    ax.set_xlim(-1.25, len(xs) - 1 + 1.0)
    ax.grid(axis="y")
    for sp in ("left", "bottom"):
        ax.spines[sp].set_visible(False)
    _save(fig, path)


def slope(path: Path, left: str, right: str, before: dict[str, float], after: dict[str, float], threshold: float = 1.5) -> None:
    """2 時点の構成比を線で結ぶ。threshold（pt）以上動いたものだけに色を付ける。"""
    setup()
    fig, ax = plt.subplots(figsize=(WIDTH * 0.72, 3.6))
    vals = list(before.values()) + list(after.values())
    gap = (max(vals) - min(vals) or 1) * 0.075

    def spread(d: dict) -> dict:
        out, last = {}, None
        for k in sorted(d, key=d.get):
            last = out[k] = d[k] if last is None else max(d[k], last + gap)
        return out

    ly, ry = spread(before), spread(after)
    for name in before:
        g = after[name] - before[name]
        color = UP if g >= threshold else (DOWN if g <= -threshold else QUIET)
        ax.plot([0, 1], [before[name], after[name]], color=color, lw=2.4 if color != QUIET else 1.6, marker="o", ms=6,
                mec=SURFACE, mew=1.5, zorder=3 if color != QUIET else 2)
        ax.text(-0.06, ly[name], f"{name}  {before[name]:.0f}%", ha="right", va="center", fontsize=8, color=INK2)
        ax.text(1.06, ry[name], f"{after[name]:.0f}%  {name}（{g:+.1f}）", ha="left", va="center", fontsize=8, color=INK,
                fontweight="bold" if color != QUIET else "normal")
    ax.set_xlim(-0.75, 1.95)
    ax.set_xticks([0, 1])
    ax.set_xticklabels([left, right])
    ax.set_yticks([])
    for sp in ax.spines.values():
        sp.set_visible(False)
    _save(fig, path)


def _stack(ax, x: float, shares: list[float], colors: list[str], width: float, n: int, min_label: float, faded_below: int) -> None:
    bottom = 0.0
    for v, color in zip(shares, colors):
        if v <= 0:
            continue
        ax.bar(x, v, bottom=bottom, width=width, color=color, edgecolor=SURFACE, linewidth=1.5,
               alpha=1.0 if n >= faded_below else 0.45)
        if v >= min_label and n >= faded_below:
            ax.text(x, bottom + v / 2, f"{v:.0f}", ha="center", va="center", fontsize=7.5, color=_ink_on(color))
        bottom += v


def stacked_share(path: Path, xlabels: list[str], cats: list[str], shares: list[list[float]], counts: list[int],
                  ylabel: str, colors: list[str] | None = None, legend_right: bool = False, width: float = WIDTH) -> None:
    """区間ごとの構成比（合計 100%）の縦の積み上げ。棒の上に件数を書く。5 件に満たない区間は薄く描く。"""
    from matplotlib.patches import Patch
    setup()
    colors = colors or [SERIES[i] if i < len(SERIES) else NEUTRAL for i in range(len(cats))]
    fig, ax = plt.subplots(figsize=(width, 3.2))
    for xi, row in enumerate(shares):
        _stack(ax, xi, row, colors, 0.64, counts[xi], 7, 5)
        ax.text(xi, 102, f"{counts[xi]} 件", ha="center", va="bottom", fontsize=7.5, color=MUTED)
    ax.set_xticks(range(len(xlabels)))
    ax.set_xticklabels(xlabels)
    ax.set_ylim(0, 100)
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.set_ylabel(ylabel)
    ax.spines["left"].set_visible(False)
    ax.grid(axis="y")
    handles = [Patch(facecolor=c, edgecolor="none", label=n) for n, c in zip(cats, colors)]
    if legend_right:
        ax.legend(handles=handles, loc="upper left", bbox_to_anchor=(1.01, 1.0), ncol=1, handlelength=1.0, handleheight=0.9, labelcolor=INK2)
    else:
        ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0, 1.07), ncol=min(len(cats), 4), handlelength=1.0,
                  handleheight=0.9, columnspacing=1.4, labelcolor=INK2)
    _save(fig, path)


def small_shares(path: Path, panels: list[tuple[str, list[list[float]], list[int]]], xlabels: list[str], cats: list[str],
                 ylabel: str, colors: list[str] | None = None) -> None:
    """構成比の積み上げを、小さな図にして横に並べる（課題ごとの解決手段の推移など）。"""
    from matplotlib.patches import Patch
    setup()
    colors = colors or [SERIES[i] if i < len(SERIES) else NEUTRAL for i in range(len(cats))]
    fig, axes = plt.subplots(1, len(panels), figsize=(WIDTH, 3.0), sharey=True, squeeze=False)
    for ax, (title, shares, counts) in zip(axes[0], panels):
        for xi, row in enumerate(shares):
            _stack(ax, xi, row, colors, 0.74, counts[xi], 24, 5)
            ax.text(xi, 102, f"{counts[xi]}", ha="center", va="bottom", fontsize=7, color=MUTED)
        ax.set_title(wrap2(title, 10), fontsize=8.5, color=INK, pad=16, loc="left")
        ax.set_xticks(range(len(xlabels)))
        ax.set_xticklabels(xlabels, fontsize=7)
        ax.set_ylim(0, 100)
        ax.set_yticks([0, 50, 100])
        ax.spines["left"].set_visible(False)
        ax.grid(axis="y")
    axes[0][0].set_ylabel(ylabel)
    fig.legend(handles=[Patch(facecolor=c, edgecolor="none", label=n) for n, c in zip(cats, colors)], loc="lower left",
               bbox_to_anchor=(0.06, 1.06), ncol=4, handlelength=1.0, handleheight=0.9, columnspacing=1.4, labelcolor=INK2)
    fig.subplots_adjust(wspace=0.12)
    _save(fig, path)


def _grid_axes(ax, rows: list[str], cols: list[str], col_width: int, row_width: int = 12) -> None:
    ax.set_xticks(range(len(cols)))
    ax.set_xticklabels([wrap2(c, col_width) for c in cols])
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([wrap2(r, row_width) for r in rows])
    ax.xaxis.tick_top()
    ax.set_xticks([x - 0.5 for x in range(len(cols) + 1)], minor=True)
    ax.set_yticks([y - 0.5 for y in range(len(rows) + 1)], minor=True)
    ax.grid(which="minor", color=SURFACE, linewidth=2)
    ax.tick_params(which="minor", length=0)
    ax.set_xlim(-0.5, len(cols) - 0.5)
    ax.set_ylim(len(rows) - 0.5, -0.5)
    for sp in ax.spines.values():
        sp.set_visible(False)


def heatmap_div(path: Path, rows: list[str], cols: list[str], matrix: list[list[float]], sub: list[list[str]] | None = None,
                fmt: str = "{:+.1f}", vmax: float | None = None, center: float = 0.0, log: bool = False,
                dim: list[list[bool]] | None = None) -> None:
    """増減や厚薄を、青（増・厚）と赤（減・薄）で塗る表。sub はセルの 2 行目（件数など）。

    log=True のときは値を比として扱い、center（ふつう 1.0）を中央に、vmax 倍と 1/vmax 倍を両端にする。dim のセルは数値を薄くする。"""
    import math
    from matplotlib.patches import Rectangle
    setup()
    nr, nc = len(rows), len(cols)
    flat = [v for r in matrix for v in r]
    if log:
        vmax = vmax or 3.0
        t_of = lambda v: math.log(max(v, 1e-9) / center) / math.log(vmax)      # noqa: E731
    else:
        vmax = vmax or max([abs(v - center) for v in flat] + [1e-9])
        t_of = lambda v: (v - center) / vmax                                    # noqa: E731
    fig, ax = plt.subplots(figsize=(WIDTH, 0.5 * nr + 1.2))
    _grid_axes(ax, rows, cols, max(5, int(40 / max(nc, 1))))
    for i in range(nr):
        for j in range(nc):
            color = _div_color(t_of(matrix[i][j]))
            ax.add_patch(Rectangle((j - 0.5, i - 0.5), 1, 1, facecolor=color, edgecolor="none", zorder=0))
            ink = _ink_on(color)
            faded = bool(dim and dim[i][j])
            ax.text(j, i - (0.1 if sub else 0), fmt.format(matrix[i][j]), ha="center", va="center", fontsize=8.5, color=ink,
                    alpha=0.5 if faded else 1.0)
            if sub:
                ax.text(j, i + 0.28, sub[i][j], ha="center", va="center", fontsize=6.5, color=ink, alpha=0.75)
    _save(fig, path)


def heatmap_sub(path: Path, rows: list[str], cols: list[str], matrix: list[list[float]], sub: list[list[str]],
                bold: list[list[bool]] | None = None) -> None:
    """件数を青の濃淡で塗り（既存のヒートマップと同じ）、各セルの 2 行目に補足（直近比率など）を書く。"""
    from matplotlib.patches import Rectangle
    setup()
    nr, nc = len(rows), len(cols)
    vmax = max([v for r in matrix for v in r] + [1])
    fig, ax = plt.subplots(figsize=(WIDTH, 0.58 * nr + 1.25))
    _grid_axes(ax, rows, cols, max(5, int(40 / max(nc, 1))))
    for i in range(nr):
        for j in range(nc):
            v = matrix[i][j]
            level = min(len(SEQ) - 3, int(round((v / vmax) * (len(SEQ) - 3))))
            color = "#f0efec" if v == 0 else SEQ[level]
            ax.add_patch(Rectangle((j - 0.5, i - 0.5), 1, 1, facecolor=color, edgecolor="none", zorder=0))
            ink = MUTED if v == 0 else _ink_on(color)
            ax.text(j, i - (0.14 if sub[i][j] else 0), f"{v:.0f}", ha="center", va="center", fontsize=9.5, color=ink)
            if sub[i][j]:
                strong = bool(bold and bold[i][j])
                ax.text(j, i + 0.27, sub[i][j], ha="center", va="center", fontsize=6.8, color=ink,
                        fontweight="bold" if strong else "normal", alpha=1.0 if strong else 0.8)
    _save(fig, path)


def rank_div(path: Path, names: list[str], values: list[float], notes: list[str], xlabel: str, split: int | None = None) -> None:
    """増減の順位。正は青で右へ、負は赤で左へ伸ばす。split の位置に区切りの線を引く。"""
    setup()
    n = len(names)
    fig, ax = plt.subplots(figsize=(WIDTH, 0.36 * n + 0.9))
    for i, v in enumerate(values):
        y = n - 1 - i
        ax.barh(y, v, height=0.62, color=UP if v >= 0 else DOWN)
        ax.text(v + (0.12 if v >= 0 else -0.12), y, f"{v:+.1f}{notes[i]}", ha="left" if v >= 0 else "right", va="center",
                fontsize=7.5, color=INK2)
    ax.set_yticks(range(n))
    ax.set_yticklabels(names[::-1], fontsize=8)
    ax.axvline(0, color=AXIS, lw=1.0)
    if split:
        ax.axhline(n - split - 0.5, color=GRID, lw=0.75, ls=(0, (4, 3)))
    m = max([abs(v) for v in values] + [1]) * 1.45
    ax.set_xlim(-m, m)
    ax.set_xlabel(xlabel)
    ax.spines["left"].set_visible(False)
    ax.grid(axis="x")
    _save(fig, path)


def mekko(path: Path, cols: list[str], widths: list[float], cats: list[str], shares: list[list[float]],
          foot: list[tuple[str, list[str]]], ylabel: str) -> None:
    """柱の幅が規模、柱の中が内訳の図。面積がそのまま件数になる。foot は柱の下に並べる行（見出し、柱ごとの値）。"""
    from matplotlib.patches import Patch
    setup()
    colors = [SERIES[i] if i < len(SERIES) else NEUTRAL for i in range(len(cats))]
    fig, ax = plt.subplots(figsize=(WIDTH, 3.9))
    total, x0 = sum(widths) or 1, 0.0
    for ci, name in enumerate(cols):
        w = widths[ci] / total * 100
        bottom = 0.0
        for v, color in zip(shares[ci], colors):
            if v <= 0:
                continue
            ax.bar(x0, v, width=w, bottom=bottom, align="edge", color=color, edgecolor=SURFACE, linewidth=1.5)
            if v >= 13 and w >= 9:
                ax.text(x0 + w / 2, bottom + v / 2, f"{v:.0f}", ha="center", va="center", fontsize=7.5, color=_ink_on(color))
            bottom += v
        ax.text(x0 + w / 2, 103, wrap2(name, 5 if w >= 13 else 3), ha="center", va="bottom", fontsize=8 if w >= 13 else 7,
                color=INK, linespacing=1.15)
        for k, (_, vals) in enumerate(foot):
            ax.text(x0 + w / 2, -5 - 8 * k, vals[ci], ha="center", va="top", fontsize=8, color=INK2 if k == 0 else INK)
        x0 += w
    for k, (head, _) in enumerate(foot):
        ax.text(-1.5, -5 - 8 * k, head, ha="right", va="top", fontsize=7.5, color=MUTED)
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.set_xticks([])
    ax.set_yticks([0, 50, 100])
    ax.set_ylabel(ylabel)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_visible(False)
    fig.legend(handles=[Patch(facecolor=c, edgecolor="none", label=n) for n, c in zip(cats, colors)], loc="lower left",
               bbox_to_anchor=(0.1, 1.04), ncol=3, handlelength=1.0, handleheight=0.9, columnspacing=1.4, labelcolor=INK2)
    _save(fig, path)
