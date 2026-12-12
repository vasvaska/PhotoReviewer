"""Cancellable local analysis. Findings never change source files or reviews."""
from collections import defaultdict
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import re
import threading
import unicodedata
import uuid

from PIL import Image, ImageOps

from . import runtime
from .library import baseline, records
from .project import digest_file, now
from .duplicate_rules import DuplicateSets, compile_rules, read_rules


def date_candidates(text):
    values = []
    # Explicit four-digit years, with or without separators, optionally a clock.
    expressions = [r'(?<!\d)(\d{4})[-_. ]?(\d{2})[-_. ]?(\d{2})(?:[T_ -](\d{2})[.:_-]?(\d{2})[.:_-]?(\d{2}))?(?!\d)']
    for pattern in expressions:
        for match in re.finditer(pattern, text):
            year, month, day, *clock = match.groups()
            try:
                value = datetime(int(year), int(month), int(day), *([int(v) for v in clock] if all(clock) else []))
                fields = {'date': value.date().isoformat()}
                if all(clock):
                    fields['time'] = value.time().isoformat()
                values.append(fields)
            except ValueError:
                pass
    for match in re.finditer(r'(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{4})(?!\d)', text):
        a, b, year = map(int, match.groups())
        for day, month in {(a, b), (b, a)}:
            try:
                values.append({'date': datetime(year, month, day).date().isoformat()})
            except ValueError:
                pass
    for match in re.finditer(r'(?<!\d)(\d{2})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?!\d)', text):
        year, month, day, hour, minute, second = map(int, match.groups())
        for century in (1900, 2000):
            try:
                value = datetime(century + year, month, day, hour, minute, second)
                values.append({'date': value.date().isoformat(), 'time': value.time().isoformat()})
            except ValueError:
                pass
    return list({json.dumps(v, sort_keys=True): v for v in values}.values())


def normalize(text):
    return ' '.join(re.sub(r'[^\w]+', ' ', ''.join(c for c in unicodedata.normalize('NFKD', text).casefold() if not unicodedata.combining(c))).split())


def places():
    path = Path(__file__).parent / 'web/vendor/natural-earth/ne_50m_populated_places_simple.geojson'
    values = []
    for feature in json.loads(path.read_text(encoding='utf8'))['features']:
        p = feature['properties']
        aliases = {str(p.get(k) or '') for k in ('name', 'nameascii', 'namealt', 'name_en')}
        values.append(dict(name=p['name'], country=p.get('adm0name', ''), latitude=p['latitude'], longitude=p['longitude'],
                           aliases=[normalize(v) for v in aliases if len(v) >= 3]))
    return values


def distance(a, b):
    lat = math.radians((a[0] + b[0]) / 2)
    return 111.2 * math.hypot(a[0] - b[0], (a[1] - b[1]) * math.cos(lat))


def features(path):
    with Image.open(path) as image:
        count = getattr(image, 'n_frames', 1)
        digest = hashlib.sha256()
        for frame in range(count):
            image.seek(frame)
            oriented = ImageOps.exif_transpose(image).convert('RGBA')
            digest.update(repr((oriented.size, image.info.get('duration'), image.info.get('loop'))).encode())
            digest.update(oriented.tobytes()); digest.update(image.info.get('icc_profile', b''))
        image.seek(0)
        thumb = ImageOps.exif_transpose(image).convert('RGB')
        width, height = thumb.size
        gray = thumb.convert('L').resize((9, 8))
        pixels = list(gray.getdata())
        dhash = sum(int(pixels[y * 9 + x] > pixels[y * 9 + x + 1]) << (y * 8 + x) for y in range(8) for x in range(8))
        return dict(pixel=digest.hexdigest(), dhash=dhash, aspect=width / max(1, height),
                    vector=list(thumb.resize((8, 8)).tobytes()), frames=count)


class HashTree:
    def __init__(self):
        self.root = None

    def add(self, value, ident):
        if self.root is None:
            self.root = [value, [ident], {}]
            return
        node = self.root
        while True:
            dist = (value ^ node[0]).bit_count()
            if not dist:
                node[1].append(ident); return
            if dist not in node[2]:
                node[2][dist] = [value, [ident], {}]; return
            node = node[2][dist]

    def find(self, value, radius=4):
        result, pending = [], [self.root] if self.root else []
        while pending:
            node = pending.pop()
            dist = (value ^ node[0]).bit_count()
            if dist <= radius:
                result.extend(node[1])
            pending.extend(child for d, child in node[2].items() if dist - radius <= d <= dist + radius)
        return result


