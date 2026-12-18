import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from heatmap import VIEWER, chart_url, replace_chart, select_chart

BASE = "https://raw.githubusercontent.com/"
OLD = BASE + "template/weread2notion-pro/main/OUT_FOLDER/example.svg"
NEW = BASE + "test/weread2notion-pro/main/OUT_FOLDER/current.svg"


def block(kind, url, uid="chart"):
    data = {"url": url} if kind == "embed" else {"type": "external", "external": {"url": url}}
    return {"id": uid, "type": kind, kind: data}


class HeatmapTests(unittest.TestCase):
    def run_replace(self, helper):
        with patch.dict(os.environ, {"GITHUB_REPOSITORY": "test/weread2notion-pro",
                                     "HEATMAP_FILE": "current.svg"}, clear=True), redirect_stdout(io.StringIO()):
            replace_chart(helper)

    def test_no_other_images_or_charts(self):
        avatar = block("image", "https://example.com/avatar.jpg", "avatar")
        other = block("embed", VIEWER + "?image=" + OLD.replace("weread2notion-pro", "toggl2notion"))
        self.assertIsNone(chart_url(avatar))
        self.assertIsNone(chart_url(other))
        valid = block("image", OLD)
        self.assertIsNone(select_chart([avatar, valid], "avatar"))
        self.assertIsNone(select_chart([valid, block("embed", VIEWER + "?image=" + OLD, "second")], ""))
        self.assertIsNone(select_chart([valid], "stale"))
        self.assertIsNone(select_chart([dict(valid, archived=True)], ""))

    def test_replace_in_place_with_verified_result(self):
        for kind, prefix in [("image", ""), ("embed", VIEWER + "?image=")]:
            target = block(kind, prefix + OLD)
            helper = Mock(heatmaps=[target])
            client = helper.client.blocks
            client.retrieve.return_value = target
            new = block(kind, prefix + NEW)
            client.update.return_value = new
            self.run_replace(helper)
            client.update.assert_called_once_with(block_id="chart", **{kind: new[kind]})
            client.delete.assert_not_called()
            helper.heatmaps = [new]
            self.run_replace(helper)
            client.update.assert_called_once()

    def test_intervening_user_edit_wins(self):
        helper = Mock(heatmaps=[block("image", OLD)])
        helper.client.blocks.retrieve.return_value = block("image", "https://example.com/avatar.jpg")
        with self.assertRaises(RuntimeError):
            self.run_replace(helper)
        helper.client.blocks.update.assert_not_called()
