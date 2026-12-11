#!/usr/bin/env python3
"""
Weekly Top 10 mirror for surfing-tv.com

Reads the public YouTube RSS feed for Surfing TV and writes a Hugo page for
each Top 10 that is not already in content/clips. No API key or OAuth token.

    python3 scripts/sync_top10_rss.py

Feed: https://www.youtube.com/feeds/videos.xml?channel_id=UCqDiN-l8JOa6xZA0NCTjffw
"""

import html
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

CHANNEL_ID = "UCqDiN-l8JOa6xZA0NCTjffw"
FEED_URL = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"
CONTENT_DIR = Path(__file__).parent.parent / "content" / "clips"
SITE_ORIGIN = "https://surfing-tv.com"

ATOM = "http://www.w3.org/2005/Atom"
YT = "http://www.youtube.com/xml/schemas/2015"
MEDIA = "http://search.yahoo.com/mrss/"

# Same title rule as scripts/sync_youtube.py classify_video().
TOP10_TITLE = re.compile(r"top\s*10", re.IGNORECASE)

BOILERPLATE = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"^Wilbur\s*(Kookmeyer)?\s*[Mm]erch[:\!]?\s*$",
        r"^https?://\S+$",
        r"^And support the channel by subscribing!?\s*$",
        r"^SUBSCRIBE\s+FOR\s+VIDEOS.*$",
        r"^Thank you for supporting (Surf Clips|Surfing) TV.*$",
        r"^Love the ocean\?.*surfrider\.org.*$",
        r"^Music:\s*.*$",
        r"^#\w+",
        r"^Subscribe.*$",
        r"^Follow Surfing TV.*$",
        r"^Support the channel by subscribing.*$",
        r"^Chapters\s*$",
        r"^Footage credits:\s*$",
        r"^\d+:\d\d\s+",
    )
]


def fetch_feed(url=FEED_URL):
    req = urllib.request.Request(url)
    req.add_header("User-Agent", "Mozilla/5.0 (compatible; SurfingTV/1.0)")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def slugify(text):
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-+", "-", text)
    return text[:80].strip("-")


def escape_yaml(text):
    return text.replace("\\", "\\\\").replace('"', '\\"')


def public_text(text):
    """Site copy uses surfing-tv.com and plain hyphens."""
    text = re.sub(r"\s*[\u2014\u2013]\s*", " - ", text)
    text = re.sub(
        r"https?://(?:www\.)?surfclips\.tv",
        SITE_ORIGIN,
        text,
        flags=re.IGNORECASE,
    )
    return text


def rebrand_display_title(title):
    return public_text(title).replace("Surf Clips TV", "Surfing TV")


def existing_video_ids():
    ids = set()
    if not CONTENT_DIR.exists():
        return ids
    for path in CONTENT_DIR.glob("*.md"):
        match = re.search(r'^video_id:\s*"?([^"\s]+)"?', path.read_text(), re.MULTILINE)
        if match:
            ids.add(match.group(1))
    return ids


def child_text(parent, tag, namespace=ATOM):
    if parent is None:
        return ""
    node = parent.find(f"{{{namespace}}}{tag}")
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def entry_views(entry):
    stats = entry.find(
        f"{{{MEDIA}}}group/{{{MEDIA}}}community/{{{MEDIA}}}statistics"
    )
    if stats is None:
        return 0
    try:
        return int(stats.get("views") or 0)
    except ValueError:
        return 0


def hashtags(description):
    """Hashtags from the description. Skip chapter markers like #1."""
    tags = []
    seen = set()
    for match in re.finditer(r"#([A-Za-z][\w]*)", description):
        tag = match.group(1).replace("_", " ")
        key = tag.lower()
        if key in seen or len(tag) >= 50:
            continue
        seen.add(key)
        tags.append(tag)
        if len(tags) >= 10:
            break
    return tags


def summary_paragraph(description):
    """First useful paragraph. Weekly Top 10 descriptions lead with the lineup."""
    paragraphs = re.split(r"\n\s*\n", description.strip())
    for paragraph in paragraphs:
        lines = []
        for line in paragraph.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if any(pattern.match(stripped) for pattern in BOILERPLATE):
                continue
            lines.append(stripped)
        text = public_text(" ".join(lines)).strip()
        if text:
            return text
    return ""


