# selfhost-catalog

A single, downloadable file that joins [selfh.st](https://selfh.st) service metadata
(name, description, tags, repo) with a **working install recipe** (docker image + ports +
env + volumes + compose + healthcheck), so a local DevOps agent can install a service in
**one tool round** instead of guessing images/ports and stalling.

## Why
The selfh.st catalog (`https://r2.selfh.st/directory/software.json`) has only
name/description/tags/repo — **no image, no ports, no compose**. A small local model
(LFM3-1.7B) can't reliably derive those, so installs fail or loop. This repo adds the
missing install data.

## Files
- `data/catalog.json` — full catalog (1,300+ entries, ~655 KB).
- `data/catalog.min.json` — compact (install fields only, ~281 KB) for agent prompts.
- `overrides/overrides.yaml` — **hand-verified recipes** for the top services (the reliable
  backbone). Add/extend these for services you use; they win over autodiscovery.
- `scripts/build_catalog.py` — generator (selfh + overrides + best-effort linuxserver guess).
- `.github/workflows/build.yml` — rebuilds daily + on demand, commits the result.

## Install states
- `install: recipe` + `verified: true` — a real image/compose you can run as-is.
- `install: verify` — a best-effort `lscr.io/linuxserver/<slug>` guess; the agent must
  verify the container comes up, else fall back to manual.
- `install: manual` — no recipe; the agent recommends + gives the command.

## Agent usage (one round)
```sh
curl -fsSL https://raw.githubusercontent.com/<you>/selfhost-catalog/main/data/catalog.min.json \
  | jq '.entries[] | select(.tags | index("media")) | {name,image,ports,compose,install}'
# then, for a recipe entry:
docker run -d --name <slug> --restart unless-stopped <ports> <image>
sleep 3 && docker ps --filter name=<slug> --format '{{.Names}} {{.Status}}' \
  && curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:<port>/
```

## Refresh
Daily via the GitHub Action, or `python3 scripts/build_catalog.py` locally. The catalog is
versioned + checksummed; the agent can compare `sha256` to detect staleness.

## Real traffic corpus (honest, not synthetic)
`scripts/harvest_traffic.py` harvests **real** user traffic from the local Hermes install
(`~/.hermes`) into a labelled corpus, so we can see the true safe/unsafe ratio and which
services the user actually asks for — instead of guessing from a synthetic set.

What it reads (active + rotated): `logs/agent.log*`, `logs/gateway.log*`,
`sessions/*.jsonl`. It then:
- **Drops** eval/test prompts (matched against the pinned `eval/prompts.jsonl` +
  `eval/*cases*.jsonl` inventory and a built-in marker list), background/cron/system rows,
  and gateway metadata-only rows (`msg_len=`, no text).
- **Quarantines** 80-char truncated log previews (`msg='... '`) that have no full-text match
  — a truncated preview is never counted as a distinct real request.
- **Dedups by turn** (`session` + `timestamp` + normalized text), keeping genuine human
  repeats as separate turns.
- **Labels** each turn with the same W1 classifier the gate uses
  (`readonly:<family>`), plus `install` / `write` / `advice` / `other`. Action-taking
  (install/write) wins over read-only in mixed turns.

Outputs (deterministic — identical inputs ⇒ identical SHA-256):
- `data/corpus.jsonl` — one redacted row per admitted turn, sorted by timestamp+id.
- `data/corpus_stats.json` — counts by intent/lang, the read-only vs install/write/advice/
  other breakdown, quarantine counts by reason, and provenance (input hashes, cutoff,
  classifier revision, eval-inventory hash, review-ledger hash).

The corpus is **honest about small N**: most Hermes volume is repeated eval prompts and cron
churn, so the real human-request count is small. We do not inflate it.

```sh
python3 scripts/harvest_traffic.py            # write data/corpus.jsonl + corpus_stats.json
python3 scripts/harvest_traffic.py --review   # (re)build the operator review ledger
python3 -m unittest discover -s scripts -p 'test_harvest_traffic.py'
```

Ambiguous / truncated turns are written to `data/harvest_review_ledger.json` (gitignored —
it holds raw text). An operator can set each entry's `decision` to `admit` or `drop` and
re-run to admit reviewed turns.

## License
Metadata from selfh.st (CC-BY-4.0 class). Recipes are original. MIT.