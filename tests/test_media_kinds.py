"""Media type filter categories: photos, videos, GIFs/animations and other formats."""
import unittest

from photoreview import library


def item(rel, media_type='photo', frames=1):
    values = dict(date='2020-01-01', time='', city='', country='', latitude='', longitude='', note='')
    return dict(rel=rel, media_type=media_type, frames=frames, values=values)


class MediaKindTests(unittest.TestCase):
    def test_categories(self):
        cases = {'a.jpg': 'photo', 'b.PNG': 'photo', 'c.tif': 'photo', 'd.gif': 'animation',
                 'f.dng': 'other', 'g.heic': 'other', 'h.mpo': 'other', 'i.bmp': 'other'}
        for rel, kind in cases.items():
            self.assertEqual(library.media_kind(item(rel)), kind, rel)
        self.assertEqual(library.media_kind(item('e.webp', frames=12)), 'animation')
        self.assertEqual(library.media_kind(item('m.mp4', 'video')), 'video')
        self.assertEqual(library.media_kind(item('n.mpo', frames=2)), 'other')

    def test_filter_uses_categories_and_rejects_unknown_values(self):
        photos = [item('a.jpg'), item('d.gif'), item('m.mov', 'video'), item('f.cr2')]
        for kind, expected in (('photo', 'a.jpg'), ('animation', 'd.gif'), ('video', 'm.mov'), ('other', 'f.cr2')):
            self.assertEqual([p['rel'] for p in photos if library.matches(p, {'queue': 'all', 'media': kind})], [expected])
        self.assertEqual(len([p for p in photos if library.matches(p, {'queue': 'all', 'media': ''})]), 4)
        with self.assertRaises(ValueError):
            library.matches(photos[0], {'queue': 'all', 'media': 'audio'})


if __name__ == '__main__':
    unittest.main()
