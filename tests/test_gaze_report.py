import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app as skribble
from services import gaze_store


class OfflineGazeReportTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        data_dir = Path(self.temp_dir.name)
        self.data_patch = mock.patch.object(gaze_store, "DATA", data_dir)
        self.db_patch = mock.patch.object(gaze_store, "DB_FILE", data_dir / "gaze.db")
        self.report_patch = mock.patch.object(
            skribble, "GAZE_REPORT_FILE", data_dir / "gaze_heatmap_report.html"
        )
        self.data_patch.start()
        self.db_patch.start()
        self.report_patch.start()

    def tearDown(self):
        self.report_patch.stop()
        self.db_patch.stop()
        self.data_patch.stop()
        self.temp_dir.cleanup()

    def test_report_contains_gaze_data_and_works_without_server_requests(self):
        gaze_store.add_samples(
            "visit-one",
            "Farah",
            "draw",
            "standard",
            [[0.25, 0.5, "header", 1.0]],
            layout=[{"zone": "header", "label": "Header", "x": 0.1, "y": 0.1, "w": 0.8, "h": 0.2}],
            size=(1280, 720),
        )

        report_file = skribble.write_offline_gaze_report()
        report_html = report_file.read_text(encoding="utf-8")

        self.assertIn('id="hm-report-data"', report_html)
        self.assertIn("[0.25, 0.5]", report_html)
        self.assertIn('"draw"', report_html)
        self.assertIn("../static/js/heatmap.js", report_html)
        self.assertIn("Header", report_html)


if __name__ == "__main__":
    unittest.main()