def meta_description(title, summary):
    text = re.sub(r"\s+", " ", summary).strip()
    if not text:
        text = f"Watch {title} on Surfing TV."
    if len(text) > 155:
        text = text[:152].rsplit(" ", 1)[0] + "..."
    return text


def parse_top10s(xml_bytes):
    root = ET.fromstring(xml_bytes)
    videos = []
    for entry in root.findall(f"{{{ATOM}}}entry"):
        title = child_text(entry, "title")
        if not TOP10_TITLE.search(title):
            continue
        video_id = child_text(entry, "videoId", YT)
        published = child_text(entry, "published")
        if not video_id or not published:
            continue
        group = entry.find(f"{{{MEDIA}}}group")
        description = child_text(group, "description", MEDIA)
        videos.append(
            {
                "id": video_id,
                "title": html.unescape(title),
                "published": published,
                "description": html.unescape(description),
                "views": entry_views(entry),
            }
        )
    return videos


def page_path(video):
    published = video["published"].replace("Z", "+00:00")
    pub_date = datetime.fromisoformat(published)
    date_str = pub_date.strftime("%Y-%m-%d")
    # Feed times are UTC. Format that clock time with a Z suffix for Hugo.
    iso = pub_date.strftime("%Y-%m-%dT%H:%M:%SZ")
    slug = slugify(video["title"])
    return CONTENT_DIR / f"{date_str}-{slug}.md", iso


def render_page(video):
    shown = rebrand_display_title(video["title"])
    summary = summary_paragraph(video["description"])
    description = meta_description(shown, summary)
    tags = hashtags(video["description"])
    path, iso = page_path(video)
    video_id = video["id"]
    thumb = f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg"
    body = f"\n{summary}\n" if summary else ""
    content = f"""---
title: "{escape_yaml(shown)}"
date: {iso}
draft: false
description: "{escape_yaml(description)}"
video_id: "{video_id}"
thumbnail: "{thumb}"
tags: {json.dumps(tags)}
type: "clips"
clip_type: "top10"
duration: 0
visibility: "public"
views: {int(video["views"])}
---

<div class="video-embed">
<iframe src="https://www.youtube.com/embed/{video_id}" title="{html.escape(shown, quote=True)}" allowfullscreen loading="lazy"></iframe>
</div>
{body}"""
    return path, content


def sync(xml_bytes=None):
    existing = existing_video_ids()
    print(f"Existing pages: {len(existing)}")
    videos = parse_top10s(xml_bytes if xml_bytes is not None else fetch_feed())
    print(f"Top 10s in the feed: {len(videos)}")
    created = []
    for video in videos:
        if video["id"] in existing:
            print(f"  Already on the site: {video['title']}")
            continue
        path, content = render_page(video)
        if path.exists():
            print(f"  Skipped, file exists: {path.name}")
            continue
        if "surfclips.tv" in content.lower() or "\u2014" in content or "\u2013" in content:
            raise SystemExit(f"Refusing to write {path.name}: site text must use surfing-tv.com")
        CONTENT_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        existing.add(video["id"])
        created.append(path.name)
        print(f"  Created: {path.name}")
    print(f"Done. Created {len(created)} new Top 10 page(s).")
    return created


def self_check():
    sample = "\n".join(
        [
            "0:07 #1 John John Florence - Hawaii",
            "#surfing #surf #barrel #pipeline #johnjohnflorence",
            "https://surfclips.tv/shop",
        ]
    )
    tags = hashtags(sample)
    if tags[:4] != ["surfing", "surf", "barrel", "pipeline"] or "1" in tags:
        raise SystemExit(f"hashtag filter failed: {tags}")
    rewritten = public_text("Watch at https://www.surfclips.tv/shop today.")
    if "surfclips.tv" in rewritten.lower() or "https://surfing-tv.com/shop" not in rewritten:
        raise SystemExit(f"link rewrite failed: {rewritten}")
    if "\u2014" in public_text("a \u2014 b") or "\u2013" in public_text("a \u2013 b"):
        raise SystemExit("dash rewrite failed")


def main():
    self_check()
    try:
        sync()
    except Exception as exc:
        print(f"Top 10 RSS sync failed: {exc}", file=sys.stderr)
        return 1
    # The scheduled job on main runs this file. Series pages have to be
    # refreshed here too, or a newly public interview never reaches the site.
    try:
        from sync_series_rss import self_check as series_check
        from sync_series_rss import sync as sync_series

        series_check()
        sync_series()
    except Exception as exc:
        print(f"Series RSS sync failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
