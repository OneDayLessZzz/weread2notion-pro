"""Keep exception bodies, book titles, private identifiers and request URLs out of public CI logs."""
import runpy
import sys
from heatmap import replace_chart

from check_sync import report_error
from notion_helper import NotionHelper


if __name__ == "__main__":
    task = sys.argv[1]
    try:
        if task == "heatmap":
            replace_chart(NotionHelper(read_only=True))
        elif task in ("book", "weread", "read_time"):
            runpy.run_module(task, run_name="__main__")
        else:
            raise ValueError("Unknown task")
    except Exception as exc:
        report_error(task, exc)
        sys.exit(1)
