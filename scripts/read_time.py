"""Sync daily reading durations independently of heatmap rendering."""
import json
import os
from pathlib import Path

import pendulum

from config import tz
from notion_helper import NotionHelper
from utils import get_date, get_icon, get_number, get_property_value, get_relation, get_title
from weread_gateway import get_reader


def day_from_timestamp(timestamp):
    return pendulum.from_timestamp(timestamp, tz=tz).start_of("day")


def day_title(day):
    return day.strftime("%Y年%m月%d日")


def sync_times(notion, times):
    existing = notion.query_all(notion.day_database_id)
    rows = {}
    for page in existing:
        props = page["properties"]
        title = get_property_value(props.get("标题"))
        timestamp = get_property_value(props.get("时间戳"))
        if not title and timestamp is not None:
            title = day_title(day_from_timestamp(timestamp))
        if title:
            rows.setdefault(title, page)
    created = updated = 0
    for timestamp, seconds in sorted(times.items()):
        day = day_from_timestamp(timestamp)
        title = day_title(day)
        page = rows.get(title)
        if page:
            props = page["properties"]
            changes = {}
            if props["时长"]["number"] != seconds:
                changes["时长"] = get_number(seconds)
            if props["时间戳"]["number"] != day.int_timestamp:
                changes["时间戳"] = get_number(day.int_timestamp)
            if changes:
                notion.update_book_page(page_id=page["id"], properties=changes)
                updated += 1
        else:
            props = {
                "标题": get_title(title), "时间戳": get_number(day.int_timestamp),
                "日期": get_date(day.to_datetime_string()), "时长": get_number(seconds),
                "年": get_relation([notion.get_year_relation_id(day)]),
                "月": get_relation([notion.get_month_relation_id(day)]),
                "周": get_relation([notion.get_week_relation_id(day)]),
            }
            rows[title] = notion.create_page(
                parent={"type": "database_id", "database_id": notion.day_database_id},
                icon=get_icon("https://www.notion.so/icons/target_red.svg"),
                properties=props,
            )
            created += 1
    print(f"SYNC day rows created: {created}, updated: {updated}")


def read_times(api):
    values = api.get_api_data()["readTimes"]
    if not values:
        raise ValueError("No WeRead history returned")
    times = {}
    for key, duration in values.items():
        timestamp = day_from_timestamp(int(key)).int_timestamp
        if not isinstance(duration, (float, int)) or duration < 0 or timestamp in times:
            raise ValueError("Invalid WeRead day")
        times[timestamp] = duration
    return times


def save_heatmap_data(times, destination, year):
    # Write only aggregate minutes, outside the Git checkout.
    track = {day_from_timestamp(k).to_date_string(): round(v / 60, 2)
             for k, v in times.items() if day_from_timestamp(k).year == year}
    if not track:
        raise ValueError("No WeRead history for the requested year")
    Path(destination).write_text(json.dumps(track), encoding="utf-8")


def sync_history():
    values = read_times(get_reader())
    # A valid public chart can still be published if the Notion page is inaccessible.
    try:
        if os.getenv("HEATMAP_DATA"):
            save_heatmap_data(values, os.environ["HEATMAP_DATA"], int(os.environ["YEAR"]))
            if os.getenv("GITHUB_OUTPUT"):
                with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
                    print("chart_ready=true", file=stream)
    finally:
        sync_times(NotionHelper(), values)


if __name__ == "__main__":
    sync_history()
