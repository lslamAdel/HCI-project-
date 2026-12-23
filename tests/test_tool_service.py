import time
import unittest

import numpy as np

import app as skribble
from services import tool_service as tools

FRAME = np.zeros((480, 640, 3), np.uint8)


def wait_for(check, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


class ToolStabilizerTests(unittest.TestCase):
    def test_one_wrong_frame_does_not_change_the_tool(self):
        stabilizer = tools.ToolStabilizer()
        self.assertIsNone(stabilizer.update({"pen": 0.9}))
        self.assertEqual(stabilizer.update({"pen": 0.9}), "pen")
        self.assertEqual(stabilizer.update({"eraser": 0.8}), "pen")
        for _ in range(4):
            active = stabilizer.update({"eraser": 0.8})
        self.assertEqual(active, "eraser")

    def test_faint_background_blips_pick_nothing(self):
        stabilizer = tools.ToolStabilizer()
        for seen in ({"pen": 0.25}, {}, {}, {"pencil": 0.3}, {}, {"pen": 0.25}):
            stabilizer.update(seen)
        self.assertIsNone(stabilizer.active)


class ToolServiceTests(unittest.TestCase):
    def test_runs_only_while_a_drawing_page_asks(self):
        service = tools.ToolService(lambda: lambda frame: {"eraser": (0.9, [0.1, 0.1, 0.4, 0.6])})
        service.submit(FRAME)
        self.assertIsNone(service._thread)

        def eraser_active():
            service.want()
            service.submit(FRAME)
            return service.snapshot()["active"] == "eraser"

        self.assertTrue(wait_for(eraser_active))
        self.assertEqual(service.snapshot()["box"], [0.1, 0.1, 0.4, 0.6])
        self.assertTrue(service.snapshot()["holding"])

    def test_a_broken_model_is_reported_and_does_not_crash(self):
        def broken():
            raise RuntimeError("no model")

        service = tools.ToolService(broken)
        service.want()
        with self.assertLogs(tools.logger, "ERROR"):
            service.submit(FRAME)
            self.assertTrue(wait_for(lambda: not service.snapshot()["available"]))
        self.assertIn("no model", service.snapshot()["error"])

    def test_state_endpoint_includes_the_tool(self):
        state = skribble.app.test_client().get("/api/gestures/state?tools=1").get_json()
        self.assertIn("active", state["tool"])

    @unittest.skipIf(tools.ov is None, "openvino is not installed")
    def test_bundled_model_loads_and_ignores_an_empty_picture(self):
        self.assertEqual(tools.YoloDetector()(FRAME), {})


if __name__ == "__main__":
    unittest.main()
