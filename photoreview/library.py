"""Project reviews, stable working scopes, and paginated map/grid queries."""
from collections import defaultdict
from datetime import date, time, datetime
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import sqlite3
import uuid
from contextlib import closing
from copy import deepcopy

from .project import atomic_json, now, EDITABLE_EXTENSIONS, VIDEO_EXTENSIONS
from .preservation import gps_metadata, video_support
from .duplicate_rules import read_rules, compile_rules, filter_evidence

FIELDS = ('date', 'time', 'city', 'country', 'latitude', 'longitude')
TABLES = '''
CREATE TABLE IF NOT EXISTS analysis(photo_id TEXT PRIMARY KEY REFERENCES photos(id), sha256 TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS edits(photo_id TEXT PRIMARY KEY REFERENCES photos(id), changes TEXT NOT NULL, version INTEGER NOT NULL, reviewed INTEGER NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS duplicate_groups(id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS duplicate_decisions(group_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS duplicate_rejections(id TEXT PRIMARY KEY, data TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS staged_removals(photo_id TEXT PRIMARY KEY REFERENCES photos(id), updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS removed(photo_id TEXT PRIMARY KEY REFERENCES photos(id), data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS previews(id TEXT PRIMARY KEY, data TEXT NOT NULL);
'''


def migrate(project, manifest):
    with project.connect() as db:
        meta = dict(db.execute('SELECT key,value FROM meta'))
        if meta.get('project_id') != manifest.get('project_id') or meta.get('schema_version') not in ('1', '2'):
            raise ValueError('Project manifest and database do not match')
        if meta['schema_version'] == '1':
            destination = project.folder / 'backups' / ('schema-1-' + uuid.uuid4().hex + '.sqlite3')
            destination.parent.mkdir(exist_ok=True)
            with closing(sqlite3.connect(destination)) as backup:
                db.backup(backup)
        db.executescript(TABLES)
        db.execute("UPDATE meta SET value='2' WHERE key='schema_version'")
    if manifest.get('schema_version') != 2:
        atomic_json(project.folder / 'project.json', {**manifest, 'schema_version': 2})


def baseline(photo):
    metadata = photo['metadata']
    day, clock = video_support._capture(metadata)
    if not day and metadata.get('capture_date_raw'):
        day, clock = video_support._capture({'ExifIFD:DateTimeOriginal': metadata['capture_date_raw']})
    # XMP coordinates are the explicit editable representation for videos.
    gps = dict(metadata)
    if photo['media_type'] == 'video' and all(k in metadata for k in ('XMP-exif:GPSLatitude', 'XMP-exif:GPSLongitude')):
        gps.update({'Composite:GPSLatitude': metadata['XMP-exif:GPSLatitude'], 'Composite:GPSLongitude': metadata['XMP-exif:GPSLongitude']})
    try:
        coords = gps_metadata.coordinates({'gps': gps})
    except (TypeError, ValueError):
        coords = dict.fromkeys(gps_metadata.FIELDS, '')
    return dict(date=day, time=clock,
                city=str(metadata.get('XMP-photoshop:City', metadata.get('IPTC:City', ''))),
                country=str(metadata.get('XMP-photoshop:Country', metadata.get('IPTC:Country-PrimaryLocationName', ''))), **coords)

def is_removed(data):
    state=data.get('state')
    return state in ('removed','external') or state in ('purged','deleting','delete_failed') and data.get('source_removed',True)

def _absent(root,relative,missing_parents=False):
    """Only acknowledge absence on an available, readable, non-linked drive."""
    from .project import is_link
    relative=Path(relative)
    if relative.is_absolute() or '..' in relative.parts or not root.is_dir() or is_link(root):return False
    current=root
    for index,part in enumerate(relative.parts):
        parent=current;current=current/part
        try:
            if is_link(current):return False
        except FileNotFoundError:
            if index!=len(relative.parts)-1 and not missing_parents:return False
            try:
                with __import__('os').scandir(parent) as entries:next(entries,None)
            except OSError:return False
            return True
        except OSError:return False
    return False

