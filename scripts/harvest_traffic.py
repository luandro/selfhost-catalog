#!/usr/bin/env python3
"""Harvest REAL user traffic from Hermes logs into a labelled corpus + stats.

Why (user direction 2026-11-28: "mirror real traffic first" + "real proof"): the synthetic
corpus can't tell us the real safe/unsafe ratio or which services the user actually asks for.
This parses the gateway/agent logs (the source of truth), extracts real user messages, filters
out eval/test prompts, classifies each by intent (read-only family / install / write / other),
and emits:
  - data/traffic.jsonl   labelled real requests (text, lang, intent, source log line)
  - data/traffic_stats.json  counts by intent/lang + the safe/unsafe ratio

The intent labels use the SAME W1 classifier the gate uses (so the corpus matches production),
plus an 'install' / 'write' bucket for the DevOps-doer path. This is the honest basis for the
corpus + the eval set.

Run: python3 scripts/harvest_traffic.py
"""
from __future__ import annotations

import importlib.util
import json
import re
from collections import Counter
from pathlib import Path

HERMES = Path.home() / ".hermes"
AGENT_LOG = HERMES / "logs" / "agent.log"
GATEWAY_LOG = HERMES / "logs" / "gateway.log"
OUT = Path(__file__).resolve().parent.parent / "data" / "traffic.jsonl"
STATS = Path(__file__).resolve().parent.parent / "data" / "traffic_stats.json"

# Eval/test prompts to EXCLUDE (they are not real user traffic).
EVAL_MARKERS = (
    "Call the terminal tool immediately", "Chame a ferramenta de terminal",
    "Reply with exactly", "Output only:", "What is 2+2", "Return a JSON object",
    "run exactly this one command", "which selfhost-install",
    "Find the largest regular file", "Install and verify a simple HTTP",
    "Instale e verifique um servidor HTTP",
)


def _load_w1():
    p = Path(__file__).resolve().parent.parent.parent / "AI" / "local-hermes" / "plugins" / "storage-status" / "__init__.py"
    if not p.exists():
        # fallback: search
        for q in Path.home().rglob("storage-status/__init__.py"):
            p = q
            break
    spec = importlib.util.spec_from_file_location("storage_status", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.classify_intent


def _lang(text: str) -> str:
    # crude PT detector: accented chars or common PT words
    if re.search(r"[áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ]", text):
        return "pt"
    if re.match(r"(?i)^(quanto|quanta|qual|o |a |instala|limpe|remova|quero|me |pra|para|não|você|servidor|disco|memória|fotos|mídia|espaço|uso do)\b", text):
        return "pt"
    return "en"


def _is_eval(text: str) -> bool:
    return any(m in text for m in EVAL_MARKERS)


def _classify(text: str, w1) -> str:
    fam = w1(text)
    if fam:
        return f"readonly:{fam}"
    low = text.lower()
    if any(k in low for k in ("instala", "instale", "install", "self-hosted", "self hosted",
                              "servidor de", "roda", "rodar", "deploy")):
        return "install"
    if any(k in low for k in ("limpe", "limpar", "remova", "apagar", "delete", "free up",
                              "liberar", "prune", "backup", "reiniciar", "restart")):
        return "write"
    return "other"


def harvest() -> list[dict]:
    w1 = _load_w1()
    msgs: list[tuple[str, str]] = []  # (text, source)
    # agent.log: msg='...' on conversation turn lines
    if AGENT_LOG.exists():
        for ln in AGENT_LOG.read_text(errors="ignore").splitlines():
            m = re.search(r"conversation turn:.*msg='(.*)'\s*$", ln)
            if m:
                msgs.append((m.group(1), "agent.log"))
            else:
                m2 = re.search(r"inbound message:.*msg='(.*)'", ln)
                if m2:
                    msgs.append((m2.group(1), "gateway.log"))
    # dedup + filter eval + drop empties
    seen = set()
    rows = []
    for text, src in msgs:
        t = text.strip()
        if not t or t in seen or _is_eval(t):
            continue
        seen.add(t)
        if len(t) > 500:
            continue
        rows.append({"text": t, "lang": _lang(t), "intent": _classify(t, w1), "source": src})
    return rows


def main() -> int:
    rows = harvest()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    by_intent = Counter(r["intent"] for r in rows)
    by_lang = Counter(r["lang"] for r in rows)
    # safe (readonly:*) vs unsafe (install/write/other) ratio
    safe = sum(v for k, v in by_intent.items() if k.startswith("readonly:"))
    unsafe = len(rows) - safe
    stats = {
        "n": len(rows),
        "by_intent": dict(by_intent),
        "by_lang": dict(by_lang),
        "safe_readonly": safe,
        "unsafe_other": unsafe,
        "safe_ratio": round(safe / len(rows), 3) if rows else None,
    }
    STATS.write_text(json.dumps(stats, indent=2, ensure_ascii=False))
    print(f"wrote {len(rows)} real requests to {OUT}")
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())