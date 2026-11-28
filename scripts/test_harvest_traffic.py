#!/usr/bin/env python3
"""Unit tests for scripts/harvest_traffic.py.

Run: python3 -m unittest discover -s scripts -p 'test_harvest_traffic.py'

Hermetic: builds a fake Hermes home + a fake local-hermes (with a stub W1 plugin and a
pinned eval inventory) in a temp dir, so the tests never touch the real ~/.hermes.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harvest_traffic as ht  # noqa: E402


STUB_W1 = '''\
import re
def classify_intent(text):
    t = text.lower().strip()
    if "disk usage on /" in t or "espaço livre tem no disco" in t:
        return "disk"
    if "memória ram" in t:
        return "memory"
    return None
'''


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


class HarvestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="harvest-test-")
        self.root = Path(self.tmp.name)
        self.hermes = self.root / "hermes"
        self.local = self.root / "local-hermes"
        # stub W1 classifier
        _write(self.local / "plugins" / "storage-status" / "__init__.py", STUB_W1)
        # pinned eval inventory: mark "oi" and a read-only eval prompt as eval
        _write(self.local / "eval" / "prompts.jsonl",
               json.dumps({"id": "oi", "prompt": "oi"}) + "\n"
               + json.dumps({"id": "disk", "prompt": "What is the disk usage on /?"}) + "\n")
        _write(self.local / "eval" / "r15_cases.jsonl",
               json.dumps({"id": "x", "text": "Quanta memória RAM está livre?"}) + "\n")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, review: bool = False):
        out = self.root / "out"
        rows, stats = ht.harvest(self.hermes, self.local, review, out / "ledger.json")
        return rows, stats, out

    def _agent_line(self, ts: str, session: str, msg: str, platform: str = "cli") -> str:
        return (f"{ts} INFO [{session}] agent.turn_context: conversation turn: "
                f"session={session} model=x provider=custom platform={platform} "
                f"history=0 msg='{msg}'\n")

    # ------------------------------------------------------------------ tests
    def test_duplicate_log_copies_deduped(self) -> None:
        """Same turn appearing in agent.log and agent.log.1 is admitted once."""
        line = self._agent_line("2026-11-28 03:00:00,000", "sessA", "hello there")
        _write(self.hermes / "logs" / "agent.log", line)
        _write(self.hermes / "logs" / "agent.log.1", line)
        rows, stats, _ = self._run()
        self.assertEqual(len(rows), 1)
        self.assertEqual(stats["quarantined"].get("duplicate_turn", 0), 1)
        # the surviving copy is whichever rotated file was read first; just assert one source
        self.assertEqual(len(rows[0]["sources"]), 1)

    def test_genuine_repeats_kept_separate(self) -> None:
        """Same text at different session/timestamp stays as separate turns."""
        a = self._agent_line("2026-11-28 03:00:00,000", "sessA", "Quanta memória RAM está livre?")
        b = self._agent_line("2026-11-28 03:09:00,000", "sessB", "Quanta memória RAM está livre?")
        _write(self.hermes / "logs" / "agent.log", a + b)
        rows, stats, _ = self._run()
        # both are eval (in r15_cases inventory) -> excluded, but the point is dedup keeps
        # distinct turns apart; use a non-eval text to prove separation:
        a2 = self._agent_line("2026-11-28 03:00:00,000", "sessA", "please check the weather")
        b2 = self._agent_line("2026-11-28 03:09:00,000", "sessB", "please check the weather")
        _write(self.hermes / "logs" / "agent.log", a2 + b2)
        rows, stats, _ = self._run()
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]["turn_id"], rows[1]["turn_id"])

    def test_multiline_session_text_admitted(self) -> None:
        """A role=user row with multiline content becomes one turn (full text kept)."""
        sess = self.hermes / "sessions" / "20260101_000000_deadbeef.jsonl"
        rows = [
            {"role": "session_meta", "platform": "telegram", "timestamp": "2026-01-01T00:00:00"},
            {"role": "user", "timestamp": "2026-01-01T00:00:01",
             "content": "line one\nline two\nline three"},
        ]
        _write(sess, "\n".join(json.dumps(r) for r in rows) + "\n")
        out_rows, _, _ = self._run()
        self.assertEqual(len(out_rows), 1)
        self.assertIn("line one", out_rows[0]["text"])
        self.assertIn("line three", out_rows[0]["text"])

    def test_preview_only_row_quarantined(self) -> None:
        """An 80+ char truncated preview with no full-text match is quarantined."""
        long = "Please do something complicated with the server that is long " + "x" * 60 + "..."
        self.assertGreaterEqual(len(long), 80)
        _write(self.hermes / "logs" / "agent.log",
               self._agent_line("2026-11-28 03:00:00,000", "sessA", long))
        rows, stats, _ = self._run()
        self.assertEqual(len(rows), 0)
        self.assertEqual(stats["quarantined"].get("truncated_preview_unmatched"), 1)

    def test_gateway_metadata_only_rows(self) -> None:
        """gateway msg_len= rows (no text) are counted, never admitted."""
        line = ("2026-11-28 03:00:00,000 INFO gateway.run: inbound message: "
                "platform=local user=h:abc chat=h:def msg_len=42 reply_to_id=None\n")
        _write(self.hermes / "logs" / "gateway.log", line)
        rows, stats, _ = self._run()
        self.assertEqual(len(rows), 0)
        self.assertEqual(stats["quarantined"].get("gateway_metadata_only"), 1)

    def test_human_looking_telegram_selftest_excluded(self) -> None:
        """A real-looking Telegram turn whose text is an eval prompt ('oi') is excluded."""
        # 'oi' is in the pinned eval inventory -> must be excluded as eval, not admitted.
        _write(self.hermes / "logs" / "agent.log",
               self._agent_line("2026-11-28 06:53:00,000", "sessT", "oi", platform="telegram"))
        rows, stats, _ = self._run()
        self.assertEqual(len(rows), 0)
        self.assertGreaterEqual(stats["quarantined"].get("eval_or_test", 0), 1)

    def test_install_beats_readonly_and_advice(self) -> None:
        """Intent precedence: install > write > advice > other; W1 read-only first."""
        self.assertEqual(ht._classify("Instala um servidor de mídia", None), "install")
        self.assertEqual(ht._classify("Limpe as imagens antigas", None), "write")
        self.assertEqual(ht._classify("Qual servidor você recomenda?", None), "advice")
        self.assertEqual(ht._classify("What is the disk usage on /?", None), "other")

    def test_determinism_identical_inputs(self) -> None:
        """Two runs on identical inputs => identical corpus.jsonl + stats bytes."""
        line = self._agent_line("2026-11-28 03:00:00,000", "sessA", "hello world")
        _write(self.hermes / "logs" / "agent.log", line)
        rows1, stats1, out1 = self._run()
        ht._write_outputs(rows1, stats1, out1)
        rows2, stats2, out2 = self._run()
        ht._write_outputs(rows2, stats2, out2)
        self.assertEqual((out1 / "corpus.jsonl").read_bytes(),
                         (out2 / "corpus.jsonl").read_bytes())
        self.assertEqual((out1 / "corpus_stats.json").read_bytes(),
                         (out2 / "corpus_stats.json").read_bytes())


if __name__ == "__main__":
    unittest.main()