class Analyzer:
    def __init__(self, project, scanner):
        self.project, self.scanner = project, scanner
        self.thread = None
        self.stop = threading.Event()
        self.job_id = None

    @property
    def active(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        self.stop.clear()
        self.job_id = uuid.uuid4().hex
        with self.project.connect() as db:
            db.execute("INSERT INTO jobs(id,kind,state,started,updated,summary) VALUES (?,'analysis','running',?,?,?)",
                       (self.job_id, now(), now(), json.dumps({'stage': 'Inventory', 'total': 0})))
        self.scanner.start()
        self.thread = threading.Thread(target=self._run, name='library-analysis', daemon=False)
        self.thread.start()
        return self.job_id

    def cancel(self):
        self.stop.set(); self.scanner.cancel()

    def status(self):
        if not self.job_id:
            return None
        with self.project.connect() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (self.job_id,)).fetchone()
        result = dict(row); result['summary'] = json.loads(result['summary'] or '{}')
        if result['summary'].get('stage') == 'Inventory' and self.scanner.active:
            scan = self.scanner.status()
            result['processed'] = scan['processed']; result['current_path'] = scan['current_path']
        return result

    def progress(self, stage, count, total, path=''):
        if self.stop.is_set():
            raise InterruptedError('Analysis cancelled')
        with self.project.connect() as db:
            db.execute('UPDATE jobs SET processed=?,current_path=?,summary=?,updated=? WHERE id=?',
                       (count, path, json.dumps({'stage': stage, 'total': total}), now(), self.job_id))

    def ocr(self, photo, path):
        if not runtime.executable('tesseract', required=False):
            raise ValueError('Tesseract is missing; extract the complete application ZIP')
        crops = self.project.folder / 'evidence' / photo['id']
        crops.mkdir(exist_ok=True)
        result = []
        with Image.open(path) as original:
            image = ImageOps.exif_transpose(original).convert('RGB')
            width, height = image.size
            for index, (x, y) in enumerate([(0, 0), (.55, 0), (0, .8), (.55, .8)]):
                if self.stop.is_set():
                    raise InterruptedError('Analysis cancelled')
                crop = image.crop((int(x * width), int(y * height), int(min(1, x + .45) * width), int(min(1, y + .2) * height)))
                crop.thumbnail((1400, 400))
                destination = crops / (str(index) + '.png'); crop.save(destination)
                tess = runtime.executable('tesseract')
                proc = runtime.run([tess, str(destination), 'stdout', '--tessdata-dir', str(Path(tess).parent / 'tessdata'), '--psm', '11', '-l', 'eng'], capture_output=True, timeout=30)
                if proc.returncode:
                    raise ValueError(proc.stderr.decode('utf8', errors='replace')[-400:])
                text = proc.stdout.decode('utf8', errors='replace').strip()
                for candidate in date_candidates(text):
                    result.append(dict(source='Date stamp', values=candidate, text=text, crop=f'{photo["id"]}/{index}.png'))
        return result

    def _run(self):
        try:
            self.scanner.thread.join()
            if self.scanner.status()['state'] != 'completed':
                raise InterruptedError('Inventory cancelled') if self.stop.is_set() else ValueError(self.scanner.status()['error'])
            photos = [p for p in records(self.project) if p['state'] == 'present' and not p['removed']]
            with self.project.connect() as db:
                cache = {r['photo_id']: dict(r) for r in db.execute('SELECT * FROM analysis')}
            findings = {}
            for index, photo in enumerate(photos):
                self.progress('Dates and locations', index, len(photos), photo['rel'])
                old = cache.get(photo['id'])
                if old and old['sha256'] == photo['sha256'] and json.loads(old['data']).get('complete'):
                    findings[photo['id']] = json.loads(old['data']); continue
                path = self.project.photo_path(photo)
                candidates = []
                for values in date_candidates(Path(photo['rel']).stem):
                    candidates.append(dict(source='Filename', values=values, text=photo['name']))
                for values in date_candidates(photo['folder']):
                    # Folder dates are weaker evidence and never supply a clock.
                    candidates.append(dict(source='Folder', values={'date': values['date']}, text=photo['folder']))
                data = {'candidates': candidates}
                if photo['media_type'] == 'photo' and not photo['error']:
                    try:
                        data['feature'] = features(path)
                    except Exception as exc:
                        data['feature_error'] = str(exc)
                unambiguous_filename = len({c['values']['date'] for c in candidates if c['source'] == 'Filename'}) == 1
                if not photo['baseline']['date'] and not unambiguous_filename and photo['media_type'] == 'photo' and not photo['error']:
                    self.progress('Date stamps', index, len(photos), photo['rel'])
                    data['candidates'].extend(self.ocr(photo, path))
                data['complete'] = True
                findings[photo['id']] = data
                with self.project.connect() as db:
                    db.execute('INSERT OR REPLACE INTO analysis VALUES (?,?,?)', (photo['id'], photo['sha256'], json.dumps(data)))
            self.progress('Duplicates', 0, len(photos))
            groups = self.group(photos, findings)
            self.progress('Locations', 0, len(photos))
            local_places = places()
            with self.project.connect() as db:
                setting = db.execute("SELECT value FROM settings WHERE key='places'").fetchone()
            saved = json.loads(setting[0]) if setting else []
            for index, photo in enumerate(photos):
                self.progress('Locations', index, len(photos), photo['rel'])
                data = findings[photo['id']]
                # Refresh derived evidence on every run; retain OCR and feature caches.
                data['candidates'] = [c for c in data['candidates'] if c['source'] not in ('Place name', 'GPS', 'Duplicate', 'Nearby media')]
                folder = ' ' + normalize(photo['folder']) + ' '
                for place in local_places + [dict(p, aliases=[normalize(p['name'])]) for p in saved]:
                    if any(' ' + alias + ' ' in folder for alias in place['aliases']):
                        data['candidates'].append(dict(source='Place name', values={'city': place['name'], 'country': place.get('country', '')}, text=photo['folder']))
                b = photo['baseline']
                if b['latitude'] and b['longitude'] and not b['city']:
                    coord = float(b['latitude']), float(b['longitude'])
                    nearest = min(local_places, key=lambda p: distance(coord, (p['latitude'], p['longitude'])))
                    km = distance(coord, (nearest['latitude'], nearest['longitude']))
                    if km <= 50:
                        data['candidates'].append(dict(source='GPS', values={'city': nearest['name'], 'country': nearest['country']}, text=f'{km:.1f} km from {nearest["name"]}'))
            by_id = {p['id']: p for p in photos}
            for group in groups:
                if group['kind'] == 'Similar photos':
                    continue
                for ident in group['ids']:
                    for other in group['ids']:
                        if other == ident:
                            continue
                        p = by_id[other]
                        candidates = [dict(source='Duplicate', source_id=other, values={k: v for k, v in p['baseline'].items() if v}, text=p['rel'])]
                        candidates += [dict(c, source='Duplicate', source_id=other, text=p['rel'] + ': ' + c.get('text', '')) for c in findings[other]['candidates'] if c['source'] in ('Filename', 'Date stamp')]
                        findings[ident]['candidates'].extend(c for c in candidates if c['values'])
            # Nearby evidence needs agreeing dated anchors in the same folder.
            folders = defaultdict(list)
            for p in photos:
                b = p['baseline']
                if b['date'] and b['time']:
                    folders[p['folder']].append(p)
            for members in folders.values():
                members.sort(key=lambda p: (p['baseline']['date'], p['baseline']['time']))
                for i in range(1, len(members) - 1):
                    left, p, right = members[i-1:i+2]
                    a, b, c = left['baseline'], p['baseline'], right['baseline']
                    stamp = lambda v: datetime.fromisoformat(v['date'] + 'T' + v['time'])
                    if not b['city'] and a['city'] and (a['city'], a['country']) == (c['city'], c['country']) and (stamp(c) - stamp(a)).total_seconds() <= 1800:
                        findings[p['id']]['candidates'].append(dict(source='Nearby media', values={'city': a['city'], 'country': a['country']}, text=left['rel'] + ' / ' + right['rel']))
            with self.project.lock, self.project.connect() as db:
                self.progress_check()
                db.execute('DELETE FROM duplicate_groups')
                for group in groups:
                    db.execute('INSERT INTO duplicate_groups VALUES (?,?)', (group['id'], json.dumps(group)))
                # Stale decisions must not silently remove new group members.
                valid = {g['id']: g['signature'] for g in groups}
                for row in db.execute('SELECT * FROM duplicate_decisions').fetchall():
                    if valid.get(row[0]) != json.loads(row[1])['signature']:
                        db.execute('DELETE FROM duplicate_decisions WHERE group_id=?', (row[0],))
                for photo in photos:
                    data = findings[photo['id']]
                    data['candidates'] = list({json.dumps(c['values'], sort_keys=True) + c['source']: c for c in data['candidates']}.values())
                    base = photo['baseline']
                    data['conflict'] = any(len({c['values'][field] for c in data['candidates'] if c['values'].get(field)} | ({base[field]} if base[field] else set())) > 1 for field in base)
                    db.execute('INSERT OR REPLACE INTO analysis VALUES (?,?,?)', (photo['id'], photo['sha256'], json.dumps(data)))
                db.execute('DELETE FROM previews')
                db.execute("UPDATE jobs SET state='completed',current_path='',processed=?,summary=?,updated=? WHERE id=?", (len(photos), json.dumps({'stage': 'Complete', 'total': len(photos), 'groups': len(groups)}), now(), self.job_id))
        except Exception as exc:
            with self.project.connect() as db:
                db.execute('UPDATE jobs SET state=?,error=?,updated=? WHERE id=?', ('cancelled' if isinstance(exc, InterruptedError) else 'failed', str(exc), now(), self.job_id))

    def progress_check(self):
        if self.stop.is_set():
            raise InterruptedError('Analysis cancelled')

    def group(self, photos, findings, progress=True, exclusions=None):
        if exclusions is None:
            with self.project.connect() as db:exclusions=read_rules(db)
        sets=DuplicateSets([p['id'] for p in photos],compile_rules(exclusions))
        root,join=sets.root,sets.join
        byte, pixel = {}, {}
        tree = HashTree()
        for index, photo in enumerate(photos):
            if progress:self.progress('Duplicates', index, len(photos), photo['rel'])
            ident = photo['id']; sha = photo['sha256']
            if sha in byte:
                join(ident, byte[sha])
            byte[sha] = ident
            feature = findings[ident].get('feature')
            if not feature:
                continue
            if feature['pixel'] in pixel:
                join(ident, pixel[feature['pixel']])
            pixel[feature['pixel']] = ident
            for other in tree.find(feature['dhash']):
                if not sets.compatible(ident,other):continue
                other_feature = findings[other]['feature']
                if feature['frames'] == other_feature['frames'] == 1 and abs(feature['aspect'] / other_feature['aspect'] - 1) < .02 and sum(abs(a-b) for a,b in zip(feature['vector'], other_feature['vector'])) / 192 < 10:
                    join(ident, other)
            tree.add(feature['dhash'], ident)
        groups = defaultdict(list)
        for photo in photos:
            groups[root(photo['id'])].append(photo)
        result = []
        for members in groups.values():
            if len(members) < 2:
                continue
            ids = sorted(p['id'] for p in members)
            signature = hashlib.sha256('|'.join(sorted(p['id'] + p['sha256'] for p in members)).encode()).hexdigest()
            pixel_hashes = {findings[p['id']].get('feature', {}).get('pixel', p['id']) for p in members}
            kind = 'Exact copies' if len({p['sha256'] for p in members}) == 1 else 'Identical photos' if len(pixel_hashes) == 1 else 'Similar photos'
            keeper = max(members, key=lambda p: (not bool(p['error']), (p['width'] or 0) * (p['height'] or 0), sum(bool(v) for v in p['baseline'].values()), p['size'], p['rel']))['id']
            result.append(dict(id=hashlib.sha256('|'.join(ids).encode()).hexdigest()[:20], ids=ids, signature=signature, kind=kind, keeper=keeper))
        return result
