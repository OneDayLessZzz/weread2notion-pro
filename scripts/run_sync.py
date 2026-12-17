"""Keep exception bodies, book titles, private identifiers and request URLs out of public CI logs."""
import os
import runpy
import sys
from pathlib import Path

from check_sync import report_error
from notion_helper import NotionHelper


def update_heatmap():
    helper = NotionHelper(read_only=True)
    block_id = os.getenv("HEATMAP_BLOCK_ID") or helper.heatmap_block_id
    if not block_id:
        print("SYNC no existing heatmap embed found, skipping link update")
        return
    filename = Path(os.environ["HEATMAP_FILE"]).name
    image = f"https://raw.githubusercontent.com/{os.environ['GITHUB_REPOSITORY']}/main/OUT_FOLDER/{filename}"
    helper.update_heatmap(block_id, f"https://heatmap.malinkang.com/?image={image}")
    print("SYNC heatmap link updated")


if __name__ == "__main__":
    task = sys.argv[1]
    try:
        if task == "heatmap":
            update_heatmap()
        elif task in ("book", "weread", "read_time"):
            runpy.run_module(task, run_name="__main__")
        else:
            raise ValueError("Unknown task")
    except Exception as exc:
        report_error(task, exc)
        sys.exit(1)
