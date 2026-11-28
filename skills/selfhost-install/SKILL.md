---
name: selfhost-install
description: Install a self-hosted service from the catalog in one command. Use ONLY when the user asks to install/deploy a self-hosted service (photos, media, files, dashboard, monitoring, etc.). For "which service should I use for X" or recommendation requests, use the service-advice skill instead.
---

# Self-hosted install (one command)

The `selfhost-install` CLI installs a service from the catalog (image + ports + compose +
healthcheck) in ONE tool round. Do NOT hand-roll `docker run` or guess images/ports.

## Find a service
```sh
selfhost-install --list --term <word>     # e.g. --term media, photos, files, monitoring
```
Pick a `slug` from the list (these have verified recipes). If nothing fits, the service may
only have an unverified guess or no recipe — say so.

## Install + verify (one call)
```sh
selfhost-install <slug>
```
Prints one line:
`OK: <name> | container: <status> | http: <code> | url: <url>`
Report that line to the user (in their language). Terse.

## If it doesn't print OK
- `MANUAL:` — no verified recipe; relay the repo URL and stop. Do not pretend success.
- `UNVERIFIED` — a best-effort image guess; it tried. Relay the real output.
- `ERROR` — show the real error + the exact command, then stop.

## Refresh the catalog
```sh
selfhost-install --update      # pull the latest catalog from GitHub (rebuilt daily)
```

## Notes
- Recipes live in `overrides/overrides.yaml` in the repo; add a verified entry there to make a
  service install deterministically. The catalog auto-rebuilds daily via a GitHub Action.
- Ports bind to 127.0.0.1 only (local DevOps, not exposed).
- First boot can take ~30s (DB init); a `http: 000` right after install usually means "still
  starting" — re-probe before declaring failure.
- Catalog: https://github.com/luandro/selfhost-catalog