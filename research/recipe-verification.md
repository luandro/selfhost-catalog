# Recipe verification — files / dashboards / monitoring batch

Date: 2026-11-28. Host Docker 29.10.1. Each candidate was `docker run` on its assigned
loopback port (18101–18110) with an `ovtest-` container name, health-probed with
`curl --noproxy '*' --max-time 5 -fsS`, then removed. Images pinned to a real version tag
(not `:latest`) where a stable tag exists; every pinned tag was confirmed to exist via
`docker manifest inspect` before admission.

Installer constraint that drove DROP decisions: `scripts/selfhost-install` builds
`docker run` with only `-p`, `-e`, `-v`, image — **no command/args and no seed files**.
Any candidate that needs a command argument or a pre-seeded config to serve content cannot
be expressed and was dropped.

## Summary

| slug | image (pinned) | port | probe | decision |
|---|---|---|---|---|
| dufs | sigoden/dufs:v0.47.0 | 18101→5000 | 200 `/` | **KEEP** |
| copyparty | copyparty/ac:latest | 18102→3923 | 500 `/` | **DROP** |
| sftpgo | drakkan/sftpgo:v2.7.6 | 18103→8080 | 302→200 `/web/admin/setup` | **KEEP** |
| syncthing | syncthing/syncthing:2.1.7 | 18104→8384 | 200 `/rest/noauth/health` (`{"status":"OK"}`) | **KEEP** |
| homepage | ghcr.io/gethomepage/homepage:v2.8.0 | 18105→3000 | 200 `/` | **KEEP** |
| heimdall | lscr.io/linuxserver/heimdall:2.8.4 | 18106→80 | 200 `/` | **KEEP** |
| dashy | lissy93/dashy:4.10.3 | 18107→8080 | 200 `/` (from empty volume) | **KEEP** |
| netdata | netdata/netdata:v2.13.0 | 18108→19999 | 200 `/api/v1/info` | **KEEP** |
| blackbox-exporter | quay.io/prometheus/blackbox-exporter:v0.29.1 | 18109→9115 | 200 `/metrics` (baked config) | **KEEP** |
| pushgateway | prom/pushgateway:v1.11.5 | 18110→9091 | 200 `/-/ready` | **KEEP** |

Result: **9 KEEP, 1 DROP.**

## Per-candidate detail

### dufs — KEEP
- Image: `sigoden/dufs:v0.47.0` (digest of `:latest` at test time sha256:e5152c04…; version `dufs 0.47.0`).
- Run: `-p 127.0.0.1:18101:5000 -e DUFS_SERVE_PATH=/data -v dufs-data:/data`.
- Probe: `GET /` → 200. Verified it actually serves `/data`: wrote a marker into `/data`
  inside the container and `GET /marker.txt` returned the marker (200). `DUFS_SERVE_PATH`
  env is honored (WorkingDir is `/`, so the env is what points it at `/data`).
- Action tested: container up, health 200, correct docroot served. Read-only by default
  (PUT returns 403) — acceptable for a share.

### copyparty — DROP
- Image: `copyparty/ac:latest` (sha256:75c58da2…; copyparty v1.20.28).
- Run: `-p 127.0.0.1:18102:3923 -v copyparty-data:/w`.
- Probe: `GET /` → 500. Logs show a Docker **failsafe**: read access is disabled because no
  config file was provided. To enable sharing it requires either a config file or the
  argument `-v .::rw` (or `-v /w:/w:rw`). The installer cannot pass that arg or seed a
  config, so the share would be inaccessible. **DROP** (needs unsupported args/config).

### sftpgo — KEEP
- Image: `drakkan/sftpgo:v2.7.6` (SFTPGo 2.7.6; :latest digest sha256:1edd28d8…).
- Run: `-p 127.0.0.1:18103:8080 -v sftpgo-config:/var/lib/sftpgo -v sftpgo-data:/srv/sftpgo`.
- Probe: `GET /` → 302 → `/web/admin/setup` → 200. The installer's urllib probe follows the
  redirect and records 200. Web admin reachable; setup wizard completes in-browser (no seed
  file needed to boot). SFTP host keys auto-generated on first boot.

### syncthing — KEEP
- Image: `syncthing/syncthing:2.1.7` (syncthing v2.1.7; :latest digest sha256:2b71da7c…).
- Run: `-p 127.0.0.1:18104:8384 -v syncthing-data:/var/syncthing`.
- Probe: `GET /rest/noauth/health` → 200 `{"status":"OK"}`.

### homepage — KEEP
- Image: `ghcr.io/gethomepage/homepage:v2.8.0` (version 2.8.0; :latest digest sha256:019d8f06…).
- Run: `-p 127.0.0.1:18105:3000 -e HOMEPAGE_ALLOWED_HOSTS=127.0.0.1:18105 -v homepage-config:/app/config`.
- Probe: `GET /` → 200. Container reported `healthy`; seeds `settings.yaml`/`kubernetes.yaml`
  into the config volume on first boot (no pre-seed needed).
- Note: `HOMEPAGE_ALLOWED_HOSTS` must match the published host:port (127.0.0.1:18105) or
  homepage rejects the Host header.

### heimdall — KEEP
- Image: `lscr.io/linuxserver/heimdall:2.8.4` (current release 2.8.4; :latest digest sha256:6a1fcd0a…).
- Run: `-p 127.0.0.1:18106:80 -e PUID=1000 -e PGID=1000 -e TZ=Etc/UTC -v heimdall-config:/config`.
- Probe: `GET /` → 200.

### dashy — KEEP
- Image: `lissy93/dashy:4.10.3` (Dashy V-4.10.3; :latest digest sha256:84f10e0d…).
- Run: `-p 127.0.0.1:18107:8080 -v dashy-data:/app/user-data`.
- Probe: `GET /` → 200, container `healthy`, **boots from an empty volume** (confirmed).

### netdata — KEEP
- Image: `netdata/netdata:v2.13.0` (netdata v2.13.0; `:stable` digest sha256:2da51002…).
- Run: `-p 127.0.0.1:18108:19999 -v netdata-config:/etc/netdata -v netdata-lib:/var/lib/netdata -v netdata-cache:/var/cache/netdata`.
- Probe: `GET /api/v1/info` → 200.

### blackbox-exporter — KEEP
- Image: `quay.io/prometheus/blackbox-exporter:v0.29.1` (version 0.29.1; :latest digest sha256:ea1c7aa3…).
- Run: `-p 127.0.0.1:18109:9115` (no args — uses the image's baked
  `--config.file=/etc/blackbox_exporter/config.yml`).
- Probe: `GET /metrics` → 200. Baked default config works, so no external config/args needed.

### pushgateway — KEEP
- Image: `prom/pushgateway:v1.11.5` (version 1.11.5; :latest digest sha256:7332ee96…).
- Run: `-p 127.0.0.1:18110:9091`.
- Probe: `GET /-/ready` → 200.

## End-to-end installer smoke tests
- `selfhost-install dufs` → `OK: Dufs | container: dufs Up 8 seconds | http: 200 | url: http://127.0.0.1:18101/` (exit 0).
- `selfhost-install syncthing` → `OK: Syncthing | container: syncthing Up 8 seconds | http: 200 | url: http://127.0.0.1:18104/rest/noauth/health` (exit 0); body `{"status":"OK"}`.

## Cleanup
All `ovtest-*` containers removed; installer smoke containers (`dufs`, `syncthing`) removed;
all scratch test volumes created during verification deleted. No `ovtest-` containers remain.