import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from creo_mcp.creoson import CreosonClient, CreosonError
from creo_mcp.skeleton_tools import tools


class SkeletonToolsTests(unittest.TestCase):
    def setUp(self):
        self.runner = Path("fake-creo-skeleton.exe")
        self.client = CreosonClient("http://127.0.0.1:9056/creoson")
        self.tool = tools(self.runner)["creo_assembly_create_skeleton"]
        self.target = {"assembly": "fixture.asm", "name": "layout", "template": "master.prt"}

    @patch("creo_mcp.skeleton_tools.subprocess.run")
    def test_verifies_a_native_skeleton_in_the_target_assembly(self, run):
        run.return_value.stdout = json.dumps({
            "ok": True, "present": True, "created": True, "skeleton": "LAYOUT",
        }).encode()
        result = self.tool.execute(self.client, self.target)
        self.assertEqual(run.call_args.args[0], [str(self.runner), "create", "fixture", "layout", "master"])
        self.assertEqual(result["skeleton"], "LAYOUT.prt")
        self.assertTrue(result["verified"])

    @patch("creo_mcp.skeleton_tools.subprocess.run")
    def test_preserves_toolkit_stage_and_readback_write_status(self, run):
        run.return_value.stdout = b'{"ok":false,"stage":"readback","created":true,"toolkit_code":-1}'
        with self.assertRaises(CreosonError) as error:
            self.tool.execute(self.client, self.target)
        self.assertEqual(error.exception.details, {"stage": "readback", "toolkit_code": -1, "write_accepted": True})

    @patch("creo_mcp.skeleton_tools.subprocess.run")
    def test_does_not_repeat_a_timed_out_write(self, run):
        run.side_effect = subprocess.TimeoutExpired([str(self.runner)], 25)
        with self.assertRaises(CreosonError) as error:
            self.tool.execute(self.client, self.target)
        self.assertEqual(error.exception.details["write_outcome"], "unknown")
        self.assertEqual(run.call_count, 1)
