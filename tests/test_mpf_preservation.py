"""Malformed MPF references must survive metadata resizing without weaker hashes."""
import io
from pathlib import Path
import struct
import tempfile
import unittest

from PIL import Image

from photoreview import runtime
from photoreview.preservation import image_writer


class MalformedMPFTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work')
        self.root=Path(self.temp.name)
        stream=io.BytesIO();Image.new('RGB',(40,30),'#43624c').save(stream,format='JPEG')
        self.jpeg=stream.getvalue()
        # Standard MP index with an intentionally absent second image. Keep
        # the raw table identical while resizing editable XMP after its header.
        entry=lambda tag,kind,count,value:struct.pack('<HHI',tag,kind,count)+value
        table=b'II\x2a\x00'+struct.pack('<I',8)+struct.pack('<H',3)
        table+=entry(0xb000,7,4,b'0100')
        table+=entry(0xb001,4,1,struct.pack('<I',2))
        table+=entry(0xb002,7,32,struct.pack('<I',50))+struct.pack('<I',0)
        table+=struct.pack('<IIIHH',0x20030000,len(self.jpeg),0,2,0)
        table+=struct.pack('<IIIHH',0x08010002,734757,10_000_000,0,0)
        self.mpf=b'\xff\xe2'+struct.pack('>H',len(table)+6)+b'MPF\0'+table

    def tearDown(self):
        self.temp.cleanup()

    def image(self,name,padding):
        xmp=b'http://ns.adobe.com/xap/1.0/\0'+b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about=""/></rdf:RDF></x:xmpmeta>'+b' '*padding
        segment=b'\xff\xe1'+struct.pack('>H',len(xmp)+2)+xmp
        path=self.root/name;path.write_bytes(self.jpeg[:2]+self.mpf+segment+self.jpeg[2:])
        return path

    def test_editable_metadata_resizing_does_not_change_malformed_mpf_snapshot(self):
        first=self.image('before.jpg',0);second=self.image('after.jpg',4096)
        before=runtime.exif_read(first);after=runtime.exif_read(second)
        self.assertGreater(before['MPImage2:MPImageStart']+before['MPImage2:MPImageLength'],first.stat().st_size)
        self.assertNotEqual(before['MPImage2:MPImageStart']-first.stat().st_size,after['MPImage2:MPImageStart']-second.stat().st_size)
        self.assertEqual(image_writer.pixel_hash(first),image_writer.pixel_hash(second))
        self.assertEqual(image_writer.embedded_image_hashes(first,before),image_writer.embedded_image_hashes(second,after))

    def test_mpf_table_or_encoded_image_changes_are_still_detected(self):
        original=self.image('original.jpg',0);metadata=runtime.exif_read(original)
        snapshot=image_writer.embedded_image_hashes(original,metadata)
        for name,offset in [('table',2+4+4+50+16),('scan',len(original.read_bytes())-3)]:
            with self.subTest(part=name):
                data=bytearray(original.read_bytes());data[offset]^=1
                changed=self.root/(name+'.jpg');changed.write_bytes(data)
                self.assertNotEqual(image_writer.embedded_image_hashes(changed,metadata),snapshot)
