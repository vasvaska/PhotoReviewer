"""On-demand address search, isolated from library locks and media operations."""
import json
import math
import os
from pathlib import Path
import threading
import time
from urllib.error import URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from .project import atomic_json

DEFAULT_ENDPOINT = 'https://photon.komoot.io/api/'

class PlaceSearch:
    def __init__(self, state_folder):
        self.path = Path(state_folder) / 'place-search-cache.json'
        self.lock = threading.Lock()
        self.last_request = 0
        try:
            cache = json.loads(self.path.read_text(encoding='utf8'))
            self.cache = cache if isinstance(cache, dict) else {}
        except (OSError, ValueError):
            self.cache = {}

    def search(self, query, language='en', offline=False):
        if not isinstance(query, str) or not 2 <= len(query.strip()) <= 250:
            raise ValueError('Enter a place or address (2–250 characters)')
        query = ' '.join(query.split())
        language = language if language in ('en', 'de', 'fr') else 'en'
        endpoint = os.environ.get('PHOTO_REVIEW_GEOCODER_URL', DEFAULT_ENDPOINT)
        parsed = urlsplit(endpoint)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.query or parsed.fragment or parsed.username:
            raise ValueError('Online place search requires an HTTPS service URL')
        key = json.dumps([endpoint, language, query.casefold()])
        if not self.lock.acquire(timeout=9):
            return dict(places=[], error='Place search is busy. Try again.')
        try:
            cached = self.cache.get(key, {})
            if time.time() - cached.get('time', 0) < 30 * 86400:
                return dict(places=cached['places'], cached=True)
            if offline:
                return dict(places=cached.get('places', []), cached=bool(cached), error='Offline results' if cached else 'Offline. Search a saved place, city, or coordinates.')
            wait = 1 - (time.monotonic() - self.last_request)
            if wait > 0:
                time.sleep(wait)
            self.last_request = time.monotonic()
            request = Request(endpoint + '?' + urlencode(dict(q=query, limit=8, lang=language)),
                              headers={'User-Agent': 'PhotoReview/1.0 (desktop photo metadata editor)',
                                       'Accept': 'application/json'})
            try:
                with urlopen(request, timeout=8) as response:
                    raw = response.read(1024 * 1024 + 1)
                    if len(raw) > 1024 * 1024:
                        raise ValueError('Place search response too large')
                    data = json.loads(raw)
                places = normalize(data)
            except (OSError, URLError, ValueError, TypeError, KeyError):
                return dict(places=cached.get('places', []), cached=bool(cached),
                            error='Online search unavailable. Saved and offline places are still available.')
            self.cache[key] = dict(time=time.time(), places=places)
            self.cache = dict(sorted(self.cache.items(), key=lambda item: item[1].get('time', 0), reverse=True)[:256])
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                atomic_json(self.path, self.cache)
            except OSError:
                pass  # Search still works when the portable folder is read-only.
            return dict(places=places, cached=False)
        finally:
            self.lock.release()

def normalize(data):
    if not isinstance(data, dict) or not isinstance(data.get('features'), list):
        raise ValueError('Invalid place search response')
    places = []
    for feature in data['features'][:20]:
        try:
            longitude, latitude = map(float, feature['geometry']['coordinates'][:2])
            if not math.isfinite(latitude + longitude) or abs(latitude) > 90 or abs(longitude) > 180:
                continue
            props = feature['properties']
            street = ' '.join(str(props[k]) for k in ('street', 'housenumber') if props.get(k))
            parts = [props.get('name'), street, props.get('postcode'), props.get('city') or props.get('town') or props.get('village'), props.get('state'), props.get('country')]
            labels = []
            for part in parts:
                if part and str(part).casefold() not in [p.casefold() for p in labels]:
                    labels.append(str(part))
            if not labels:
                continue
            zoom = {'country': 5, 'state': 7, 'city': 11, 'town': 13, 'village': 14, 'street': 16, 'house': 18}.get(props.get('osm_value'), 16)
            places.append(dict(name=', '.join(labels), latitude=latitude, longitude=longitude, zoom=zoom, source='online'))
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            continue
    return places[:8]


