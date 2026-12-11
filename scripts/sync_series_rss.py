#!/usr/bin/env python3
"""
Public interviews and series for surfing-tv.com

Reads the public YouTube playlist feeds and tags a Hugo page for each video
a logged-out viewer can play. Members-only videos stay out of the homepage
section until the watch page drops the members gate.

    python3 scripts/sync_series_rss.py

Playlists (channel UCqDiN-l8JOa6xZA0NCTjffw):
    Between Sets Podcast  PLO6izba3IbzA   full interviews
    Legends               PLbdN8gX9fc7s   full episodes

Topic cuts live on Between Sets Clips and are not used. Shorts are not
used. A logged-out watch page has to play. Members-only videos, including
Dr. Chris Lowe's full interview until it is public, stay off.
"""

import html
import json
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

CHANNEL_PLAYLISTS = (
    ("PLO6izba3IbzA", "between-sets", "Between Sets"),
    ("PLbdN8gX9fc7s", "legends", "Legends"),
)
# Full episodes run several minutes. Topic cuts in the library are under
# three minutes, and Shorts are about a minute or less.
LONG_FORM_SECONDS = 240

CONTENT_DIR = Path(__file__).parent.parent / "content" / "clips"
SITE_ORIGIN = "https://surfing-tv.com"
MEMBERS_GATE = "members-only content like this video"

ATOM = "http://www.w3.org/2005/Atom"
YT = "http://www.youtube.com/xml/schemas/2015"
MEDIA = "http://search.yahoo.com/mrss/"

# Imported lazily inside functions that need the Top 10 helpers, so this
# file can be imported without running that sync.


def fetch(url):
    req = urllib.request.Request(url)
    req.add_header("User-Agent", "Mozilla/5.0 (compatible; SurfingTV/1.0)")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def public_from_html(body):
    """Logged-out playback. Members-only and removed videos stay out."""
    if MEMBERS_GATE in body or "This video is unavailable" in body:
        return False
    if 'playabilityStatus":{"status":"ERROR"' in body:
        return False
    if 'playabilityStatus":{"status":"UNPLAYABLE"' in body and "members-only" in body:
        return False
    return True


def is_public_video(video_id):
    """True when a logged-out viewer can play the video.

    Playlist RSS includes members-only videos. A public video asks a bot to
    sign in. A members video says "members-only content like this video".
    """
    url = f"https://www.youtube.com/watch?v={video_id}"
    time.sleep(1.5)
    try:
        body = fetch(url).decode("utf-8", "replace")
    except Exception as exc:
        print(f"  Could not check {video_id}, leaving the page unchanged: {exc}")
        return None
    return public_from_html(body)


def child_text(parent, tag, namespace=ATOM):
    if parent is None:
        return ""
    node = parent.find(f"{{{namespace}}}{tag}")
    if node is None or node.text is None:
        return ""
    return html.unescape(node.text.strip())


def parse_playlist(xml_bytes):
    root = ET.fromstring(xml_bytes)
    videos = []
    for entry in root.findall(f"{{{ATOM}}}entry"):
        video_id = child_text(entry, "videoId", YT)
        title = child_text(entry, "title")
        published = child_text(entry, "published")
        if not video_id or not title or not published:
            continue
        group = entry.find(f"{{{MEDIA}}}group")
        description = child_text(group, "description", MEDIA)
        videos.append(
            {
                "id": video_id,
                "title": title,
                "published": published,
                "description": description,
            }
        )
    return videos


def pages_for_video(video_id):
    found = []
    if not CONTENT_DIR.exists():
        return found
    for path in CONTENT_DIR.glob("*.md"):
        text = path.read_text()
        match = re.search(r'^video_id:\s*"?([^"\s]+)"?', text, re.MULTILINE)
        if match and match.group(1) == video_id:
            found.append(path)
    return found


def front_matter_field(text, name):
    match = re.search(rf'^{name}:\s*"?(.*?)"?\s*$', text, re.MULTILINE)
    return match.group(1) if match else ""


