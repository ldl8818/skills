"""Exercise interactive approvals without contacting a provider."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

source = Path(__file__).resolve().parents[1] / "scripts/vision/interaction.py"
spec = importlib.util.spec_from_file_location("interaction", source)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class Confirmation(unittest.TestCase):
    def setUp(self):
        self.plan = {"backend": "longcat", "stage": "selection", "source": {"name": "demo.mov"}}
        self.run = self.enterContext(patch.object(m.subprocess, "run"))
        self.enterContext(patch.object(m.sys.stdin, "isatty", return_value=True))
        self.enterContext(patch.object(Path, "is_file", return_value=True))

    def confirm(self, **kwargs):
        return m.confirm_cloud_upload(self.plan, **{"confirmed": False, "plan_only": False, **kwargs})

    def test_original_decisions_and_noninteractive(self):
        self.assertFalse(self.confirm(plan_only=True, confirmed=True))
        self.assertTrue(self.confirm(confirmed=True))
        self.assertTrue(self.confirm(input_fn=lambda p: "是"))
        self.assertFalse(self.confirm(input_fn=lambda p: "n"))
        with self.assertRaises(m.VisionInteractionError):
            self.confirm(interactive=False)
        self.run.assert_not_called()

    def test_scope_and_refusal(self):
        self.run.return_value = subprocess.CompletedProcess([], 0, "approved\n")
        self.assertTrue(self.confirm())
        detail = self.run.call_args.kwargs["input"]
        for value in ("LongCat", "selection", "demo.mov"):
            self.assertIn(value, detail)
        self.run.return_value = subprocess.CompletedProcess([], 1, "approved\n")
        self.assertFalse(self.confirm())

    def test_replaced_media(self):
        with tempfile.TemporaryDirectory() as temp:
            clip = Path(temp) / "clip.mp4"
            clip.write_bytes(b"before")

            def change(*args, **kwargs):
                clip.write_bytes(b"new")
                return subprocess.CompletedProcess([], 0, "approved\n")

            self.run.side_effect = change
            with self.assertRaises(m.VisionInteractionError):
                self.confirm(upload_paths=(clip,))
