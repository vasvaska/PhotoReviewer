"""Tests for GIF metadata editing (embedded XMP, .gif.xmp fallback, and rollback)."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

from PIL import Image

from photoreview import library, operations, project, runtime, scanner
from photoreview.preservation import gif_metadata, image_writer, video_support


def _make_static_gif(path):
    Image.new('P', (24, 18), 1).save(path, format='GIF')


def _make_animated_gif(path):
    f1 = Image.new('RGBA', (24, 18), (255, 0, 0, 255))
    f2 = Image.new('RGBA', (24, 18), (0, 255, 0, 0))
    f2.paste((0, 0, 255, 255), (4, 4, 16, 14))
    f1.save(
        path,
        format='GIF',
        save_all=True,
        append_images=[f2],
        duration=[120, 240],
        loop=0,
        disposal=2,
        transparency=0,
    )


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class GifMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent / 'test-work')
        self.root = Path(self.temp.name)
        self.drive = self.root / 'drive'
        self.app = self.root / 'app'
        self.rec = self.root / 'rec'
        self.drive.mkdir()
        self.app.mkdir()
        self.rec.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def _ctx(self, ident, path):
        lib = {
            ident: {
                'id': ident,
                'path': str(path),
                'kind': 'photo',
                'date': '',
                'time': '',
                'city': '',
                'country': '',
                'latitude': '',
                'longitude': '',
                'baseline': {'date': '', 'time': '', 'city': '', 'country': '', 'latitude': '', 'longitude': ''},
                'error': '',
            }
        }
        return type('Ctx', (), {
            'LIBRARY': lib,
            'DRIVE': self.drive,
            'APP': self.app,
            'RECOVERY': self.rec,
            'exif_read': staticmethod(runtime.exif_read),
            'run_exif': staticmethod(runtime.run_exif),
            'now': staticmethod(project.now),
        })()

    def test_animated_gif_embedded_xmp_preserves_frames_timing_loop_and_transparency(self):
        path = self.drive / 'anim.gif'
        _make_animated_gif(path)
        before_frames = gif_metadata.gif_frames_snapshot(path)
        before_stream = gif_metadata.gif_preservation_hash(path)

        res = gif_metadata.apply_one(
            self._ctx('g1', path),
            'g1',
            {
                'changes': json.dumps({
                    'date': '2021-07-15',
                    'time': '14:22:33',
                    'city': 'Sofia',
                    'country': 'Bulgaria',
                    'latitude': '42.6977',
                    'longitude': '23.3219',
                }),
                'applied_values': None,
            },
        )
        self.assertEqual(res['metadataStorage'], 'embedded')
        self.assertFalse(Path(str(path) + '.xmp').exists())
        self.assertEqual(gif_metadata.gif_frames_snapshot(path), before_frames)
        self.assertEqual(gif_metadata.gif_preservation_hash(path), before_stream)

        after = runtime.exif_read(path)
        self.assertEqual(after.get('XMP-exif:DateTimeOriginal'), '2021:07:15 14:22:33')
        self.assertEqual(after.get('XMP-photoshop:City'), 'Sofia')
        self.assertEqual(after.get('XMP-photoshop:Country'), 'Bulgaria')
        self.assertAlmostEqual(float(after.get('XMP-exif:GPSLatitude')), 42.6977, places=4)
        self.assertAlmostEqual(float(after.get('XMP-exif:GPSLongitude')), 23.3219, places=4)

    def test_corrupt_gif_stream_falls_back_to_sidecar_without_modifying_gif(self):
        path = self.drive / 'fallback.gif'
        _make_static_gif(path)
        before_sha = _sha256(path)

        with mock.patch.object(gif_metadata, 'gif_preservation_hash', side_effect=ValueError('Unsupported GIF block')):
            res = gif_metadata.apply_one(
                self._ctx('g2', path),
                'g2',
                {
                    'changes': json.dumps({'date': '2022-03-04', 'time': '09:10:11', 'city': 'Plovdiv'}),
                    'applied_values': None,
                },
            )
        self.assertEqual(res['metadataStorage'], 'sidecar')
        self.assertEqual(_sha256(path), before_sha)
        companion = Path(str(path) + '.xmp')
        self.assertTrue(companion.is_file())
        sidecar_meta = runtime.exif_read(companion)
        self.assertEqual(sidecar_meta.get('XMP-exif:DateTimeOriginal'), '2022:03:04 09:10:11')
        self.assertEqual(sidecar_meta.get('XMP-photoshop:City'), 'Plovdiv')

        # Updating again keeps using the .gif.xmp sidecar and leaves the GIF untouched.
        ctx = self._ctx('g2', path)
        ctx.LIBRARY['g2'].update({'date': '2022-03-04', 'time': '09:10:11', 'city': 'Plovdiv'})
        ctx.LIBRARY['g2']['baseline'].update({'date': '2022-03-04', 'time': '09:10:11', 'city': 'Plovdiv'})
        res2 = gif_metadata.apply_one(
            ctx,
            'g2',
            {
                'changes': json.dumps({'country': 'Bulgaria'}),
                'applied_values': json.dumps(ctx.LIBRARY['g2']['baseline']),
            },
        )
        self.assertEqual(res2['metadataStorage'], 'sidecar')
        self.assertEqual(_sha256(path), before_sha)
        sidecar_meta2 = runtime.exif_read(companion)
        self.assertEqual(sidecar_meta2.get('XMP-photoshop:City'), 'Plovdiv')
        self.assertEqual(sidecar_meta2.get('XMP-photoshop:Country'), 'Bulgaria')

    def test_failed_readback_rolls_back_gif_and_sidecar(self):
        path = self.drive / 'rollback.gif'
        _make_static_gif(path)
        before_sha = _sha256(path)
        ctx = self._ctx('g3', path)
        # Force read-back to return empty metadata after write so both embedded and sidecar fail & roll back.
        calls = {'n': 0}
        def fake_exif_read(target):
            calls['n'] += 1
            if calls['n'] == 1:
                return runtime.exif_read(target)
            return {}
        ctx.exif_read = fake_exif_read

        with self.assertRaises(ValueError):
            gif_metadata.apply_one(
                ctx,
                'g3',
                {'changes': json.dumps({'date': '2020-01-02', 'time': '03:04:05'}), 'applied_values': None},
            )
        self.assertEqual(_sha256(path), before_sha)
        self.assertFalse(Path(str(path) + '.xmp').exists())

    def test_end_to_end_project_workflow_writes_gif_and_updates_inventory(self):
        src = self.drive / 'sample.gif'
        _make_animated_gif(src)
        proj = project.Project.create(self.drive, self.root / 'project', 'GIF test')
        try:
            scan = scanner.Scanner(proj)
            scan.start()
            scan.thread.join(timeout=60)
            self.assertEqual(scan.status()['state'], 'completed')

            items = library.records(proj)
            self.assertEqual(len(items), 1)
            gif_item = items[0]
            self.assertTrue(gif_item['editing_supported'])
            self.assertEqual(gif_item['storage'], 'Embedded')

            library.save(
                proj,
                [{'id': gif_item['id'], 'version': gif_item['version'], 'changes': {'date': '2024-05-06', 'time': '10:20:30'}, 'reviewed': True}],
            )
            ops = operations.Operations(proj)
            preview = ops.preview([gif_item['id']])
            self.assertEqual(len(preview['plans']), 1)
            self.assertEqual(preview['plans'][0]['kind'], 'write')
            ops.start(preview['id'])
            ops.thread.join(timeout=60)
            job = ops.status()['job']
            self.assertEqual(job['state'], 'completed')
            self.assertEqual(job['written'], 1)
            self.assertEqual(job['failed'], [])

            updated = library.records(proj)[0]
            self.assertEqual(updated['baseline']['date'], '2024-05-06')
            self.assertEqual(updated['baseline']['time'], '10:20:30')
            self.assertEqual(updated['changes'], {})
        finally:
            proj.close()
