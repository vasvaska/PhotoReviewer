"""Preservation tests for ExifIFD:OtherImageStart and ExtendedXMP writes."""
import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest

from PIL import Image

from photoreview import runtime
from photoreview.preservation import image_writer, video_support


def _make_exif_app1(other_start_offset_from_tiff, other_length):
    # Minimal TIFF (II*) with IFD0 -> ExifIFD (0x8769) -> OtherImageStart (0x0201), OtherImageLength (0x0202)
    entry = lambda tag, kind, count, val: struct.pack('<HHII', tag, kind, count, val)
    ifd0_off = 8
    exif_ifd_off = ifd0_off + 2 + 12 * 1 + 4
    tiff = bytearray(b'II*\x00' + struct.pack('<I', ifd0_off))
    tiff += struct.pack('<H', 1) + entry(0x8769, 4, 1, exif_ifd_off) + struct.pack('<I', 0)
    tiff += struct.pack('<H', 2)
    tiff += entry(0x0201, 4, 1, other_start_offset_from_tiff)
    tiff += entry(0x0202, 4, 1, other_length)
    tiff += struct.pack('<I', 0)
    payload = b'Exif\x00\x00' + bytes(tiff)
    return b'\xff\xe1' + struct.pack('>H', len(payload) + 2) + payload


class OtherImageAndExtendedXMPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent / 'test-work')
        self.root = Path(self.temp.name)
        self.drive = self.root / 'drive'
        self.app = self.root / 'app'
        self.rec = self.root / 'rec'
        self.drive.mkdir(); self.app.mkdir(); self.rec.mkdir()
        buf = io.BytesIO()
        Image.new('RGB', (32, 24), '#2d4a3a').save(buf, format='JPEG')
        self.jpeg = buf.getvalue()
        image_writer.DRIVE = self.drive
        image_writer.APP = self.app
        image_writer.RECOVERY = self.rec
        image_writer.video_support = video_support
        image_writer.now = lambda: '2026-12-08T00:00:00Z'
        image_writer.file_context = lambda: None

    def tearDown(self):
        self.temp.cleanup()

    def _apply(self, ident, path, changes):
        image_writer.LIBRARY = {
            ident: {
                'id': ident, 'path': str(path), 'kind': 'photo',
                'date': '', 'time': '', 'city': '', 'country': '',
                'latitude': '', 'longitude': '',
                'baseline': {'date': '', 'time': '', 'city': '', 'country': '', 'latitude': '', 'longitude': ''},
                'error': '',
            }
        }
        return image_writer.apply_one(ident, {'changes': json.dumps(changes), 'applied_values': None})

    def test_zero_length_other_image_start_relocates_safely(self):
        # OtherImageStart points to end of APP1 (tiff length) with OtherImageLength == 0.
        sample = _make_exif_app1(0, 0)
        tiff_len = len(sample) - 10
        app1 = _make_exif_app1(tiff_len, 0)
        path = self.drive / 'zero_other.jpg'
        path.write_bytes(self.jpeg[:2] + app1 + self.jpeg[2:])
        before_pixels = image_writer.pixel_hash(path)

        res = self._apply('z1', path, {'date': '2013-05-18', 'time': '09:34:33'})
        self.assertTrue(res['changed'])
        after = runtime.exif_read(path)
        self.assertEqual(after.get('ExifIFD:DateTimeOriginal'), '2013:05:18 09:34:33')
        self.assertEqual(after.get('ExifIFD:OtherImageLength'), 0)
        self.assertEqual(image_writer.pixel_hash(path), before_pixels)

    def test_malformed_out_of_exif_other_image_is_repaired_and_scan_preserved(self):
        sample = _make_exif_app1(0, 0)
        tiff_len = len(sample) - 10
        app1 = _make_exif_app1(tiff_len, 1962)
        path = self.drive / 'malformed_other.jpg'
        path.write_bytes(self.jpeg[:2] + app1 + self.jpeg[2:])
        before_scan = image_writer.jpeg_scan_hash(path)
        before_pixels = image_writer.pixel_hash(path)

        res = self._apply('m1', path, {'date': '2013-08-30', 'time': '22:09:37', 'city': 'Sofia', 'country': 'Bulgaria'})
        self.assertTrue(res['changed'])
        after = runtime.exif_read(path)
        self.assertEqual(after.get('ExifIFD:DateTimeOriginal'), '2013:08:30 22:09:37')
        self.assertEqual(after.get('XMP-photoshop:City'), 'Sofia')
        self.assertEqual(after.get('ExifIFD:OtherImageLength'), 0)
        self.assertEqual(image_writer.jpeg_scan_hash(path), before_scan)
        self.assertEqual(image_writer.pixel_hash(path), before_pixels)

    def test_malformed_other_image_repair_rejects_real_jpeg_signature(self):
        sample = _make_exif_app1(0, 0)
        tiff_len = len(sample) - 10
        app1 = _make_exif_app1(tiff_len, 500)
        path = self.drive / 'real_jpeg_at_start.jpg'
        # Put a JPEG SOI right at app1_end (offset 2 + len(app1) == 12 + tiff_len).
        path.write_bytes(self.jpeg[:2] + app1 + b'\xff\xd8\xff\xe0' + self.jpeg[2:])
        self.assertIsNone(image_writer.malformed_other_image_repair(path, 12 + tiff_len, 500))

    def test_extended_xmp_digest_change_is_allowed_when_writing_gps(self):
        ext_body = (
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description rdf:about="" xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/" photoshop:Credit="Test Credit"/>'
            b'</rdf:RDF></x:xmpmeta>'
        )
        guid = hashlib.md5(ext_body).hexdigest().upper().encode('ascii')
        main_xmp = (
            b'http://ns.adobe.com/xap/1.0/\x00'
            b'<x:xmpmeta xmlns:x="adobe:ns:meta/">'
            b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            b'<rdf:Description rdf:about="" xmlns:xmpNote="http://ns.adobe.com/xmp/note/" xmpNote:HasExtendedXMP="' + guid + b'"/>'
            b'</rdf:RDF></x:xmpmeta>'
        )
        ext_seg = (
            b'http://ns.adobe.com/xmp/extension/\x00'
            + guid
            + struct.pack('>II', len(ext_body), 0)
            + ext_body
        )
        seg1 = b'\xff\xe1' + struct.pack('>H', len(main_xmp) + 2) + main_xmp
        seg2 = b'\xff\xe1' + struct.pack('>H', len(ext_seg) + 2) + ext_seg
        path = self.drive / 'extended_xmp.jpg'
        path.write_bytes(self.jpeg[:2] + seg1 + seg2 + self.jpeg[2:])

        res = self._apply('x1', path, {'latitude': '35.91039072', 'longitude': '14.50324327'})
        self.assertTrue(res['changed'])
        after = runtime.exif_read(path)
        self.assertEqual(after.get('XMP-photoshop:Credit'), 'Test Credit')
        self.assertAlmostEqual(float(after.get('GPS:GPSLatitude')), 35.91039072, places=5)