def reconcile_external(project,ids=None):
    """Settle explicitly removed files whose source and recovery copies are gone."""
    changed=[]
    with project.lock,project.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        marked={r[0] for r in db.execute('SELECT photo_id FROM staged_removals')}
        for (raw,) in db.execute('SELECT data FROM duplicate_decisions'):marked.update(json.loads(raw).get('remove',[]))
        recovery={r[0]:json.loads(r[1]) for r in db.execute('SELECT * FROM removed')}
        targets=marked|{i for i,r in recovery.items() if r['state'] in ('removed','restoring','moving','copied')}
        if ids is not None:targets.intersection_update(ids)
        for ident in targets:
            record=recovery.get(ident)
            if record and record['state'] in ('purged','delete_failed') and is_removed(record):continue
            if record and (record['state']=='deleting' or record['state'] not in ('removed','restoring','moving','copied') and ident not in marked):continue
            row=db.execute('SELECT rel,state FROM photos WHERE id=? AND archived=0',(ident,)).fetchone()
            if not row or row['state'] not in ('present','missing'):continue
            if not _absent(project.source,row['rel']) or not _absent(project.source,row['rel']+'.xmp'):continue
            files=(record or {}).get('files',[])
            if any(not _absent(project.folder,e.get('target',''),True) for e in files):continue
            data=dict(record or {},state='external',rel=row['rel'],files=[],previous_files=files,error='',removed_at=now())
            db.execute('INSERT OR REPLACE INTO removed VALUES (?,?)',(ident,json.dumps(data)))
            db.execute("UPDATE photos SET state='missing',observed=NULL WHERE id=?",(ident,))
            _clear_removal(db,ident);_touch_review(db,ident);changed.append(ident)
        if changed:
            db.execute('DELETE FROM previews');project.audit(db,'removed-externally',dict(ids=changed))
    return changed





def records(project, ids=None):
    with project.connect() as db:
        def read(sql, column='photo_id', order=''):
            if ids is None:
                return db.execute(sql + order).fetchall()
            targets = list(set(ids)); result = []
            for offset in range(0, len(targets), 500):
                batch = targets[offset:offset + 500]
                where = ' AND ' if ' WHERE ' in sql else ' WHERE '
                result.extend(db.execute(sql + where + column + ' IN (' + ','.join('?' for _ in batch) + ')' + order, batch).fetchall())
            return result
        rows = read('SELECT p.*,r.note FROM photos p LEFT JOIN reviews r ON p.id=r.photo_id WHERE p.archived=0',
                    'p.id', ' ORDER BY p.rel COLLATE NOCASE')
        edits = {r['photo_id']: dict(r) for r in read('SELECT * FROM edits')}
        findings = {r['photo_id']: dict(r) for r in read('SELECT * FROM analysis')}
        removed = {r['photo_id']: json.loads(r['data']) for r in db.execute('SELECT * FROM removed')}
        groups = [json.loads(r[0]) for r in db.execute('SELECT data FROM duplicate_groups')]
        decisions = {r[0]: json.loads(r[1]) for r in db.execute('SELECT * FROM duplicate_decisions')}
        staged = {r[0] for r in db.execute('SELECT photo_id FROM staged_removals')}
        rejections = read_rules(db)
    rejection_labels = compile_rules(rejections)
    rejection_names = {name: other for rule in rejections for other, name in rule.get('names', {}).items()}
    memberships = defaultdict(list)
    for group in groups:
        active_ids = [i for i in group['ids'] if not is_removed(removed.get(i, {}))]
        if len(active_ids) < 2:
            continue
        for ident in active_ids:
            memberships[ident].append(group['id'])
    marked = staged | {ident for decision in decisions.values() for ident in decision.get('remove', [])}
    result = []
    for row in rows:
        photo = project._photo(row)
        base = baseline(photo)
        edit = edits.get(photo['id'], {})
        changes = json.loads(edit.get('changes', '{}'))
        finding = findings.get(photo['id'], {})
        evidence = json.loads(finding.get('data', '{}')) if finding.get('sha256') == photo['sha256'] else {}
        candidates=evidence.get('candidates',[])
        accepted=filter_evidence(photo['id'],candidates,rejections,rejection_labels,rejection_names)
        conflict=bool(evidence.get('conflict'))
        if len(accepted)!=len(candidates):
            conflict=any(len({c['values'][key] for c in accepted if c.get('values',{}).get(key)}|({base[key]} if base[key] else set()))>1 for key in base)
        status = removed.get(photo['id'], {}).get('state', '')
        photo.update(name=Path(photo['rel']).name, folder=str(PurePosixPath(photo['rel']).parent),
                     baseline=base, values={**base, 'note': photo.get('note') or '', **changes},
                     changes={k: v for k, v in changes.items() if k in FIELDS and v != base[k]},
                     version=edit.get('version', 0), reviewed=bool(edit.get('reviewed')),
                     evidence=accepted, duplicate_groups=memberships[photo['id']],
                     marked=photo['id'] in marked, removed=is_removed(removed.get(photo['id'], {})), removal_state=status,
                     operation_error=removed.get(photo['id'], {}).get('error', ''),
                     storage='XMP' if Path(photo['rel']).suffix.lower() in {'.mpg', '.mpeg', '.mkv', '.webm'} or Path(photo['rel']).suffix.lower() == '.gif' and bool(photo['metadata'].get('companion_sha256')) else 'Embedded')
        photo['conflict'] = conflict
        photo['media_kind'] = media_kind(photo)
        metadata = photo['metadata']
        photo['duration'] = video_support._number(next((metadata.get(k) for k in ('duration', 'QuickTime:Duration', 'RIFF:Duration', 'Composite:Duration', 'VideoProbe:Duration') if metadata.get(k) is not None), None))
        camera_make = next((str(metadata[k]) for k in ('IFD0:Make', 'QuickTime:Make', 'Keys:Make', 'RIFF:Make') if metadata.get(k)), '')
        camera_model = next((str(metadata[k]) for k in ('IFD0:Model', 'QuickTime:Model', 'Keys:Model', 'RIFF:Model') if metadata.get(k)), '')
        photo['camera'] = camera_model if camera_make.casefold() in camera_model.casefold() else ' '.join(v for v in (camera_make, camera_model) if v)
        photo['lens'] = next((str(metadata[k]) for k in ('ExifIFD:LensModel', 'XMP-exifEX:LensModel', 'Composite:LensID', 'XMP-aux:Lens') if metadata.get(k)), '')
        photo['frame_rate'] = video_support._number(next((metadata.get(k) for k in ('QuickTime:VideoFrameRate', 'RIFF:VideoFrameRate', 'Composite:VideoFrameRate', 'VideoProbe:FrameRate') if metadata.get(k) is not None), None))
        photo['video_codec'] = next((str(metadata[k]) for k in ('QuickTime:CompressorName', 'QuickTime:CompressorID', 'RIFF:VideoCodec', 'RIFF:Compression', 'VideoProbe:Codec') if metadata.get(k)), '')
        photo['audio_codec'] = next((str(metadata[k]) for k in ('QuickTime:AudioFormat', 'RIFF:AudioCodec', 'RIFF:AudioFormat', 'VideoProbe:AudioCodec') if metadata.get(k)), '')
        photo['removal_reason'] = 'manual' if photo['id'] in staged else 'duplicate' if photo['id'] in marked else ''
        photo['needs_review'] = bool(photo['error'] or photo['state'] != 'present' or
                                     not photo['reviewed'] and (not photo['values']['date'] or photo['conflict']))
        result.append(photo)
    return result


