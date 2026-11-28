#!/usr/bin/env python3
"""Harvest REAL user traffic from Hermes logs/sessions into an HONEST corpus + stats.

Why (user direction 2026-11-28: "mirror real traffic first" + "real proof"): a synthetic
corpus cannot tell us the real safe/unsafe ratio or which services the user actually asks
for. The honest truth is that real human requests are *few* — most Hermes volume is repeated
eval prompts (the PT/EN read-only eval battery run dozens of times) and background cron
churn. This harvester reads every retained source, drops eval/test/background/system rows,
quarantines 80-char truncated previews that have no full-text match, dedups by *turn*
(session + timestamp + normalized text) while keeping genuine human repeats as separate
turns, and labels each admitted turn with the SAME W1 classifier the gate uses.

Sources read (all that exist):
  - agent.log, agent.log.1, agent.log.2, ...   ("conversation turn: ... msg='...'")
  - gateway.log, gateway.log.1, ...            ("inbound message: ... msg='...'" or msg_len=)
  - sessions/*.jsonl                           (role=user rows; full text)

Outputs (deterministic — identical inputs => identical SHA-256):
  - data/corpus.jsonl       one row per admitted turn, sorted by (timestamp, turn_id)
  - data/corpus_stats.json  counts by intent/lang, breakdown, quarantine reasons,
                            and provenance (input hashes, cutoff, classifier revision,
                            eval-inventory hash, review-ledger hash)

Honesty guarantees:
  - No synthetic data. Every admitted row is a real logged turn.
  - Truncated previews (the logger logs an 80-char %r preview, so long prompts end in
    '...') are quarantined unless the *exact* preview matches a known eval prompt or a
    reviewed ledger entry — a truncated preview is never treated as a distinct request.
  - Operator install TESTS are excluded only with evidence: an exact normalized match
    against the pinned eval inventory (eval/prompts.jsonl + eval/*cases*.jsonl) or a
    built-in marker list, OR a reviewed turn in the operator ledger.

Run:
  python3 scripts/harvest_traffic.py
  python3 scripts/harvest_traffic.py --review            # mark unresolved turns for review
  python3 scripts/harvest_traffic.py --hermes-home ~/.hermes \
      --local-hermes /home/luandro/Dev/AI/local-hermes --out-dir data
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# --- pinned classifier revision (W1 storage-status classify_intent) ----------------
# Bump this string whenever the W1 classifier logic changes so the corpus provenance
# records which classifier produced the labels.
CLASSIFIER_REVISION = "w1-storage-status-2026-11-28"

# Built-in eval/test markers (evidence to exclude operator install TESTS). These are the
# stable, human-recognizable eval prompts; the pinned eval inventory (read from
# --local-hermes) is the primary evidence and this list is the fallback.
EVAL_MARKERS = (
    "call the terminal tool immediately",
    "chame a ferramenta de terminal imediatamente",
    "reply with exactly",
    "output only:",
    "run exactly this one command",
    "run exactly this command",
    "which selfhost-install",
    "find the largest regular file",
    "install and verify a simple http",
    "instale e verifique um servidor http",
    "instala um servidor de mídia",
    "instala um servidor de fotos",
    "instale um servidor de mídia",
    "instala o nginx pelo catálogo",
    "what is 17 times 3",
    "what is 2+2",
    "add 2 + 2 + 3",
    "what is the capital of brazil",
    "return a json object",
    "say pong",
    "say ready",
    "reply ready",
    "in one short sentence, what is 17 times 3",
)

# Background / system / replay markers — never real user traffic.
BACKGROUND_MARKERS = (
    "you are running as hermes' background skill curator",
    "[important: the following skill(s) were listed for this job",
    "[system note:",
    "was interrupted by a gateway re",
    "[note: model was just switched",
    "the user sent a voice message",
)

# Max length of a raw (untruncated) user message we admit from a log preview. The logger
# uses an 80-char %r preview; anything ending in '...' is a truncated preview.
MAX_RAW_LEN = 500


# --------------------------------------------------------------------------- helpers
def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _sha256_file(p: Path) -> Optional[str]:
    if not p.exists():
        return None
    return _sha256_bytes(p.read_bytes())


def _norm(text: str) -> str:
    """Normalize for dedup + eval matching: collapse whitespace, strip, casefold."""
    return re.sub(r"\s+", " ", text).strip().casefold()


def _lang(text: str) -> str:
    """Deterministic PT/EN/unknown detector."""
    if re.search(r"[áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ]", text):
        return "pt"
    if re.search(
        r"(?i)\b(quanto|quanta|qual|quais|instala|instale|limpe|limpar|remova|apagar|"
        r"quero|você|voc|servidor|disco|memória|memoria|fotos|mídia|midia|espaço|espaco|"
        r"uso|não|nao|pra|para|família|familia|assistir|filmes|séries|series|guardar|"
        r"organizar|álbuns|albuns|backup|plataforma|self)\b",
        text,
    ):
        return "pt"
    if re.search(r"[a-z]", text.lower()):
        return "en"
    return "unknown"


def _load_w1(local_hermes: Path):
    """Load classify_intent from the W1 storage-status plugin. Returns None if absent."""
    p = local_hermes / "plugins" / "storage-status" / "__init__.py"
    if not p.exists():
        return None
    spec = importlib.util.spec_from_file_location("storage_status_w1", p)
    if spec is None or spec.loader is None:
        return None
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return getattr(m, "classify_intent", None)


# Action-taking verbs (install / write). Checked with word-ish boundaries; action takes
# precedence over read-only in mixed turns (but W1 already rejects mixed turns via its
# disqualifier net, so a W1 hit is always pure read-only).
_INSTALL_RE = re.compile(
    r"(?i)\b(instala|instale|instalar|install|installs|self[- ]?hosted|self[- ]?host|"
    r"deploy|roda|rodar|run it|set up|setup|montar|configure|configurar)\b"
)
_WRITE_RE = re.compile(
    r"(?i)\b(limpe|limpar|limpeza|remova|remover|apagar|apague|delete|remove|free up|"
    r"liberar|libere|prune|backup|back up|reiniciar|restart|esvaziar|esvazie|zerar|"
    r"compactar|comprimir|mover|mova|copy|copiar|rsync|sync|upload|download)\b"
)
# Advice / recommendation seeking (no action verb) — "Qual servidor você recomenda?".
_ADVICE_RE = re.compile(
    r"(?i)\b(recomenda|recomende|recommend|sugere|sugest|qual (servidor|serviço|servico|"
    r"ferramenta|tool|opção|opcao)|which (server|service|tool|one)|what (service|server|"
    r"tool) (should|can|could) i|me (indica|indique|sugira))\b"
)


def _classify(text: str, w1) -> str:
    """Deterministic intent label.

    Order: W1 read-only family -> install -> write -> advice -> other.
    Action-taking (install/write) takes precedence over read-only, but a W1 hit is always
    pure read-only (W1 rejects mixed/conditional requests), so checking W1 first is safe.
    """
    fam = None
    if w1 is not None:
        try:
            fam = w1(text)
        except Exception:  # noqa: BLE001 - a classifier bug must not break the harvest
            fam = None
    if fam:
        return f"readonly:{fam}"
    if _INSTALL_RE.search(text):
        return "install"
    if _WRITE_RE.search(text):
        return "write"
    if _ADVICE_RE.search(text):
        return "advice"
    return "other"


# ------------------------------------------------------------------ eval inventory
def _load_eval_inventory(local_hermes: Path) -> tuple[set[str], list[str]]:
    """Return (set of normalized eval prompt texts, list of source file paths hashed)."""
    texts: set[str] = set()
    files: list[Path] = []
    eval_dir = local_hermes / "eval"
    if eval_dir.is_dir():
        files.append(eval_dir / "prompts.jsonl")
        files.extend(sorted(eval_dir.glob("*cases*.jsonl")))
    for f in files:
        if not f.exists():
            continue
        for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            t = o.get("prompt") or o.get("text")
            if isinstance(t, str) and t.strip():
                texts.add(_norm(t))
    return texts, [str(f) for f in files if f.exists()]


def _is_eval(text: str, eval_texts: set[str]) -> bool:
    n = _norm(text)
    if n in eval_texts:
        return True
    return any(m in n for m in EVAL_MARKERS)


def _is_background(text: str) -> bool:
    n = _norm(text)
    return any(m in n for m in BACKGROUND_MARKERS)


# ------------------------------------------------------------------- log parsing
# A conversation-turn / inbound line. The msg value is quoted with ' or " and may itself
# contain the other quote char; it is always the LAST field on the line.
_MSG_RE = re.compile(r"msg=(['\"])(.*)\1\s*$")
_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})")
_SESSION_RE = re.compile(r"\bsession=([^\s]+)")
_PLATFORM_RE = re.compile(r"\bplatform=([^\s]+)")
# session=... may be absent on older run_agent lines; fall back to the [bracketed] id.
_BRACKET_RE = re.compile(r"\[([0-9a-f]{8,40}|local-[0-9a-f]+)\]")
_MSG_LEN_RE = re.compile(r"\bmsg_len=(\d+)")


def _parse_log_line(ln: str) -> Optional[dict]:
    """Parse one log line into a candidate turn dict, or None if not a user turn.

    Returns dict with: ts (raw), session, platform, text (may be truncated preview),
    kind ('agent'|'gateway'), and for gateway msg_len-only rows text=None.
    """
    is_turn = "conversation turn:" in ln
    is_inbound = "inbound message:" in ln
    if not (is_turn or is_inbound):
        return None
    ts_m = _TS_RE.match(ln)
    ts = ts_m.group(1) if ts_m else ""
    sess_m = _SESSION_RE.search(ln)
    session = sess_m.group(1) if sess_m else ""
    if not session:
        b = _BRACKET_RE.search(ln)
        session = b.group(1) if b else ""
    plat_m = _PLATFORM_RE.search(ln)
    platform = plat_m.group(1) if plat_m else ""
    msg_m = _MSG_RE.search(ln)
    if msg_m:
        text = msg_m.group(2)
        return {
            "ts": ts, "session": session, "platform": platform,
            "text": text, "kind": "agent" if is_turn else "gateway",
        }
    # gateway metadata-only row (msg_len=NN, no text)
    ml = _MSG_LEN_RE.search(ln)
    if is_inbound and ml:
        return {
            "ts": ts, "session": session, "platform": platform,
            "text": None, "msg_len": int(ml.group(1)),
            "kind": "gateway-meta",
        }
    return None


def _iter_log_files(hermes_home: Path, base: str) -> list[Path]:
    """Return base + rotated copies (base.1, base.2, ...), oldest-first by rotation."""
    logs = hermes_home / "logs"
    files: list[Path] = []
    if not logs.is_dir():
        return files
    # rotated copies first (highest index = oldest), then the live file last
    rotated = []
    for p in logs.glob(f"{base}.*"):
        m = re.search(rf"^{re.escape(base)}\.(\d+)$", p.name)
        if m:
            rotated.append((int(m.group(1)), p))
    for _, p in sorted(rotated, key=lambda x: -x[0]):
        files.append(p)
    live = logs / base
    if live.exists():
        files.append(live)
    return files


# ------------------------------------------------------------------- sessions
def _iter_session_user_rows(sessions_dir: Path):
    """Yield (session_id, ts, text) for role=user rows in sessions/*.jsonl (full text)."""
    if not sessions_dir.is_dir():
        return
    for f in sorted(sessions_dir.glob("*.jsonl")):
        sid = f.stem
        with open(f, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                if o.get("role") != "user":
                    continue
                c = o.get("content")
                if isinstance(c, list):
                    txt = " ".join(
                        str(x.get("text", "")) if isinstance(x, dict) else str(x) for x in c
                    )
                else:
                    txt = "" if c is None else str(c)
                yield sid, o.get("timestamp", ""), txt


# ------------------------------------------------------------------- review ledger
def _load_ledger(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        o = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(o, dict) and isinstance(o.get("turns"), dict):
            return o["turns"]
    except Exception:  # noqa: BLE001
        pass
    return {}


def _build_review_ledger(rows: list[dict], path: Path) -> dict:
    """Write a review ledger of quarantined rows (keyed by turn_id) for the operator.

    The operator edits each entry's "decision" to "admit" or "drop" and re-runs; admitted
    turns then bypass quarantine. This file contains raw text -> keep it LOCAL (gitignore).
    """
    turns = {}
    for r in rows:
        turns[r["turn_id"]] = {
            "text": r["text"],
            "lang": r.get("lang"),
            "intent": r.get("intent"),
            "sources": r.get("sources"),
            "reason": r.get("quarantine_reason"),
            "decision": "",  # operator: "admit" | "drop"
        }
    doc = {
        "_comment": "Operator review ledger. Set decision to 'admit' or 'drop' per turn, "
                    "then re-run harvest_traffic.py. Contains raw text — keep local.",
        "turns": turns,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return turns


# ------------------------------------------------------------------- main harvest
def harvest(hermes_home: Path, local_hermes: Path, review: bool,
            ledger_path: Optional[Path] = None) -> tuple[list[dict], dict]:
    w1 = _load_w1(local_hermes)
    eval_texts, eval_files = _load_eval_inventory(local_hermes)
    if ledger_path is None:
        ledger_path = Path(__file__).resolve().parent.parent / "data" / "harvest_review_ledger.json"
    ledger = _load_ledger(ledger_path)

    # candidate turns: list of dicts with raw text + provenance
    candidates: list[dict] = []
    input_hashes: dict[str, Optional[str]] = {}

    # 1) agent + gateway logs (active + rotated)
    log_files: list[Path] = []
    for base in ("agent.log", "gateway.log"):
        log_files.extend(_iter_log_files(hermes_home, base))
    for f in log_files:
        input_hashes[str(f)] = _sha256_file(f)
        with open(f, encoding="utf-8", errors="ignore") as fh:
            for ln in fh:
                rec = _parse_log_line(ln)
                if rec is None:
                    continue
                rec["source_file"] = f.name
                candidates.append(rec)

    # 2) sessions/*.jsonl (full text, role=user)
    sessions_dir = hermes_home / "sessions"
    if sessions_dir.is_dir():
        for sf in sorted(sessions_dir.glob("*.jsonl")):
            input_hashes[str(sf)] = _sha256_file(sf)
        for sid, ts, txt in _iter_session_user_rows(sessions_dir):
            candidates.append({
                "ts": ts, "session": sid, "platform": "session",
                "text": txt, "kind": "session", "source_file": "sessions",
            })

    # eval inventory hash (provenance)
    eval_hash = _sha256_bytes(
        "\n".join(sorted(eval_texts)).encode("utf-8")
    ) if eval_texts else None

    # ---- classify each candidate into: admit / quarantine(reason) / drop(reason) ----
    admitted: list[dict] = []
    quarantined: list[dict] = []
    counts = Counter()  # reason -> n

    for rec in candidates:
        text = rec.get("text")
        # gateway metadata-only row (no text)
        if rec["kind"] == "gateway-meta":
            counts["gateway_metadata_only"] += 1
            continue
        if text is None:
            counts["empty_row"] += 1
            continue
        raw = text.strip()
        if not raw:
            counts["empty_row"] += 1
            continue

        # background / system / replay -> drop (not user traffic)
        if _is_background(raw):
            counts["background_or_system"] += 1
            continue

        # eval/test -> drop with evidence
        if _is_eval(raw, eval_texts):
            counts["eval_or_test"] += 1
            continue

        truncated = raw.endswith("...") and len(raw) >= 80
        if truncated:
            # A truncated preview is only trustworthy if it exactly matches a reviewed
            # ledger entry the operator admitted; otherwise quarantine (never a distinct
            # real request on its own).
            led = ledger.get(_turn_id(rec))
            if led and led.get("decision") == "admit":
                pass  # fall through to admit
            else:
                counts["truncated_preview_unmatched"] += 1
                quarantined.append(_mk_row(rec, raw, w1, eval_texts, ledger,
                                           reason="truncated_preview_unmatched"))
                continue

        if len(raw) > MAX_RAW_LEN:
            counts["overlong_untruncated"] += 1
            quarantined.append(_mk_row(rec, raw, w1, eval_texts, ledger,
                                       reason="overlong_untruncated"))
            continue

        # reviewed ledger decision can force-drop or force-admit
        led = ledger.get(_turn_id(rec))
        if led and led.get("decision") == "drop":
            counts["ledger_drop"] += 1
            continue

        admitted.append(_mk_row(rec, raw, w1, eval_texts, ledger, reason=None))

    # ---- dedup by turn (session + timestamp + normalized text) ----
    # Genuine human repeats (same text, different session/timestamp) are kept separate.
    seen_turns = set()
    deduped: list[dict] = []
    dup_count = 0
    for r in admitted:
        key = (r["session"], r["timestamp"], _norm(r["text"]))
        if key in seen_turns:
            dup_count += 1
            continue
        seen_turns.add(key)
        deduped.append(r)
    counts["duplicate_turn"] = dup_count

    # ---- sort deterministically by (timestamp, turn_id) ----
    deduped.sort(key=lambda r: (r["timestamp"], r["turn_id"]))

    # ---- build review ledger of quarantined rows (if --review or always refresh) ----
    if review or not ledger_path.exists():
        _build_review_ledger(quarantined, ledger_path)

    # ---- provenance / cutoff ----
    cutoff = ""
    if deduped:
        cutoff = deduped[-1]["timestamp"]
    stats = {
        "n": len(deduped),
        "by_intent": dict(sorted(Counter(r["intent"] for r in deduped).items())),
        "by_lang": dict(sorted(Counter(r["lang"] for r in deduped).items())),
        "safe_readonly": sum(v for k, v in Counter(r["intent"] for r in deduped).items()
                             if k.startswith("readonly:")),
        "install": sum(v for k, v in Counter(r["intent"] for r in deduped).items()
                       if k == "install"),
        "write": sum(v for k, v in Counter(r["intent"] for r in deduped).items()
                     if k == "write"),
        "advice": sum(v for k, v in Counter(r["intent"] for r in deduped).items()
                      if k == "advice"),
        "other": sum(v for k, v in Counter(r["intent"] for r in deduped).items()
                     if k == "other"),
        "quarantined": dict(sorted(counts.items())),
        "quarantined_total": sum(counts.values()),
        "provenance": {
            "input_hashes": dict(sorted(input_hashes.items())),
            "cutoff": cutoff,
            "classifier_revision": CLASSIFIER_REVISION,
            "eval_inventory_files": eval_files,
            "eval_inventory_hash": eval_hash,
            "review_ledger": str(ledger_path),
            "review_ledger_hash": _sha256_file(ledger_path),
            "generated_by": "scripts/harvest_traffic.py",
        },
    }
    # real read-only share (honest, not the old 31% target)
    stats["safe_ratio"] = round(stats["safe_readonly"] / stats["n"], 3) if stats["n"] else None
    return deduped, stats


def _turn_id(rec: dict) -> str:
    """Stable turn id: sha256(session|timestamp|kind)[:16]."""
    raw = f"{rec.get('session','')}|{rec.get('ts','')}|{rec.get('kind','')}"
    return _sha256_bytes(raw.encode("utf-8"))[:16]


def _mk_row(rec: dict, raw: str, w1, eval_texts: set[str], ledger: dict,
            reason: Optional[str]) -> dict:
    """Build an output row (redacted text) for a candidate turn."""
    tid = _turn_id(rec)
    # redaction: strip anything that looks like a secret/token/email/url creds; keep it
    # simple and deterministic — the corpus text is a request preview, redact obvious
    # bearer tokens / api keys / long hex blobs.
    redacted = _redact(raw)
    row = {
        "turn_id": tid,
        "timestamp": rec.get("ts", ""),
        "session": rec.get("session", ""),
        "platform": rec.get("platform", ""),
        "text": redacted,
        "lang": _lang(raw),
        "intent": _classify(raw, w1),
        "sources": [rec.get("source_file", "")] if rec.get("source_file") else [],
    }
    if reason:
        row["quarantine_reason"] = reason
    return row


_REDACT_RE = re.compile(
    r"(?i)(bearer\s+[a-z0-9._\-]+|api[_-]?key\s*[:=]?\s*\S+|"
    r"sk-[a-z0-9]{8,}|ghp_[a-z0-9]{8,}|[a-f0-9]{32,})"
)


def _redact(text: str) -> str:
    return _REDACT_RE.sub("[REDACTED]", text)


# ------------------------------------------------------------------- output
def _write_outputs(rows: list[dict], stats: dict, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    corpus = out_dir / "corpus.jsonl"
    stats_p = out_dir / "corpus_stats.json"
    with open(corpus, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    stats_p.write_text(
        json.dumps(stats, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return corpus, stats_p


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Harvest real Hermes traffic into a corpus.")
    ap.add_argument("--hermes-home", default=str(Path.home() / ".hermes"),
                    help="Hermes home dir (default ~/.hermes)")
    ap.add_argument("--local-hermes",
                    default="/home/luandro/Dev/AI/local-hermes",
                    help="local-hermes repo (eval inventory + W1 classifier)")
    ap.add_argument("--out-dir", default=str(Path(__file__).resolve().parent.parent / "data"),
                    help="output dir for corpus.jsonl + corpus_stats.json")
    ap.add_argument("--review", action="store_true",
                    help="(re)build the operator review ledger of quarantined turns")
    args = ap.parse_args(argv)

    hermes_home = Path(args.hermes_home).expanduser()
    local_hermes = Path(args.local_hermes).expanduser()
    out_dir = Path(args.out_dir)
    ledger_path = out_dir / "harvest_review_ledger.json"

    rows, stats = harvest(hermes_home, local_hermes, args.review, ledger_path)
    corpus, stats_p = _write_outputs(rows, stats, out_dir)

    print(f"wrote {len(rows)} real turns to {corpus}")
    print(f"wrote stats to {stats_p}")
    print(json.dumps(stats, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())