"""Desktop startup regression tests (no display needed).

1. With PySide6 installed, importing main_window must succeed and bind the
   ``PySide6`` module name. (Regression: the else-branch imported names from
   PySide6.QtCore but never ``import PySide6``, so line 63 raised NameError
   and tgac-desktop crashed before showing a window.)
2. Without PySide6, the supported entry point (launcher) must print the
   friendly install message and exit 2 — no traceback, and main_window must
   never be imported (its page classes assume Qt).
"""
import importlib.util
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
HAS_PYSIDE6 = importlib.util.find_spec("PySide6") is not None


def _run(code: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run([sys.executable, "-c", code], capture_output=True,
                          text=True, env=env, timeout=120)


class TestDesktopImportWithQt(unittest.TestCase):
    @unittest.skipUnless(HAS_PYSIDE6, "PySide6 not installed in this environment")
    def test_main_window_import_binds_pyside6_name(self):
        proc = _run(
            "import tech_gamer_caster.desktop.main_window as mw\n"
            "import PySide6\n"
            "assert mw.PySide6 is PySide6, 'PySide6 name not bound in main_window'\n"
            "assert hasattr(mw, 'MainWindow') and hasattr(mw, 'DashboardPage')\n"
            "print('IMPORT_OK')\n"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("IMPORT_OK", proc.stdout)
        self.assertNotIn("NameError", proc.stderr)


class TestDesktopLauncherWithoutQt(unittest.TestCase):
    def test_launcher_friendly_exit_when_pyside6_missing(self):
        # Simulate a PySide6-less machine in a subprocess: find_spec reports
        # None and any real PySide6 import is blocked.
        proc = _run(
            "import importlib.util, sys\n"
            "_real = importlib.util.find_spec\n"
            "importlib.util.find_spec = lambda name, package=None: "
            "None if name.split('.')[0] == 'PySide6' else _real(name, package)\n"
            "class _Blocker:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name.split('.')[0] == 'PySide6':\n"
            "            raise ModuleNotFoundError(name)\n"
            "        return None\n"
            "sys.meta_path.insert(0, _Blocker())\n"
            "from tech_gamer_caster.desktop.launcher import main\n"
            "print('LAUNCHER_RC', main())\n"
            "assert 'tech_gamer_caster.desktop.main_window' not in sys.modules\n"
            "print('NO_QT_IMPORT_OK')\n"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("PySide6 is not installed", proc.stderr)
        self.assertIn("LAUNCHER_RC 2", proc.stdout)
        self.assertIn("NO_QT_IMPORT_OK", proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()