MEDIA_KINDS = ('photo', 'video', 'animation', 'other')


def media_kind(photo):
    """Filter category: editable stills, videos, GIFs/animations, or other review-only formats."""
    if photo['media_type'] == 'video':
        return 'video'
    suffix = Path(photo['rel']).suffix.lower()
    if suffix == '.gif':
        return 'animation'
    if suffix not in EDITABLE_EXTENSIONS:
        return 'other'
    return 'animation' if (photo.get('frames') or 1) > 1 else 'photo'


def view_records(project):
    """Cached records for read endpoints; mutations always use fresh records()."""
    return project.library_snapshot(records)


def public(photo):
    return dict(thumbnail_key=photo['sha256'], **deepcopy({key: photo[key] for key in ('id', 'rel', 'name', 'folder', 'format', 'width', 'height', 'size',
            'media_type', 'media_kind', 'editing_supported', 'error', 'state', 'baseline', 'values', 'changes', 'version',
            'reviewed', 'evidence', 'duplicate_groups', 'marked', 'removed', 'removal_state', 'operation_error',
            'storage', 'conflict', 'needs_review', 'duration', 'camera', 'lens', 'frame_rate',
            'video_codec', 'audio_codec', 'removal_reason')}))


def point(photo):
    try:
        values = photo['values']
        if values['latitude'] == '' or values['longitude'] == '':
            return None
        lat, lng = float(values['latitude']), float(values['longitude'])
        if not math.isfinite(lat + lng) or abs(lat) > 90 or abs(lng) > 180:
            return None
        return lat, lng
    except (TypeError, ValueError):
        return None