def choose_page(paths, yt_title):
    """One page per video. Prefer the page whose title is the public title."""
    if not paths:
        return None
    ranked = []
    for path in paths:
        text = path.read_text()
        title = front_matter_field(text, "title")
        draft = front_matter_field(text, "draft") == "true"
        visibility = front_matter_field(text, "visibility") or "public"
        score = 0
        if title == yt_title:
            score += 4
        if not draft:
            score += 2
        if visibility == "public":
            score += 1
        ranked.append((score, path.stat().st_mtime, path))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return ranked[0][2]


def published_iso(published):
    stamp = published.replace("Z", "+00:00")
    return datetime.fromisoformat(stamp).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_site_links(text):
    """Keep surfing-tv.com. Drop surfclips.tv and shop links."""
    text = re.sub(r"\s*[\u2014\u2013]\s*", " - ", text)
    text = re.sub(
        r"https?://(?:www\.)?surfclips\.tv\S*",
        SITE_ORIGIN,
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"https?://surf-clips-tv-shop\.fourthwall\.com\S*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"https?://(?:www\.)?surfing-tv\.com/shop\S*",
        SITE_ORIGIN,
        text,
        flags=re.IGNORECASE,
    )
    kept = []
    for line in text.splitlines():
        stripped = line.strip()
        if re.search(r"(?i)members are watching first|goes public for everyone", stripped):
            continue
        if re.fullmatch(r"(?i)(wilbur merch!?\s*)?(https://surfing-tv.com\s*)*", stripped):
            if "wilbur" in stripped.lower():
                continue
        kept.append(line.rstrip())
    return "\n".join(kept).rstrip() + "\n"


def set_series_fields(text, series_id, label, published, promote):
    text = clean_site_links(text)
    if promote:
        text = re.sub(r"^draft:\s*true\s*$", "draft: false", text, flags=re.MULTILINE)
        text = re.sub(
            r'^visibility:\s*"private"\s*$',
            'visibility: "public"',
            text,
            flags=re.MULTILINE,
        )
        iso = published_iso(published)
        text = re.sub(r"^date:\s*.+$", f"date: {iso}", text, count=1, flags=re.MULTILINE)
    text = re.sub(r'^series:\s*".*"\s*\n', "", text, flags=re.MULTILINE)
    text = re.sub(r'^series_label:\s*".*"\s*\n', "", text, flags=re.MULTILINE)
    fields = f'series: "{series_id}"\nseries_label: "{label}"\n'
    return re.sub(r"\n---\n", f"\n{fields}---\n", text, count=1)


def clear_series_fields(text):
    text = re.sub(r'^series:\s*".*"\s*\n', "", text, flags=re.MULTILINE)
    text = re.sub(r'^series_label:\s*".*"\s*\n', "", text, flags=re.MULTILINE)
    return text


def render_new_page(video, series_id, label):
    from sync_top10_rss import (
        escape_yaml,
        hashtags,
        meta_description,
        page_path,
        rebrand_display_title,
        slugify,
        summary_paragraph,
    )

    shown = rebrand_display_title(video["title"])
    summary = clean_site_links(summary_paragraph(video["description"])).strip()
    description = meta_description(shown, summary)
    # page_path slugifies the original title and uses the feed date.
    path, iso = page_path(video)
    # series pages are clips, not Top 10s. Rebuild the page instead of the
    # Top 10 renderer so clip_type stays "clip".
    del path
    published = video["published"].replace("Z", "+00:00")
    pub_date = datetime.fromisoformat(published)
    filename = CONTENT_DIR / f"{pub_date.strftime('%Y-%m-%d')}-{slugify(video['title'])}.md"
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
tags: {json.dumps(hashtags(video["description"]))}
type: "clips"
clip_type: "clip"
duration: 0
visibility: "public"
views: 0
series: "{series_id}"
series_label: "{label}"
---

