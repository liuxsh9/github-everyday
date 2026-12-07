#!/usr/bin/env python3
"""
GitHub Everyday - Zero-server static morning portal generator.
Fetches public RSS/Atom feeds + GitHub public API (via built-in GITHUB_TOKEN),
writes a 14-day JSON archive and a self-contained static index.html.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import email.utils
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

USER_AGENT = "github-everyday-portal/1.0 (+https://github.com)"
GITHUB_REPO_RE = re.compile(
    r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:/|$|\?|#)"
)
IGNORED_GH_OWNERS = {
    "topics",
    "trending",
    "explore",
    "search",
    "features",
    "pricing",
    "orgs",
    "settings",
    "notifications",
    "marketplace",
    "sponsors",
    "about",
    "login",
    "signup",
    "collections",
}
HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")


def http_get(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = 12,
) -> bytes:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def strip_html(raw: str, max_len: int = 240) -> str:
    if not raw:
        return ""
    text = HTML_TAG_RE.sub(" ", raw)
    text = html.unescape(text)
    text = WHITESPACE_RE.sub(" ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def extract_github_repo(text: str) -> str | None:
    if not text:
        return None
    for match in GITHUB_REPO_RE.finditer(text):
        owner, repo = match.group(1), match.group(2)
        if owner.lower() in IGNORED_GH_OWNERS:
            continue
        repo = repo.removesuffix(".git")
        if repo:
            return f"{owner}/{repo}"
    return None


def deepwiki_url(repo: str | None) -> str:
    if not repo:
        return ""
    return f"https://deepwiki.com/{repo}"


def parse_date_str(raw: str) -> str:
    if not raw:
        return ""
    raw = raw.strip()
    # Try ISO 8601 first
    try:
        iso = raw.replace("Z", "+00:00")
        parsed = dt.datetime.fromisoformat(iso)
        return parsed.strftime("%Y-%m-%d")
    except ValueError:
        pass
    # Try RFC 2822 (RSS pubDate)
    try:
        parsed = email.utils.parsedate_to_datetime(raw)
        return parsed.strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return raw[:10]


def local_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def child_text(elem: ET.Element, *names: str) -> str:
    wanted = set(names)
    for child in elem:
        if local_name(child.tag) in wanted and child.text:
            return child.text.strip()
    return ""


def parse_feed_xml(data: bytes, limit: int = 15) -> list[dict[str, Any]]:
    root = ET.fromstring(data)
    root_name = local_name(root.tag)
    items: list[dict[str, Any]] = []

    if root_name == "rss" or root_name == "RDF":
        channel = None
        for child in root:
            if local_name(child.tag) == "channel":
                channel = child
                break
        container = channel if channel is not None else root
        for node in container:
            if local_name(node.tag) != "item":
                continue
            title = strip_html(child_text(node, "title"), max_len=160)
            link = child_text(node, "link")
            desc_raw = child_text(node, "description", "encoded")
            summary = strip_html(desc_raw, max_len=240)
            comments = child_text(node, "comments")
            pub = parse_date_str(child_text(node, "pubDate", "date"))
            repo = extract_github_repo(link) or extract_github_repo(desc_raw)
            # For GitHubTrendingRSS, title often starts with "owner/repo"
            if not repo and "/" in title and " " not in title.split("(")[0].strip():
                candidate = title.split("(")[0].strip()
                if candidate.count("/") == 1:
                    repo = candidate
            items.append(
                {
                    "title": title or (repo or link),
                    "url": link,
                    "summary": summary,
                    "published": pub,
                    "comments_url": comments if comments and comments != link else "",
                    "repo": repo or "",
                    "deepwiki": deepwiki_url(repo),
                }
            )
            if len(items) >= limit:
                break
    elif root_name == "feed":
        for node in root:
            if local_name(node.tag) != "entry":
                continue
            title = strip_html(child_text(node, "title"), max_len=160)
            link = ""
            for child in node:
                if local_name(child.tag) == "link":
                    href = child.attrib.get("href", "")
                    rel = child.attrib.get("rel", "alternate")
                    if rel == "alternate" and href:
                        link = href
                        break
                    if not link and href:
                        link = href
            desc_raw = child_text(node, "summary", "content")
            summary = strip_html(desc_raw, max_len=240)
            pub = parse_date_str(child_text(node, "published", "updated"))
            repo = extract_github_repo(link) or extract_github_repo(desc_raw)
            items.append(
                {
                    "title": title or (repo or link),
                    "url": link,
                    "summary": summary,
                    "published": pub,
                    "comments_url": "",
                    "repo": repo or "",
                    "deepwiki": deepwiki_url(repo),
                }
            )
            if len(items) >= limit:
                break

    return items


def parse_hn_algolia(data: bytes, limit: int = 15) -> list[dict[str, Any]]:
    payload = json.loads(data.decode("utf-8"))
    items: list[dict[str, Any]] = []
    for hit in payload.get("hits", []):
        obj_id = hit.get("objectID", "")
        comments_url = f"https://news.ycombinator.com/item?id={obj_id}" if obj_id else ""
        url = hit.get("url") or comments_url
        title = (hit.get("title") or "").strip()
        points = hit.get("points") or 0
        num_comments = hit.get("num_comments") or 0
        pub = parse_date_str(hit.get("created_at") or "")
        repo = extract_github_repo(url)
        items.append(
            {
                "title": title or url,
                "url": url,
                "summary": f"HN {points} 赞 · {num_comments} 条评论",
                "published": pub,
                "comments_url": comments_url if comments_url != url else "",
                "repo": repo or "",
                "deepwiki": deepwiki_url(repo),
            }
        )
        if len(items) >= limit:
            break
    return items


def fetch_feed_group(feed_cfg: dict[str, Any]) -> dict[str, Any]:
    result = {
        "id": feed_cfg["id"],
        "label": feed_cfg["label"],
        "badge": feed_cfg.get("badge", ""),
        "description": feed_cfg.get("description", ""),
        "source_url": feed_cfg["url"],
        "items": [],
        "error": "",
    }
    try:
        raw = http_get(feed_cfg["url"])
        limit = int(feed_cfg.get("limit", 15))
        if feed_cfg.get("type") == "hn_algolia":
            result["items"] = parse_hn_algolia(raw, limit=limit)
        else:
            result["items"] = parse_feed_xml(raw, limit=limit)
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def expand_query_templates(query: str, today: dt.date) -> str:
    def _replace(match: re.Match[str]) -> str:
        days = int(match.group(1))
        return (today - dt.timedelta(days=days)).isoformat()

    return re.sub(r"\{days_ago:(\d+)\}", _replace, query)


def fetch_radar_query(q_cfg: dict[str, Any], today: dt.date) -> dict[str, Any]:
    expanded = expand_query_templates(q_cfg["query"], today)
    params = urllib.parse.urlencode(
        {
            "q": expanded,
            "sort": q_cfg.get("sort", "stars"),
            "order": "desc",
            "per_page": int(q_cfg.get("limit", 12)),
        }
    )
    url = f"https://api.github.com/search/repositories?{params}"
    result = {
        "id": q_cfg["id"],
        "label": q_cfg["label"],
        "description": q_cfg.get("description", ""),
        "query": expanded,
        "items": [],
        "error": "",
    }
    try:
        data = json.loads(http_get(url, headers=github_headers()).decode("utf-8"))
        for r in data.get("items", []):
            full_name = r.get("full_name", "")
            result["items"].append(
                {
                    "repo": full_name,
                    "url": r.get("html_url", f"https://github.com/{full_name}"),
                    "deepwiki": deepwiki_url(full_name),
                    "description": (r.get("description") or "").strip(),
                    "stars": r.get("stargazers_count", 0),
                    "language": r.get("language") or "",
                    "topics": (r.get("topics") or [])[:5],
                    "created_at": (r.get("created_at") or "")[:10],
                    "pushed_at": (r.get("pushed_at") or "")[:10],
                }
            )
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def fetch_repo_release(watch_cfg: dict[str, Any]) -> dict[str, Any]:
    repo = watch_cfg["repo"]
    category = watch_cfg.get("category", "其他")
    entry = {
        "repo": repo,
        "category": category,
        "url": f"https://github.com/{repo}",
        "deepwiki": deepwiki_url(repo),
        "stars": None,
        "language": "",
        "description": "",
        "tag": "",
        "release_name": "",
        "release_url": f"https://github.com/{repo}/releases",
        "published": "",
        "notes": "",
        "error": "",
    }
    headers = github_headers()
    has_token = "Authorization" in headers

    def _fallback_atom() -> bool:
        try:
            atom = http_get(f"https://github.com/{repo}/releases.atom")
            parsed = parse_feed_xml(atom, limit=1)
            if parsed:
                entry["tag"] = parsed[0]["title"]
                entry["release_name"] = parsed[0]["title"]
                entry["release_url"] = parsed[0]["url"]
                entry["published"] = parsed[0]["published"]
                entry["notes"] = parsed[0]["summary"]
                entry["error"] = ""
                return True
        except Exception:
            pass
        return False

    # When running locally without GITHUB_TOKEN, use free non-rate-limited Atom feeds
    # so local runs don't burn anonymous API quota (60 req/hr).
    if not has_token:
        if not _fallback_atom():
            entry["error"] = "no release feed"
        return entry

    try:
        repo_meta = json.loads(
            http_get(f"https://api.github.com/repos/{repo}", headers=headers).decode(
                "utf-8"
            )
        )
        entry["stars"] = repo_meta.get("stargazers_count")
        entry["language"] = repo_meta.get("language") or ""
        entry["description"] = (repo_meta.get("description") or "").strip()
    except Exception as exc:
        entry["error"] = f"meta: {exc}"

    try:
        rel = json.loads(
            http_get(
                f"https://api.github.com/repos/{repo}/releases/latest", headers=headers
            ).decode("utf-8")
        )
        entry["tag"] = rel.get("tag_name") or ""
        entry["release_name"] = (rel.get("name") or entry["tag"]).strip()
        entry["release_url"] = rel.get("html_url") or entry["release_url"]
        entry["published"] = (rel.get("published_at") or "")[:10]
        body = rel.get("body") or ""
        clean_body = re.sub(r"[#*`>\[\]]+", " ", body)
        entry["notes"] = strip_html(clean_body, max_len=220)
    except Exception as exc:
        if not _fallback_atom():
            entry["error"] = f"release: {exc}"

    return entry


def fetch_classic_stars(
    classic_groups: list[dict[str, Any]],
    existing_stars: dict[str, tuple[int | None, str]],
    fetch_live: bool,
) -> list[dict[str, Any]]:
    """Attach star counts & DeepWiki links to classic_map entries."""
    headers = github_headers()
    has_token = "Authorization" in headers

    # Only call repo metadata API for classics not already cached from watch_releases
    repos_to_fetch: list[str] = []
    if fetch_live and has_token:
        for grp in classic_groups:
            for item in grp.get("items", []):
                if item["repo"] not in existing_stars:
                    repos_to_fetch.append(item["repo"])

    fetched: dict[str, tuple[int | None, str]] = dict(existing_stars)

    def _get_one(repo_name: str) -> tuple[str, int | None, str]:
        try:
            meta = json.loads(
                http_get(
                    f"https://api.github.com/repos/{repo_name}", headers=headers
                ).decode("utf-8")
            )
            return (
                repo_name,
                meta.get("stargazers_count"),
                meta.get("language") or "",
            )
        except Exception:
            return (repo_name, None, "")

    if repos_to_fetch:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for rname, stars, lang in pool.map(_get_one, repos_to_fetch):
                fetched[rname] = (stars, lang)

    enriched: list[dict[str, Any]] = []
    for grp in classic_groups:
        items_out = []
        for item in grp.get("items", []):
            repo = item["repo"]
            stars, lang = fetched.get(repo, (None, ""))
            items_out.append(
                {
                    "repo": repo,
                    "url": f"https://github.com/{repo}",
                    "deepwiki": deepwiki_url(repo),
                    "why": item.get("why", ""),
                    "focus": item.get("focus", ""),
                    "stars": stars,
                    "language": lang,
                }
            )
        enriched.append({"group": grp["group"], "items": items_out})
    return enriched


def build_snapshot(cfg: dict[str, Any], offline: bool = False) -> dict[str, Any]:
    site_cfg = cfg.get("site", {})
    tz_name = site_cfg.get("timezone", "Asia/Shanghai")
    tz = ZoneInfo(tz_name)
    now = dt.datetime.now(tz)
    today = now.date()

    trending_cfgs = cfg.get("trending_feeds", [])
    community_cfgs = cfg.get("community_feeds", [])
    digest_cfgs = cfg.get("weekly_digests", [])
    radar_cfgs = cfg.get("radar_queries", [])
    watch_cfgs = cfg.get("watch_releases", [])
    classic_cfgs = cfg.get("classic_map", [])

    trending_out: list[dict[str, Any]] = []
    community_out: list[dict[str, Any]] = []
    digests_out: list[dict[str, Any]] = []
    radar_out: list[dict[str, Any]] = []
    releases_out: list[dict[str, Any]] = []

    if offline:
        for f in trending_cfgs:
            trending_out.append(
                {**f, "source_url": f["url"], "items": [], "error": "offline mode"}
            )
        for f in community_cfgs:
            community_out.append(
                {**f, "source_url": f["url"], "items": [], "error": "offline mode"}
            )
        for f in digest_cfgs:
            digests_out.append(
                {**f, "source_url": f["url"], "items": [], "error": "offline mode"}
            )
        for q in radar_cfgs:
            radar_out.append(
                {
                    "id": q["id"],
                    "label": q["label"],
                    "description": q.get("description", ""),
                    "query": expand_query_templates(q["query"], today),
                    "items": [],
                    "error": "offline mode",
                }
            )
        for w in watch_cfgs:
            releases_out.append(
                {
                    "repo": w["repo"],
                    "category": w.get("category", "其他"),
                    "url": f"https://github.com/{w['repo']}",
                    "deepwiki": deepwiki_url(w["repo"]),
                    "stars": None,
                    "language": "",
                    "description": "",
                    "tag": "",
                    "release_name": "",
                    "release_url": f"https://github.com/{w['repo']}/releases",
                    "published": "",
                    "notes": "",
                    "error": "offline mode",
                }
            )
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            f_trend = [pool.submit(fetch_feed_group, c) for c in trending_cfgs]
            f_comm = [pool.submit(fetch_feed_group, c) for c in community_cfgs]
            f_dig = [pool.submit(fetch_feed_group, c) for c in digest_cfgs]
            f_rad = [pool.submit(fetch_radar_query, c, today) for c in radar_cfgs]
            f_rel = [pool.submit(fetch_repo_release, c) for c in watch_cfgs]

            trending_out = [f.result() for f in f_trend]
            community_out = [f.result() for f in f_comm]
            digests_out = [f.result() for f in f_dig]
            radar_out = [f.result() for f in f_rad]
            releases_out = [f.result() for f in f_rel]

    # Sort releases by most recently published first
    releases_out.sort(key=lambda x: x.get("published") or "0000-00-00", reverse=True)

    known_stars: dict[str, tuple[int | None, str]] = {}
    for rel in releases_out:
        if rel.get("stars") is not None:
            known_stars[rel["repo"]] = (rel["stars"], rel.get("language", ""))

    classics_out = fetch_classic_stars(
        classic_cfgs, existing_stars=known_stars, fetch_live=not offline
    )

    # Pick today's deterministic spotlight classic repo
    flat_classics = [
        {**item, "group": grp["group"]}
        for grp in classics_out
        for item in grp["items"]
    ]
    spotlight = None
    if flat_classics:
        idx = today.toordinal() % len(flat_classics)
        spotlight = {
            **flat_classics[idx],
            "index": idx + 1,
            "total": len(flat_classics),
            "prompts": cfg.get("study_prompts", []),
        }

    warnings: list[str] = []
    for bucket_name, bucket in [
        ("Trending", trending_out),
        ("Community", community_out),
        ("Digests", digests_out),
        ("Radar", radar_out),
    ]:
        for entry in bucket:
            if entry.get("error"):
                warnings.append(f"{bucket_name}/{entry['label']}: {entry['error']}")

    return {
        "meta": {
            "date": today.isoformat(),
            "generated_at": now.strftime("%Y-%m-%d %H:%M %Z"),
            "title": site_cfg.get("title", "GitHub Everyday"),
            "subtitle": site_cfg.get("subtitle", ""),
            "warnings": warnings,
        },
        "spotlight": spotlight,
        "trending": trending_out,
        "community": community_out,
        "radar": radar_out,
        "releases": releases_out,
        "digests": digests_out,
        "classics": classics_out,
    }


def write_site(
    snapshot: dict[str, Any],
    template_path: Path,
    out_dir: Path,
    archive_days: int = 14,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir = out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    today_str = snapshot["meta"]["date"]
    snapshot_file = data_dir / f"{today_str}.json"
    snapshot_file.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Collect existing YYYY-MM-DD.json archive files and prune old ones
    date_files = sorted(
        (
            p
            for p in data_dir.glob("*.json")
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", p.name)
        ),
        key=lambda p: p.name,
        reverse=True,
    )
    kept_dates: list[str] = []
    for idx, path in enumerate(date_files):
        if idx < archive_days:
            kept_dates.append(path.stem)
        else:
            path.unlink(missing_ok=True)

    manifest = {"latest": today_str, "dates": kept_dates}
    (data_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    template = template_path.read_text(encoding="utf-8")
    # Safely embed JSON into <script> tags
    safe_snapshot = json.dumps(snapshot, ensure_ascii=False).replace("</", "<\\/")
    safe_manifest = json.dumps(manifest, ensure_ascii=False).replace("</", "<\\/")

    rendered = (
        template.replace("__PAGE_TITLE__", html.escape(snapshot["meta"]["title"]))
        .replace("__INITIAL_DATA__", safe_snapshot)
        .replace("__ARCHIVE_MANIFEST__", safe_manifest)
    )
    (out_dir / "index.html").write_text(rendered, encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build GitHub Everyday static portal")
    parser.add_argument("--config", default="config.yml", help="Path to config.yml")
    parser.add_argument("--template", default="template.html", help="Path to HTML template")
    parser.add_argument("--out", default="dist", help="Output directory")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Build without making network requests (for layout preview/testing)",
    )
    args = parser.parse_args()

    cfg_path = Path(args.config)
    tpl_path = Path(args.template)
    out_dir = Path(args.out)

    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    snapshot = build_snapshot(cfg, offline=args.offline)
    archive_days = int(cfg.get("site", {}).get("archive_days", 14))
    write_site(snapshot, tpl_path, out_dir, archive_days=archive_days)

    meta = snapshot["meta"]
    print(f"[github-everyday] Built {out_dir / 'index.html'} for {meta['date']} ({meta['generated_at']})")
    if meta["warnings"]:
        print(f"[github-everyday] {len(meta['warnings'])} feed warning(s):")
        for w in meta["warnings"]:
            print(f"  - {w}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