def in_box(photo, box):
    p = point(photo)
    if p is None:
        return False
    south, west, north, east = map(float, box)
    return south <= p[0] <= north and (west <= p[1] <= east if west <= east else p[1] >= west or p[1] <= east)


def in_scope(photo, scope):
    folder = str(scope.get('folder', '')).replace('\\', '/').strip('/')
    rel = photo['rel'].replace('\\', '/')
    if folder and folder != '.' and not rel.casefold().startswith(folder.casefold() + '/'):
        return False
    day = photo['values']['date']
    if scope.get('from') or scope.get('to'):
        if not day:
            return scope.get('undated', True)
        if scope.get('from') and day < scope['from'] or scope.get('to') and day > scope['to']:
            return False
    return True


def in_period(photo, filters):
    """Time filters (year, day, period); context items honour these too."""
    values = photo['values']
    year = filters.get('year')
    if year == 'unknown' and values['date']:
        return False
    if year and year != 'unknown' and values['date'][:4] != str(year):
        return False
    day = filters.get('day')
    if day and (values['date'] or 'unknown') != day:
        return False
    period = filters.get('period')
    if period:
        if not isinstance(period, list) or len(period) != 2 or not all(isinstance(v, str) for v in period):
            raise ValueError('Choose a valid time period')
        stamp = media_stamp(photo)
        if stamp is None or not period[0] <= stamp <= period[1]:
            return False
    return True


def matches(photo, filters):
    if not in_period(photo, filters):
        return False
    values = photo['values']
    query = str(filters.get('search', '')).casefold().strip()
    if query and query not in (' '.join([photo['rel'], *map(str, values.values())])).casefold():
        return False
    queue = filters.get('queue', 'needs')
    if queue == 'needs' and not photo['needs_review']:
        return False
    if queue == 'suggestions' and (not photo['evidence'] or photo['reviewed']):
        return False
    if queue == 'duplicates' and not photo['duplicate_groups']:
        return False
    if queue == 'ready' and not photo['changes'] and not photo['marked']:
        return False
    if queue == 'errors' and not (photo['operation_error'] or photo['error']):
        return False
    if queue == 'removals' and not photo['marked']:
        return False
    if filters.get('media'):
        if filters['media'] not in MEDIA_KINDS:
            raise ValueError('Choose a valid media type')
        if filters['media'] != (photo.get('media_kind') or media_kind(photo)):
            return False
    if filters.get('gps') == 'without' and point(photo) or filters.get('gps') == 'with' and not point(photo):
        return False
    for key in ('city', 'country'):
        if filters.get(key) and str(filters[key]).casefold() not in values[key].casefold():
            return False
    if filters.get('area') and not in_box(photo, filters['area']):
        return False
    if filters.get('group') and filters['group'] not in photo['duplicate_groups']:
        return False
    return True


def media_stamp(photo):
    values = photo['values']
    return values['date'] + 'T' + (values['time'] or '00:00:00') if values['date'] else None


def sort_media(photos, order):
    return sorted(photos, key=lambda p: (not bool(p['values']['date']), p['values']['date'], p['values']['time'], p['rel'].casefold(), p['id'])
                  if order == 'date' else (p['rel'].casefold(), p['id']))


def time_groups(photos, matching_ids, selected, gap=24):
    """Group the whole result set before pagination; metadata precision is unchanged."""
    gap = int(gap)
    if gap not in (6, 24, 72, 168, 720):
        raise ValueError('Choose a valid time gap')
    groups, current, previous = [], [], None
    undated = []
    for photo in sort_media(photos, 'date'):
        stamp = media_stamp(photo)
        if stamp is None:
            undated.append(photo); continue
        value = datetime.fromisoformat(stamp).replace(tzinfo=None)
        if previous and (value - previous).total_seconds() > gap * 3600:
            groups.append(current); current = []
        current.append(photo); previous = value
    if current:
        groups.append(current)
    if undated:
        groups.append(undated)
    membership, periods, days = {}, {}, {}
    for members in groups:
        start, end = media_stamp(members[0]), media_stamp(members[-1])
        ident = hashlib.sha256((members[0]['id'] + (start or 'unknown')).encode()).hexdigest()[:16]
        group_matches = [p for p in members if p['id'] in matching_ids]
        group = dict(id=ident, start=start, end=end, total=len(members), matching=len(group_matches),
                     selected=sum(p['id'] in selected for p in group_matches))
        periods[ident] = group
        for photo in members:
            day = photo['values']['date'] or 'unknown'
            counts = days.setdefault(day, dict(matching=0, selected=0, total=0))
            counts['total'] += 1
            if photo['id'] in matching_ids:
                counts['matching'] += 1; counts['selected'] += photo['id'] in selected
            membership[photo['id']] = dict(event_id=ident, event_start=start, event_end=end,
                                          event_count=len(members), day=day)
    return membership, periods, days


