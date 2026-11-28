#!/usr/bin/env python3
"""Generate catalog.json: selfh.st metadata JOINED with install recipes.

The agent downloads ONE file and gets everything it needs to install a service in a
single tool round: name, description, tags, repo, image, ports, env, volumes, compose,
healthcheck. This replaces the agent guessing images/ports (which made the 1.7B stall).

Sources:
  - selfh.st  : https://r2.selfh.st/directory/software.json  (name, description, tags, repo)
  - overrides : overrides/overrides.yaml  (hand-verified image/ports/compose — the backbone)
  - autodiscover (best-effort, optional): for services NOT in overrides, derive a
    linuxserver image guess `lscr.io/linuxserver/<slug>` and mark install:"verify"
    (the agent must verify the container comes up; if not, fall back to "manual").

Output:
  data/catalog.json        full (for humans / the agent with a big context)
  data/catalog.min.json    compact (name + install fields only) for the agent prompt

Deterministic + offline-friendly: if the selfh fetch fails, it reuses a cached copy.

Run: python3 scripts/build_catalog.py   (stdlib + PyYAML; no network required if cache exists)
"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SELFH_URL = "https://r2.selfh.st/directory/software.json"
CACHE = HERE / "data" / "selfh_cache.json"
OVERRIDES = HERE / "overrides" / "overrides.yaml"
OUT_FULL = HERE / "data" / "catalog.json"
OUT_MIN = HERE / "data" / "catalog.min.json"

# selfh tag-id -> human label (best-effort; tags are opaque ints in the source).
# A small map for the common ones; unknown tags are passed through as "tag-<id>".
TAG_LABELS = {
    34: "media", 26: "media", 54: "media", 55: "media",
    1: "files", 2: "files", 3: "backup",
    10: "dashboard", 11: "monitoring", 12: "analytics",
    20: "development", 21: "ci-cd", 22: "git",
    30: "automation", 31: "iot", 32: "smart-home",
    40: "security", 41: "passwords", 42: "dns",
}


def _fetch_selfh() -> list[dict]:
    try:
        req = urllib.request.Request(SELFH_URL, headers={"User-Agent": "selfhost-catalog/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(data))
        return data.get("entries", [])
    except Exception:
        if CACHE.exists():
            return json.loads(CACHE.read_text()).get("entries", [])
        raise


def _load_overrides() -> dict:
    try:
        import yaml
        return yaml.safe_load(OVERRIDES.read_text()) or {}
    except Exception:
        return {}


def _load_recommendations() -> dict:
    """Curated use-case -> ranked picks. Validated against verified recipes in build()."""
    p = HERE / "overrides" / "recommendations.yaml"
    try:
        import yaml
        return yaml.safe_load(p.read_text()) or {}
    except Exception:
        return {}


def _slug(name: str) -> str:
    s = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")
    while "--" in s:
        s = s.replace("--", "-")
    return s


def _guess_recipe(slug: str) -> dict:
    """Best-effort recipe for a service NOT in overrides: a linuxserver image guess.
    Marked install=verify so the agent checks the container actually comes up."""
    return {
        "image": f"lscr.io/linuxserver/{slug}:latest",
        "ports": None,  # unknown -> agent must pick a free port
        "install": "verify",
        "notes": "Receita derivada (não verificada). Verifique o container; se falhar, instale manualmente.",
    }


def build() -> dict:
    entries = _fetch_selfh()
    overrides = _load_overrides()
    catalog = []
    ov_keys = {_slug(k) for k in overrides}
    for e in entries:
        name = e.get("name", "")
        slug = _slug(name)
        tags = [TAG_LABELS.get(t, f"tag-{t}") for t in e.get("tags", [])]
        item = {
            "name": name,
            "slug": slug,
            "description": e.get("description", ""),
            "repository": e.get("repository", ""),
            "reference": e.get("reference", ""),
            "tags": tags,
        }
        ov = overrides.get(slug) or overrides.get(name)
        if ov:
            item.update({k: v for k, v in ov.items() if v is not None})
            item["install"] = "recipe" if (ov.get("image") or ov.get("compose")) else "manual"
            item["verified"] = True
        else:
            item.update(_guess_recipe(slug))
            item["verified"] = False
        catalog.append(item)
    # services in overrides but not in selfh still get published (curated extras)
    have = {i["slug"] for i in catalog}
    for k, ov in overrides.items():
        if _slug(k) not in have:
            item = {"name": k, "slug": _slug(k), "description": ov.get("notes", ""),
                    "repository": "", "reference": "", "tags": []}
            item.update({kk: vv for kk, vv in ov.items() if vv is not None})
            item["install"] = "recipe" if (ov.get("image") or ov.get("compose")) else "manual"
            item["verified"] = True
            catalog.append(item)
    # Curated recommendations: keep only picks that resolve to a VERIFIED recipe.
    verified_slugs = {i["slug"] for i in catalog if i.get("verified") and i.get("install") == "recipe"}
    recs_raw = _load_recommendations()
    recommendations = {}
    for use_case, picks in recs_raw.items():
        if not isinstance(picks, list):
            continue
        kept = [p for p in picks if isinstance(p, dict) and p.get("slug") in verified_slugs]
        if kept:
            recommendations[use_case] = kept
    return {"version": 1, "count": len(catalog), "entries": catalog,
            "recommendations": recommendations}


def _minify(full: dict) -> dict:
    keep = ("name", "slug", "description", "tags", "image", "ports", "env",
            "volumes", "compose", "health", "install", "verified")
    out = []
    for e in full["entries"]:
        out.append({k: e[k] for k in keep if k in e and e[k] not in (None, [], "")})
    mini = {"version": 1, "count": len(out), "entries": out}
    if full.get("recommendations"):
        mini["recommendations"] = full["recommendations"]
    return mini


def main() -> int:
    full = build()
    OUT_FULL.write_text(json.dumps(full, indent=2, ensure_ascii=False))
    mini = _minify(full)
    OUT_MIN.write_text(json.dumps(mini, ensure_ascii=False))
    # checksum for the agent to verify freshness
    h = hashlib.sha256(OUT_MIN.read_bytes()).hexdigest()[:16]
    print(f"wrote {OUT_FULL} ({full['count']} entries)")
    print(f"wrote {OUT_MIN} ({mini['count']} entries) sha256:{h}")
    verified = sum(1 for e in full["entries"] if e.get("verified"))
    recipe = sum(1 for e in full["entries"] if e.get("install") == "recipe")
    print(f"verified recipes={verified}  installable(recipe)={recipe}  "
          f"verify-guess={sum(1 for e in full['entries'] if e.get('install')=='verify')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())