"""エージェントに読ませる文献の抽出（仕様書 4.5）。

- screening：母集団の点検用に無作為に 40 件。
- taxonomy：分類軸の定義用に、年で層化して 120 件。
- labeling：ラベル付け用に 50 件ずつの束。1,500 ファミリーを超えるときは年と出願人で層化して抽出する。
"""

from __future__ import annotations

import hashlib
import random

import pandas as pd

from .common import QaError, Run, load_settings, write_json, write_jsonl
from .ingest import load_corpus


def _seed(run: Run, purpose: str) -> int:
    return int(hashlib.sha256(f"{run.dir.name}:{purpose}".encode()).hexdigest()[:8], 16)


def _record(row: pd.Series, body: int = 700, extra: int = 350) -> dict:
    """エージェントに渡す 1 文献。要約が無ければ AI 要約か請求項で補う。"""
    rec = {"doc_id": row["doc_id"], "year": None if pd.isna(row["year"]) else int(row["year"]),
           "applicants": list(row["applicants"])[:3], "title": row["title"], "abstract": str(row["abstract"])[:body]}
    more = str(row.get("ai_summary") or "") or str(row.get("claim_1") or "")
    if more:
        rec["summary_or_claim"] = more[:extra]
    return rec


def _stratified(df: pd.DataFrame, n: int, seed: int, keys: list[str]) -> pd.DataFrame:
    """層ごとに件数の比で割り当てて抽出する（どの層も最低 1 件）。"""
    if len(df) <= n:
        return df
    rng = random.Random(seed)
    groups = list(df.groupby(keys, dropna=False))
    picked: list[int] = []
    for _, g in groups:
        k = max(1, round(n * len(g) / len(df)))
        idx = list(g.index)
        rng.shuffle(idx)
        picked += idx[:k]
    rng.shuffle(picked)
    if len(picked) < n:
        rest = [i for i in df.index if i not in set(picked)]
        rng.shuffle(rest)
        picked += rest[:n - len(picked)]
    return df.loc[sorted(picked[:n])]


def sample(run: Run, purpose: str) -> dict:
    cfg = load_settings()
    df = load_corpus(run)
    if df.empty:
        raise QaError("文献が 0 件")
    if purpose == "screening":
        n = min(int(cfg.get("screening_sample", 40)), len(df))
        pick = df.sample(n=n, random_state=_seed(run, purpose) % (2 ** 31))
        path = run.patent / "screening_sample.jsonl"
        write_jsonl(path, [_record(r) for _, r in pick.iterrows()])
        return {"purpose": purpose, "n": n, "file": str(path)}

    df = df.assign(_bucket=(df["year"].fillna(0).astype(int) // 3))
    if purpose == "taxonomy":
        pick = _stratified(df, int(cfg.get("taxonomy_sample", 120)), _seed(run, purpose), ["_bucket"])
        path = run.patent / "taxonomy_sample.jsonl"
        write_jsonl(path, [_record(r, body=500, extra=250) for _, r in pick.iterrows()])
        return {"purpose": purpose, "n": len(pick), "file": str(path)}

    if purpose == "labeling":
        cap = int(cfg.get("max_labeled", 1500))
        sampled = len(df) > cap
        if sampled:
            top = set(df.explode("applicants")["applicants"].value_counts().head(20).index)
            df = df.assign(_app=df["applicants"].map(lambda xs: next((a for a in xs if a in top), "その他")))
            df = _stratified(df, cap, _seed(run, purpose), ["_bucket", "_app"])
        size = int(cfg.get("batch_size", 50))
        batches = run.patent / "batches"
        batches.mkdir(parents=True, exist_ok=True)
        for old in batches.glob("batch_*.jsonl"):
            old.unlink()
        recs = [_record(r) for _, r in df.iterrows()]
        files = []
        for i in range(0, len(recs), size):
            p = batches / f"batch_{i // size + 1:03d}.jsonl"
            write_jsonl(p, recs[i:i + size])
            files.append(p.name)
        plan = {"total": int(len(load_corpus(run))), "selected": len(recs), "sampled": sampled, "batch_size": size,
                "batches": files, "doc_ids": [r["doc_id"] for r in recs]}
        write_json(run.patent / "labeling_plan.json", plan)
        return {"purpose": purpose, "n": len(recs), "sampled": sampled, "batches": len(files),
                "dir": str(batches), "answers": str(run.patent / "labels")}
    raise QaError("purpose は screening / taxonomy / labeling のいずれか")