def in_queue(photo, filters):
    """Queued removals have their own working list, including context items."""
    return not photo['removed'] and bool(photo['marked']) == (filters.get('queue') == 'removals')


def query(project, request):
    all_photos = view_records(project)
    scope, filters = request.get('scope', {}), request.get('filters', {})
    for key in ('from', 'to'):
        if scope.get(key):
            date.fromisoformat(scope[key])
    if scope.get('from') and scope.get('to') and scope['from'] > scope['to']:
        raise ValueError('Start date must precede end date')
    all_scoped = [p for p in all_photos if not p['removed'] and in_scope(p, scope)]
    scoped = [p for p in all_scoped if in_queue(p, filters)]
    match_ids = {p['id'] for p in scoped if matches(p, filters)}
    selected = set(request.get('selected', []))
    context = bool(request.get('context'))
    displayed = [p for p in scoped if p['id'] in match_ids or context and in_period(p, filters)]
    displayed = sort_media(displayed, request.get('sort', 'date'))
    grouping, periods, day_counts = time_groups(displayed, match_ids, selected, request.get('gap', 24))
    limit = min(768, max(1, int(request.get('limit', 48))))
    offset = max(0, int(request.get('offset', 0)))
    if displayed and offset >= len(displayed):
        offset = ((len(displayed) - 1) // limit) * limit
    items = [{**public(p), **grouping[p['id']], 'matching': p['id'] in match_ids} for p in displayed[offset:offset + limit]]
    zoom = max(0, min(19, float(request.get('zoom', 4))))
    clusters = {}
    for photo in displayed:
        p = point(photo)
        if p is None:
            continue
        # Web-Mercator cells are independent of panning and of gallery pages.
        scale = 256 * 2 ** zoom
        lat = max(-85, min(85, p[0]))
        x = (p[1] + 180) / 360 * scale
        y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * scale
        key = (int(x // 48), int(y // 48))
        cluster = clusters.setdefault(key, {'lat': 0, 'lng': 0, 'matching': 0, 'other': 0, 'count': 0,
                                            'south': p[0], 'west': p[1], 'north': p[0], 'east': p[1], 'id': photo['id'], 'selected': 0})
        cluster['lat'] += p[0]; cluster['lng'] += p[1]; cluster['count'] += 1
        cluster['selected'] += photo['id'] in selected
        cluster['matching' if photo['id'] in match_ids else 'other'] += 1
        cluster['south'] = min(cluster['south'], p[0]); cluster['north'] = max(cluster['north'], p[0])
        cluster['west'] = min(cluster['west'], p[1]); cluster['east'] = max(cluster['east'], p[1])
    for cluster in clusters.values():
        cluster['lat'] /= cluster['count']; cluster['lng'] /= cluster['count']
    queues = {name: sum(matches(p, {'queue': name}) for p in all_scoped if name in ('ready','removals') or not p['marked'])
              for name in ('needs', 'suggestions', 'duplicates', 'all', 'ready', 'errors', 'removals')}
    timeline_filters = {k: v for k, v in filters.items() if k not in ('year', 'day', 'period')}
    years = {}
    for photo in scoped:
        year = photo['values']['date'][:4] or 'unknown'
        entry = years.setdefault(year, dict(year=year, matching=0, total=0))
        entry['total'] += 1; entry['matching'] += matches(photo, timeline_filters)
    years.setdefault('unknown', dict(year='unknown', matching=0, total=0))
    timeline = sorted(years.values(), key=lambda v: (v['year'] == 'unknown', v['year']))
    coordinates = [point(p) for p in scoped if point(p)]
    others = {p['id'] for p in scoped if p['id'] not in match_ids}
    visible = {p['id'] for p in displayed}
    return dict(items=items, total=len(displayed), matching=len(match_ids), other=sum(p['id'] not in match_ids and in_period(p, filters) for p in scoped),
                timeline=timeline, periods=periods, day_counts=day_counts, offset=offset, limit=limit,
                selected_other=len(selected & others), selected_hidden=len(selected - visible),
                no_location=sum(point(p) is None for p in displayed), queues=queues, markers=list(clusters.values()),
                folders=sorted({p['folder'] for p in all_photos if not p['removed']}),
                bounds=[min(p[0] for p in coordinates), min(p[1] for p in coordinates), max(p[0] for p in coordinates), max(p[1] for p in coordinates)] if coordinates else None)


def cluster(project, request):
    scoped = [p for p in view_records(project) if in_queue(p, request.get('filters', {})) and in_scope(p, request.get('scope', {})) and in_box(p, request['box'])]
    filters = request.get('filters', {})
    return {'items': [{**public(p), 'matching': matches(p, filters)} for p in scoped
                      if matches(p, filters) or request.get('context') and in_period(p, filters)][:192]}


def validate(changes):
    if not isinstance(changes, dict) or set(changes) - set(FIELDS) - {'note'}:
        raise ValueError('Unknown metadata field')
    values = {}
    for key, value in changes.items():
        if not isinstance(value, str) or len(value) > (5000 if key == 'note' else 200):
            raise ValueError('Invalid ' + key)
        if key != 'note' and ('\n' in value or '\r' in value):
            raise ValueError('Invalid ' + key)
        values[key] = value.strip()
    if values.get('date'):
        date.fromisoformat(values['date'])
    if values.get('time'):
        values['time'] = time.fromisoformat(values['time']).isoformat()
    gps_metadata.validate(values)
    return values


def save(project, updates):
    if not isinstance(updates, list) or not 1 <= len(updates) <= 20000 or len({u['id'] for u in updates}) != len(updates):
        raise ValueError('Choose unique review targets')
    photos = {p['id']: p for p in records(project)}
    with project.lock, project.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for update in updates:
            photo = photos.get(update['id'])
            if not photo or photo['removed'] or photo['state'] != 'present':
                raise ValueError('Resolve missing, changed, or removed files first')
            stored = db.execute('SELECT changes,version FROM edits WHERE photo_id=?', (photo['id'],)).fetchone()
            version = stored['version'] if stored else 0
            if type(update.get('version')) is not int or update['version'] != version:
                raise ValueError('Review changed; refresh before saving')
            prior = json.loads(stored['changes']) if stored else {}
            changes = {**prior, **validate(update.get('changes', {}))}
            effective = {**photo['baseline'], **changes}
            if effective.get('time') and not effective.get('date'):
                raise ValueError('Set a date before setting a time')
            if not photo['editing_supported'] and any(k in FIELDS and v != photo['baseline'][k] for k, v in changes.items()):
                raise ValueError('Metadata editing is unsupported for ' + photo['format'])
            db.execute('INSERT OR REPLACE INTO edits VALUES (?,?,?,?,?)', (photo['id'], json.dumps(changes, ensure_ascii=False), version + 1, 1, now()))
        db.execute('DELETE FROM previews')
        project.audit(db, 'review-saved', {'ids': [u['id'] for u in updates]})
    return {'saved': len(updates)}


def selection(project, request):
    return [{'id': p['id'], 'version': p['version']} for p in view_records(project)
            if in_queue(p, request.get('filters', {})) and in_scope(p, request.get('scope', {})) and matches(p, request.get('filters', {}))]


def range_selection(project, request):
    scoped = [p for p in view_records(project) if in_queue(p, request.get('filters', {})) and in_scope(p, request.get('scope', {}))]
    filters = request.get('filters', {})
    matching = {p['id'] for p in scoped if matches(p, filters)}
    displayed = sort_media([p for p in scoped if p['id'] in matching or request.get('context') and in_period(p, filters)], request.get('sort', 'date'))
    positions = {p['id']: i for i, p in enumerate(displayed)}
    anchor, target = request.get('anchor'), request.get('id')
    if anchor not in positions or target not in positions:
        raise ValueError('Selection range changed; select a starting item again')
    start, end = sorted((positions[anchor], positions[target]))
    return {'items': [{**public(p), 'matching': p['id'] in matching} for p in displayed[start:end + 1]]}


def duplicate(project, ident):
    with project.connect() as db:
        row = db.execute('SELECT data FROM duplicate_groups WHERE id=?', (ident,)).fetchone()
        decision = db.execute('SELECT data FROM duplicate_decisions WHERE group_id=?', (ident,)).fetchone()
    if not row:
        raise ValueError('Duplicate group changed; analyze again')
    group = json.loads(row[0])
    photos = {p['id']: p for p in records(project)}
    return {**group, 'items': [public(photos[i]) for i in group['ids'] if i in photos], 'decision': json.loads(decision[0]) if decision else None}


def keep(project, payload):
    group = duplicate(project, payload['group'])
    if payload.get('signature') != group['signature'] or payload.get('keeper') not in group['ids']:
        raise ValueError('Duplicate group changed; compare again')
    removal = payload.get('remove', [])
    if not isinstance(removal, list) or set(removal) - set(group['ids']) or payload['keeper'] in removal:
        raise ValueError('Choose copies other than the keeper')
    data = dict(keeper=payload['keeper'], remove=removal, signature=group['signature'])
    with project.lock, project.connect() as db:
        previous = db.execute('SELECT data FROM duplicate_decisions WHERE group_id=?', (group['id'],)).fetchone()
        before = set(json.loads(previous[0]).get('remove', [])) if previous else set()
        # A duplicate decision also participates in optimistic review versions.
        for ident in before ^ set(removal):
            _touch_review(db, ident)
        db.execute('INSERT OR REPLACE INTO duplicate_decisions VALUES (?,?)', (group['id'], json.dumps(data)))
        db.execute('DELETE FROM previews')
        project.audit(db, 'duplicate-choice', {'group': group['id'], **data})
    return data


def _rebuild_duplicate_matches(project,db,ids):
    """Reconsider the affected component using cached image features only."""
    from .analysis import Analyzer
    groups=[json.loads(row[0]) for row in db.execute('SELECT data FROM duplicate_groups')]
    exclusions=read_rules(db)
    affected=set(ids);old=[]
    while True:
        components=[g['ids'] for g in groups]+[rule['source_ids'] for rule in exclusions]
        expanded=affected|{ident for ids in components if affected.intersection(ids) for ident in ids}
        if expanded==affected:break
        affected=expanded
    old=[g for g in groups if affected.intersection(g['ids'])]
    photos=[p for p in records(project,affected) if not p['removed'] and p['state']=='present']
    findings={row[0]:json.loads(row[1]) for row in db.execute('SELECT photo_id,data FROM analysis') if row[0] in affected}
    candidates=Analyzer(project,None).group(photos,{p['id']:findings.get(p['id'],{}) for p in photos},progress=False,exclusions=exclusions)
    for group in old:
        decision=db.execute('SELECT data FROM duplicate_decisions WHERE group_id=?',(group['id'],)).fetchone()
        if decision:
            for ident in json.loads(decision[0]).get('remove',[]):_touch_review(db,ident)
        db.execute('DELETE FROM duplicate_decisions WHERE group_id=?',(group['id'],))
        db.execute('DELETE FROM duplicate_groups WHERE id=?',(group['id'],))
    for group in candidates:db.execute('INSERT OR REPLACE INTO duplicate_groups VALUES (?,?)',(group['id'],json.dumps(group)))
    db.execute('DELETE FROM previews')


def reject_duplicates(project,payload):
    with project.lock,project.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT data FROM duplicate_groups WHERE id=?',(payload.get('group'),)).fetchone()
        if not row:raise ValueError('Duplicate group changed; compare again')
        group=json.loads(row[0]);ident=payload.get('photo_id')
        if payload.get('signature')!=group['signature']:raise ValueError('Duplicate group changed; compare again')
        if ident is not None and ident not in group['ids']:raise ValueError('Choose an item in this comparison')
        photos={p['id']:p for p in records(project,group['ids'])}
        if set(photos)!=set(group['ids']):raise ValueError('Duplicate group changed; analyze again')
        partitions=[[ident],[i for i in group['ids'] if i!=ident]] if ident is not None else [[i] for i in group['ids']]
        data=dict(groups=partitions,names={i:photos[i]['rel'] for i in group['ids']},source_ids=group['ids'])
        record=uuid.uuid4().hex
        db.execute('INSERT INTO duplicate_rejections VALUES (?,?,?)',(record,json.dumps(data),now()))
        _rebuild_duplicate_matches(project,db,group['ids'])
        project.audit(db,'not-duplicates',dict(id=record,**data))
    return dict(id=record)


def undo_duplicate_rejection(project,payload):
    with project.lock,project.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT data FROM duplicate_rejections WHERE id=?',(payload.get('id'),)).fetchone()
        if not row:raise ValueError('Decision changed; refresh the list')
        data=json.loads(row[0])
        db.execute('DELETE FROM duplicate_rejections WHERE id=?',(payload['id'],))
        _rebuild_duplicate_matches(project,db,data['source_ids'])
        project.audit(db,'undo-not-duplicates',dict(id=payload['id']))
    return dict(restored=True)

def _touch_review(db, ident, expected=None, changes=None, reviewed=None):
    """Advance the review version without throwing away notes or metadata edits."""
    old = db.execute('SELECT * FROM edits WHERE photo_id=?', (ident,)).fetchone()
    version = old['version'] if old else 0
    if expected is not None and (type(expected) is not int or expected != version):
        raise ValueError('Review changed; refresh before changing this item')
    values = json.loads(old['changes']) if old else {}
    if changes is not None:
        values = changes
    reviewed = reviewed if reviewed is not None else old['reviewed'] if old else 0
    db.execute('INSERT OR REPLACE INTO edits VALUES (?,?,?,?,?)',
               (ident, json.dumps(values, ensure_ascii=False), version + 1, reviewed, now()))
    return version + 1

def _clear_removal(db, ident):
    """Remove only this item's pending markers, including duplicate decisions."""
    db.execute('DELETE FROM staged_removals WHERE photo_id=?', (ident,))
    for row in db.execute('SELECT * FROM duplicate_decisions').fetchall():
        decision = json.loads(row[1])
        if ident in decision.get('remove', []):
            decision['remove'] = [item for item in decision['remove'] if item != ident]
            db.execute('UPDATE duplicate_decisions SET data=? WHERE group_id=?', (json.dumps(decision), row[0]))

def stage_removal(project, payload):
    """Stage/undo recoverable removal for explicitly versioned media targets.

    Payload: {updates:[{id,version},...], marked:bool}. No source file is moved.
    """
    updates = payload.get('updates')
    marked = payload.get('marked', True)
    if not isinstance(updates, list) or not 1 <= len(updates) <= 20000 or type(marked) is not bool:
        raise ValueError('Choose removal targets and an explicit removal state')
    if any(not isinstance(u, dict) or not isinstance(u.get('id'), str) or type(u.get('version')) is not int for u in updates):
        raise ValueError('Provide the review versions shown for the removal targets')
    if len({u['id'] for u in updates}) != len(updates):
        raise ValueError('Choose unique removal targets')
    ids = {u['id'] for u in updates}
    photos = {p['id']: p for p in records(project, ids)}
    with project.lock, project.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for update in updates:
            photo = photos.get(update['id'])
            if not photo:
                raise ValueError('Unknown removal target')
            if marked and (photo['removed'] or photo['state'] != 'present'):
                raise ValueError('Restore or resolve this file before marking it for removal')
            _touch_review(db, photo['id'], expected=update['version'])
            if marked:
                db.execute('INSERT OR REPLACE INTO staged_removals VALUES (?,?)', (photo['id'], now()))
            else:
                _clear_removal(db, photo['id'])
        db.execute('DELETE FROM previews')
        project.audit(db, 'removal-staged' if marked else 'removal-cancelled', {'ids': [u['id'] for u in updates]})
    return {'marked': len(updates) if marked else 0, 'items': [public(p) for p in records(project, ids)]}

def cancel_pending(project, payload):
    """Cancel one pending operation, preserving notes and unrelated decisions.

    Payload: {id,version,kind:'metadata'|'remove'|'all'}.
    """
    ident, version, kind = payload.get('id'), payload.get('version'), payload.get('kind')
    if not isinstance(ident, str) or type(version) is not int or kind not in ('metadata', 'remove', 'all'):
        raise ValueError('Provide an item, review version, and pending operation kind')
    photo = next((p for p in records(project) if p['id'] == ident), None)
    if not photo:
        raise ValueError('Unknown review item')
    with project.lock, project.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        old = db.execute('SELECT * FROM edits WHERE photo_id=?', (ident,)).fetchone()
        changes = json.loads(old['changes']) if old else {}
        if kind in ('metadata', 'all'):
            changes = {key: value for key, value in changes.items() if key not in FIELDS}
        _touch_review(db, ident, expected=version, changes=changes,
                      reviewed=0 if kind in ('metadata', 'all') else None)
        if kind in ('remove', 'all'):
            _clear_removal(db, ident)
        db.execute('DELETE FROM previews')
        project.audit(db, 'pending-cancelled', {'id': ident, 'kind': kind})
    return public(next(p for p in records(project) if p['id'] == ident))