<div class="video-embed">
<iframe src="https://www.youtube.com/embed/{video_id}" title="{html.escape(shown, quote=True)}" allowfullscreen loading="lazy"></iframe>
</div>
{body}"""
    content = clean_site_links(content)
    if "surfclips.tv" in content.lower() or "/shop" in content.lower() or "\u2014" in content:
        raise SystemExit(f"Refusing to write {filename.name}: site text must use {SITE_ORIGIN}")
    return filename, content


def is_long_form(text):
    if front_matter_field(text, "clip_type") == "short":
        return False
    raw = front_matter_field(text, "duration") or "0"
    try:
        seconds = int(raw)
    except ValueError:
        seconds = 0
    if seconds and seconds < LONG_FORM_SECONDS:
        return False
    return True


def drop_short_form():
    """Take topic cuts and Shorts back out of the section."""
    if not CONTENT_DIR.exists():
        return
    for path in CONTENT_DIR.glob("*.md"):
        text = path.read_text()
        if not re.search(r'(?m)^series:\s*"', text):
            continue
        if is_long_form(text):
            continue
        path.write_text(clear_series_fields(text))
        print(f"  Removed short-form: {path.name}")


def sync():
    print("Removing topic cuts and Shorts from the section")
    drop_short_form()
    tagged = []
    skipped = []
    for playlist_id, series_id, label in CHANNEL_PLAYLISTS:
        url = f"https://www.youtube.com/feeds/videos.xml?playlist_id={playlist_id}"
        print(f"Playlist {label} ({playlist_id})")
        try:
            videos = parse_playlist(fetch(url))
        except Exception as exc:
            print(f"  Feed failed, leaving this playlist unchanged: {exc}")
            continue
        print(f"  {len(videos)} video(s) in the feed")
        for video in videos:
            paths = pages_for_video(video["id"])
            if paths and not is_long_form(paths[0].read_text()):
                for path in paths:
                    text = path.read_text()
                    if re.search(r'(?m)^series:\s*"', text):
                        path.write_text(clear_series_fields(text))
                        print(f"  Removed short-form: {path.name}")
                print(f"  Not a full episode: {video['title']}")
                continue
            public = is_public_video(video["id"])
            if public is None:
                continue
            if not public:
                for path in paths:
                    text = path.read_text()
                    if 'series:' in text:
                        path.write_text(clear_series_fields(text))
                        print(f"  Removed from the section (members only): {video['title']}")
                skipped.append(video["title"])
                print(f"  Not public yet: {video['title']}")
                continue
            page = choose_page(paths, video["title"])
            if page is None:
                path, content = render_new_page(video, series_id, label)
                if path.exists():
                    print(f"  Skipped, file exists: {path.name}")
                    continue
                CONTENT_DIR.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
                tagged.append(video["title"])
                print(f"  Created: {path.name}")
                continue
            text = page.read_text()
            promote = (
                front_matter_field(text, "draft") == "true"
                or front_matter_field(text, "visibility") == "private"
            )
            updated = set_series_fields(text, series_id, label, video["published"], promote)
            if updated != text:
                page.write_text(updated)
                print(f"  Tagged: {page.name}")
            else:
                print(f"  Already tagged: {page.name}")
            tagged.append(video["title"])
            for extra in paths:
                if extra == page and 'series:' in extra.read_text():
                    continue
                if extra == page:
                    continue
                extra_text = extra.read_text()
                if re.search(r'^series:\s*"', extra_text, re.MULTILINE):
                    extra.write_text(clear_series_fields(extra_text))
                    print(f"  Cleared duplicate: {extra.name}")
    print(f"Public full episodes: {len(tagged)}. Held back: {len(skipped)}.")
    return tagged, skipped


def self_check():
    public_html = 'playabilityStatus":{"status":"LOGIN_REQUIRED","reason":"Sign in to confirm you are not a bot."}'
    members_html = (
        'playabilityStatus":{"status":"UNPLAYABLE","reason":'
        '"Join this channel to get access to members-only content like this video, and other exclusive perks."}'
    )
    if not public_from_html(public_html) or public_from_html(members_html):
        raise SystemExit("members gate check failed")
    unavailable = 'playabilityStatus":{"status":"ERROR","reason":"This video is unavailable"'
    if public_from_html(unavailable):
        raise SystemExit("unavailable videos must stay off the section")
    sample = "Line\nhttps://surfclips.tv/shop\nhttps://surfing-tv.com\n"
    cleaned = clean_site_links(sample)
    if "surfclips.tv" in cleaned.lower() or "/shop" in cleaned.lower():
        raise SystemExit(f"link clean failed: {cleaned!r}")


def main():
    self_check()
    try:
        sync()
    except Exception as exc:
        print(f"Series RSS sync failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
