from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import unittest


class ExtensionTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is needed for the extension mock test")
    def test_dock_position_pinning_and_manual_drag(self) -> None:
        script = Path(__file__).with_suffix(".js")
        result = subprocess.run(
            ["node", str(script)],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Waymoon extension dock logic: OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
