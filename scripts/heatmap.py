"""Replace only a recognized WeRead chart on the selected Notion page."""
import os
import re
from urllib.parse import parse_qs, urlsplit

VIEWER = "https://heatmap.malinkang.com/"
CHART_PATH = re.compile(
    r"/[\w.-]+/weread2notion(?:[-_]pro)?/(?:refs/heads/)?(?:main|master)/OUT_FOLDER/[\w.-]+\.svg",
    re.IGNORECASE,
)


def chart_url(block):
    if block.get("archived") or block.get("in_trash"):
        return None
    if block.get("type") == "embed":
        value = block["embed"].get("url")
    elif block.get("type") == "image":
        value = (block["image"].get("external") or {}).get("url")
    else:
        return None
    if not value:
        return None
    if value.startswith(VIEWER):
        target = parse_qs(urlsplit(value).query).get("image", [""])[0]
        if not target and block["type"] == "embed" and value == VIEWER:
            return value
    else:
        target = value
    if target.startswith("https://raw.githubusercontent.com/") and CHART_PATH.fullmatch(urlsplit(target).path):
        return value
    return None


def select_chart(blocks, preferred):
    charts = [b for b in blocks if chart_url(b)]
    if preferred:
        normalized = preferred.replace("-", "").lower()
        return next((b for b in charts if b["id"].replace("-", "").lower() == normalized), None)
    if len(charts) == 1:
        return charts[0]
    return None


def replace_chart(helper):
    target = select_chart(helper.heatmaps, os.getenv("HEATMAP_BLOCK_ID"))
    if not target:
        print("SYNC no unique matching WeRead heatmap on this page, leaving all blocks untouched")
        return
    image = (f"https://raw.githubusercontent.com/{os.environ['GITHUB_REPOSITORY']}/main/"
             f"OUT_FOLDER/{os.environ['HEATMAP_FILE']}")
    kind = target["type"]
    previous = chart_url(target)
    url = f"{VIEWER}?image={image}" if kind == "embed" and previous.startswith(VIEWER) else image
    if url == previous:
        print("SYNC heatmap already uses the current URL")
        return
    current = helper.client.blocks.retrieve(block_id=target["id"])
    if current.get("type") != kind or chart_url(current) != previous:
        raise RuntimeError("Heatmap block changed during sync")
    changes = {"url": url} if kind == "embed" else {"type": "external", "external": {"url": url}}
    result = helper.client.blocks.update(block_id=target["id"], **{kind: changes})
    if chart_url(result) != url:
        raise RuntimeError("Heatmap link not confirmed")
    print("SYNC heatmap link updated and confirmed")
