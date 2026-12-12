"""A rebuild updates release files without touching libraries or preferences."""
from pathlib import Path
import tempfile
import unittest

from tools.build_portable import deploy


class PackagingTests(unittest.TestCase):
    def test_deploy_preserves_projects_and_preferences(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work') as temporary:
            root=Path(temporary);source=root/'build';destination=root/'release'
            (source/'_internal').mkdir(parents=True);(source/'_internal'/'app.dat').write_bytes(b'new')
            (source/'PhotoReview.exe').write_bytes(b'new executable')
            (destination/'Projects'/'Existing library').mkdir(parents=True)
            (destination/'Projects'/'Existing library'/'photos.sqlite3').write_bytes(b'preserve reviews')
            (destination/'user-data').mkdir();(destination/'user-data'/'recent.json').write_bytes(b'preserve recent')
            (destination/'PhotoReview.exe').write_bytes(b'old executable')
            deploy(source,destination)
            self.assertEqual((destination/'PhotoReview.exe').read_bytes(),b'new executable')
            self.assertEqual((destination/'Projects'/'Existing library'/'photos.sqlite3').read_bytes(),b'preserve reviews')
            self.assertEqual((destination/'user-data'/'recent.json').read_bytes(),b'preserve recent')
            self.assertEqual((destination/'_internal'/'app.dat').read_bytes(),b'new')
