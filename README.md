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

## License
Metadata from selfh.st (CC-BY-4.0 class). Recipes are original. MIT.