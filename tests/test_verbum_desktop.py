import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from verbum.desktop import install_desktop, APP_ID

class DesktopTests(unittest.TestCase):
    def test_install_reader(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"XDG_DATA_HOME":tmp}), patch("verbum.desktop.shutil.which", return_value="/bin/test"), patch("verbum.desktop.subprocess.run") as run:
            install_desktop()
            desktop = (Path(tmp)/"applications"/(APP_ID+".desktop")).read_text()
            self.assertIn("-m verbum --root ", desktop)
            self.assertIn(str(Path(tmp)/"verbum"), desktop)
            self.assertNotIn("MimeType=", desktop)
            self.assertNotIn("%F", desktop)
            self.assertFalse((Path(tmp)/"mime").exists())
            run.assert_called_once_with(["update-desktop-database",str(Path(tmp)/"applications")],check=True)
