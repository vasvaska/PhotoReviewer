"""Online place lookup, durable caching, and responsive loopback delivery."""
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from photoreview.application import Application
from photoreview.http_api import make_server
from photoreview.place_search import PlaceSearch, normalize

FEATURE = dict(type='Feature', geometry=dict(type='Point', coordinates=[16.373, 48.208]),
               properties=dict(name='Stephansdom', street='Stephansplatz', housenumber='3',
                               postcode='1010', city='Wien', country='Austria', osm_value='house'))


class PlaceSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work')
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_normalize_address_and_skip_invalid_coordinates(self):
        result = normalize(dict(features=[FEATURE, dict(geometry=dict(coordinates=[0, 200]), properties={}), {}]))
        self.assertEqual(len(result), 1)
        self.assertIn('Stephansplatz 3', result[0]['name'])
        self.assertEqual((result[0]['latitude'], result[0]['longitude'], result[0]['zoom']), (48.208, 16.373, 18))

    def test_unicode_request_and_cache_survive_restart(self):
        service = PlaceSearch(self.root)
        with patch('photoreview.place_search.urlopen', return_value=io.BytesIO(json.dumps(dict(features=[FEATURE])).encode())) as remote:
            result = service.search('  Stephansdom   Wien ', 'de')
            request = remote.call_args.args[0]
            self.assertIn('PhotoReview', request.get_header('User-agent'))
            self.assertEqual(parse_qs(urlsplit(request.full_url).query)['q'], ['Stephansdom Wien'])
            self.assertEqual(parse_qs(urlsplit(request.full_url).query)['lang'], ['de'])
        with patch('photoreview.place_search.urlopen', side_effect=AssertionError('cache missed')):
            cached = PlaceSearch(self.root).search('stephansdom wien', 'de')
        self.assertTrue(cached['cached']); self.assertEqual(cached['places'], result['places'])

    def test_offline_response_and_stale_cache_remain_useful(self):
        service = PlaceSearch(self.root)
        with patch('photoreview.place_search.urlopen', side_effect=OSError('offline')):
            result = service.search('Unknown street')
        self.assertFalse(result['places']); self.assertIn('unavailable', result['error'])
        with patch('photoreview.place_search.urlopen', return_value=io.BytesIO(json.dumps(dict(features=[FEATURE])).encode())), patch('photoreview.place_search.time.sleep'):
            service.search('Vienna')
        for cached in service.cache.values():cached['time'] = 0
        with patch('photoreview.place_search.urlopen', side_effect=OSError('offline')), patch('photoreview.place_search.time.sleep'):
            stale = service.search('Vienna')
        self.assertEqual(len(stale['places']), 1); self.assertIn('error', stale)

    def test_explicit_offline_search_reads_cached_results_without_network(self):
        service=PlaceSearch(self.root)
        with patch('photoreview.place_search.urlopen', return_value=io.BytesIO(json.dumps(dict(features=[FEATURE])).encode())):
            service.search('Vienna')
        for cached in service.cache.values():cached['time']=0
        with patch('photoreview.place_search.urlopen', side_effect=AssertionError('offline lookup must not contact provider')):
            result=service.search('Vienna',offline=True)
        self.assertEqual(len(result['places']),1);self.assertTrue(result['cached'])

    def test_invalid_search_never_contacts_provider(self):
        with patch('photoreview.place_search.urlopen', side_effect=AssertionError('unexpected network')):
            for query in ('', 'x', None, 'a'*251):
                with self.assertRaises(ValueError):PlaceSearch(self.root).search(query)

    def test_slow_search_does_not_hold_application_lock_or_require_idle(self):
        source = self.root/'media';source.mkdir()
        app = Application(self.root/'state', self.root/'app')
        project = app.create(source, self.root/'project', 'Search test')
        server = make_server(app);thread = threading.Thread(target=server.serve_forever, daemon=True);thread.start()
        base = 'http://127.0.0.1:'+str(server.server_port)+'/'
        token = json.load(urlopen(base+'api/state'))['token']
        started = threading.Event();release = threading.Event();responses=[]
        def slow(*args):
            started.set();release.wait(5);return dict(places=[])
        def request_search():
            body=json.dumps(dict(project_id=project['id'], query='Vienna')).encode()
            responses.append(json.load(urlopen(Request(base+'api/places/search',data=body,headers={'Content-Type':'application/json','X-PhotoReview-Token':token}))))
        try:
            with patch.object(app.place_search, 'search', side_effect=slow), patch.object(app, 'require_idle', side_effect=AssertionError('search must work during writes')):
                worker=threading.Thread(target=request_search);worker.start();self.assertTrue(started.wait(3))
                before=time.monotonic();state=json.load(urlopen(base+'api/state',timeout=1));elapsed=time.monotonic()-before
                self.assertEqual(state['project']['id'], project['id']);self.assertLess(elapsed, .8)
                release.set();worker.join(5);self.assertEqual(responses, [dict(places=[])])
            with self.assertRaises(HTTPError) as invalid:
                urlopen(Request(base+'api/places/search',data=b'{}',headers={'Content-Type':'application/json'}))
            self.assertEqual(invalid.exception.code,403)
        finally:
            release.set();server.shutdown();server.server_close();thread.join(5);app.close()
