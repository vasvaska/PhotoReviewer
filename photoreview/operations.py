"""Version-bound previews, verified writes, and journaled recoverable moves."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import threading
import types
import uuid
import time

from . import runtime
from .library import records, public, _clear_removal, _touch_review, reconcile_external, _absent
from .project import digest_file, is_link, now
from .preservation import image_writer, video_support, video_metadata
from .preservation.photo_access import temporarily_writable


def signature(project, photo, verify_content=True):
    path = project.photo_path(photo)
    stat = path.stat()
    if (stat.st_size, stat.st_mtime_ns) != (photo['size'], photo['mtime_ns']):
        raise ValueError('File changed; analyze again: ' + photo['rel'])
    # Review is a read-only catalogue preview. Full content verification remains
    # mandatory in _run immediately before every write or recovery move.
    sha = digest_file(path) if verify_content else photo['sha256']
    if sha != photo['sha256']:
        raise ValueError('File changed; analyze again: ' + photo['rel'])
    companion = Path(str(path) + '.xmp')
    companion_sha = None
    if photo['storage'] == 'XMP':
        if companion.exists() and is_link(companion):
            raise ValueError('Metadata companion must not be a link')
        companion_sha = digest_file(companion) if companion.exists() else None
        if companion_sha != photo['metadata'].get('companion_sha256'):
            raise ValueError('Companion changed; analyze again: ' + photo['rel'])
    return dict(sha256=sha, companion=companion_sha, version=photo['version'])


def writer(project, photo):
    if photo.get('removed') or photo.get('marked'):
        raise ValueError('Undo the removal mark or restore this item before writing metadata')
    path = project.photo_path(photo)
    item = dict(photo['baseline'], id=photo['id'], path=str(path), rel=photo['rel'], name=photo['name'],
                mediaType=photo['media_type'], baseline=photo['baseline'], error=photo['error'], expected_sha=photo['sha256'],
                gps={'Composite:GPSLatitude': photo['baseline']['latitude'], 'Composite:GPSLongitude': photo['baseline']['longitude']}
                if photo['baseline']['latitude'] else {})
    # Rebind extracted functions per operation instead of sharing legacy globals.
    namespace = dict(vars(image_writer), APP=project.folder / 'backups', DRIVE=project.source,
                     RECOVERY=project.folder, LIBRARY={photo['id']: item}, now=now,
                     video_support=video_support)
    for key, value in vars(image_writer).items():
        if isinstance(value, types.FunctionType) and value.__module__ == image_writer.__name__:
            namespace[key] = types.FunctionType(value.__code__, namespace, key, value.__defaults__, value.__closure__)
            namespace[key].__kwdefaults__ = value.__kwdefaults__
    namespace['file_context'] = lambda: types.SimpleNamespace(**namespace)
    return namespace['apply_one'](photo['id'], {'changes': json.dumps(photo['changes']), 'applied_values': json.dumps(photo['baseline'])})


def journal(project, photo_id, data):
    with project.connect() as db:
        db.execute('INSERT OR REPLACE INTO removed VALUES (?,?)', (photo_id, json.dumps(data)))


def checked_destination(root, relative):
    relative = Path(relative)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Invalid recovery path')
    candidate = root / relative
    current = root
    for part in relative.parts:
        current /= part
        if current.exists() and is_link(current):
            raise ValueError('Recovery path contains a link')
    if not candidate.resolve().is_relative_to(root.resolve()):
        raise ValueError('Recovery path escaped its folder')
    return candidate


def copy_verified(source, destination, expected):
    if destination.exists():
        raise ValueError('Destination already exists: ' + str(destination))
    if digest_file(source) != expected:
        raise ValueError('Source changed before moving')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open('rb') as src, destination.open('xb') as dst:
        shutil.copyfileobj(src, dst, 1024 * 1024)
        dst.flush(); os.fsync(dst.fileno())
    shutil.copystat(source, destination)
    if digest_file(destination) != expected:
        raise ValueError('Recovery copy verification failed')


def move(project, photo, operation, plan=None):
    source = project.photo_path(photo)
    relative = Path('recovery') / operation / Path(photo['rel'])
    destination = checked_destination(project.folder, relative)
    sources = [dict(source=str(source), target=str(relative), sha256=photo['sha256'])]
    companion = Path(str(source) + '.xmp')
    if photo['storage'] == 'XMP' or Path(photo['rel']).suffix.lower() == '.gif' and companion.exists():
        sources.append(dict(source=str(companion), target=str(relative) + '.xmp', sha256=digest_file(companion)))
    data = dict(state='moving', rel=photo['rel'], files=sources, error='', reason=(plan or {}).get('reason', ''), keeper=(plan or {}).get('keeper'))
    journal(project, photo['id'], data)
    for entry in sources:
        copy_verified(Path(entry['source']), checked_destination(project.folder, entry['target']), entry['sha256'])
    data['state'] = 'copied'; journal(project, photo['id'], data)
    for entry in sources:
        path = Path(entry['source'])
        if digest_file(path) != entry['sha256']:
            raise ValueError('Source changed during recovery move')
        with temporarily_writable(path):
            path.unlink()
    data['state'] = 'removed'; journal(project, photo['id'], data)
    return data


def restore(project, photo_id):
    with project.connect() as db:
        row = db.execute('SELECT data FROM removed WHERE photo_id=?', (photo_id,)).fetchone()
    if not row:
        raise ValueError('No recovery record')
    data = json.loads(row[0])
    if data['state'] in ('purged','external'):raise ValueError('No recovery copy is available; these files were deleted')
    if data['state'] != 'removed':
        raise ValueError('Reconcile this operation before restoring')
    if not project.source.is_dir():raise ValueError('Source folder is unavailable; reconnect or relink before restoring')
    targets = []
    for index, entry in enumerate(data['files']):
        relative = data['rel'] + ('.xmp' if index else '')
        target = checked_destination(project.source, relative)
        if target.exists():
            raise ValueError('Restore never overwrites: ' + relative)
        targets.append((entry, target))
    for entry,target in targets:
        recovery=checked_destination(project.folder,entry['target'])
        if not recovery.is_file():
            reconcile_external(project,[photo_id])
            raise ValueError('Recovery copy is unavailable; it may have been deleted outside the app')
        if digest_file(recovery)!=entry['sha256']:raise ValueError('Recovery copy changed; restore was not started')
    data['state'] = 'restoring'; journal(project, photo_id, data)
    for entry, target in targets:
        copy_verified(checked_destination(project.folder, entry['target']), target, entry['sha256'])
    data['state'] = 'restored'; journal(project, photo_id, data)
    path = targets[0][1]; stat = path.stat()
    with project.connect() as db:
        db.execute("UPDATE photos SET state='present',size=?,mtime_ns=? WHERE id=?", (stat.st_size, stat.st_mtime_ns, photo_id))
        _clear_removal(db, photo_id)
        _touch_review(db, photo_id)
        db.execute('DELETE FROM previews')
        project.audit(db, 'restored', {'id': photo_id, 'rel': data['rel']})
    # Recovery copies are retained until an explicit future cleanup.
    return data


class Operations:
    def __init__(self, project):
        self.project = project
        self.thread = None
        self.job = None
        with project.connect() as db:
            for row in db.execute('SELECT * FROM operations').fetchall():
                data = json.loads(row['data'])
                if data['state'] == 'running':
                    data['state'] = 'interrupted'
                    db.execute('UPDATE operations SET data=? WHERE id=?', (json.dumps(data), row['id']))

    @property
    def active(self):
        return self.thread is not None and self.thread.is_alive()

    def status(self):
        with self.project.connect() as db:
            rows = [json.loads(r[0]) for r in db.execute('SELECT data FROM operations ORDER BY rowid DESC LIMIT 20')]
            removed = [dict(id=r[0], **json.loads(r[1])) for r in db.execute('SELECT * FROM removed')]
        return dict(job=deepcopy(self.job) if self.job else (rows[0] if rows else None),
                    recovery=removed, interrupted=any(r['state'] == 'interrupted' for r in rows) or any(r['state'] in ('moving', 'copied', 'restoring','deleting') for r in removed))

    def require_reconciled(self):
        if self.status()['interrupted']:
            raise ValueError('Reconcile interrupted operations before continuing')

    def preview(self, ids=None):
        if ids is not None and (not isinstance(ids,list) or not 1<=len(ids)<=20000 or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids)):
            raise ValueError('Choose distinct review items')
        reconcile_external(self.project,ids)
        self.require_reconciled()
        project = self.project
        with project.connect() as db:
            targets = {r[0] for r in db.execute("SELECT photo_id FROM edits WHERE changes != '{}'")}
            decisions = [json.loads(r[0]) for r in db.execute('SELECT data FROM duplicate_decisions')]
            groups = {r[0]: json.loads(r[1]) for r in db.execute('SELECT * FROM duplicate_groups')}
            staged = {r[0] for r in db.execute('SELECT photo_id FROM staged_removals')}
        if ids is not None:
            requested=set(ids);targets.intersection_update(requested);staged.intersection_update(requested)
            decisions=[dict(d,remove=[i for i in d['remove'] if i in requested]) for d in decisions]
        targets.update(staged)
        for decision in decisions:
            targets.update(decision['remove']); targets.add(decision['keeper'])
        photos = {p['id']: p for p in records(project, targets)}
        signatures = {}
        def preview_signature(photo):
            if photo['id'] not in signatures:
                signatures[photo['id']] = signature(project, photo, verify_content=False)
            return signatures[photo['id']]
        removals = {i: d for d in decisions for i in d['remove'] if i in photos and not photos[i]['removed']}
        # An explicit manual removal does not depend on a duplicate keeper.
        # Other duplicate removals retain their original keeper dependency.
        removals.update({i: None for i in staged if i in photos and not photos[i]['removed']})
        plan = []
        for p in photos.values():
            if (ids is not None and p['id'] not in requested) or not p['changes'] or p['id'] in removals or p['removed']:
                continue
            if p['error'] or p['state'] != 'present' or not p['editing_supported']:
                raise ValueError('Resolve file before writing: ' + p['rel'])
            plan.append(dict(kind='write', id=p['id'], rel=p['rel'], version=p['version'], before=p['baseline'], changes=p['changes'], storage=p['storage'], signature=preview_signature(p)))
        for ident, decision in removals.items():
            p = photos[ident]
            if p['state'] != 'present':
                raise ValueError('Resolve file before removing: ' + p['rel'])
            if decision is None:
                plan.append(dict(kind='remove', id=ident, rel=p['rel'], version=p['version'], reason='manual', signature=preview_signature(p)))
                continue
            keeper = photos.get(decision['keeper'])
            if not keeper or keeper['id'] in removals or keeper['removed'] or keeper['error'] or keeper['state'] != 'present':
                raise ValueError('Choose an available keeper')
            if not any(g['signature'] == decision['signature'] and ident in g['ids'] and keeper['id'] in g['ids'] for g in groups.values()):
                raise ValueError('Duplicate group changed; compare again')
            plan.append(dict(kind='remove', id=ident, rel=p['rel'], version=p['version'], reason='duplicate', keeper=keeper['id'], keeper_signature=preview_signature(keeper), signature=preview_signature(p)))
        data = dict(id=uuid.uuid4().hex, plans=plan, backups=str(project.folder / 'backups/originals'), recovery=str(project.folder / 'recovery'))
        with project.connect() as db:
            db.execute('INSERT INTO previews VALUES (?,?)', (data['id'], json.dumps(data)))
        return data

    def start(self, preview_id):
        self.require_reconciled()
        with self.project.connect() as db:
            row = db.execute('SELECT data FROM previews WHERE id=?', (preview_id,)).fetchone()
        if not row:
            raise ValueError('Changes changed; reopen confirmation')
        return self.start_preview(json.loads(row[0]))

    def start_preview(self, preview):
        """Start approved plans; every item and duplicate decision is re-verified first."""
        self.require_reconciled()
        project = self.project
        if not preview['plans']:
            raise ValueError('No approved changes')
        targets = {p['id'] for p in preview['plans']} | {p['keeper'] for p in preview['plans'] if p.get('keeper')}
        reconcile_external(project, [p['id'] for p in preview['plans'] if p['kind'] == 'remove'])
        photos = {p['id']: p for p in records(project, targets)}
        for plan in preview['plans']:
            if plan['kind'] == 'remove' and photos[plan['id']].get('removal_state') == 'external':
                plan['already_external'] = True; continue
            if plan['signature'] != signature(project, photos[plan['id']], verify_content=False):
                raise ValueError('Review changed; reopen confirmation')
            if plan['kind'] == 'remove' and plan.get('keeper') and plan['keeper_signature'] != signature(project, photos[plan['keeper']], verify_content=False):
                raise ValueError('Keeper changed; reopen confirmation')
        duplicate_plans = [p for p in preview['plans'] if p['kind'] == 'remove' and p.get('reason') == 'duplicate' and not p.get('already_external')]
        if duplicate_plans:
            # A later analysis may have rebuilt groups or dropped the decision.
            with project.connect() as db:
                decisions = [json.loads(r[0]) for r in db.execute('SELECT data FROM duplicate_decisions')]
                groups = [json.loads(r[0]) for r in db.execute('SELECT data FROM duplicate_groups')]
            for plan in duplicate_plans:
                if not any(d['keeper'] == plan['keeper'] and plan['id'] in d.get('remove', []) and any(
                        g['signature'] == d['signature'] and plan['id'] in g['ids'] and plan['keeper'] in g['ids'] for g in groups) for d in decisions):
                    raise ValueError('Duplicate group changed; compare again')
        self.job = dict(id=uuid.uuid4().hex, state='running', total=len(preview['plans']), done=0, written=0, moved=0,
                        failed=[], succeeded=[], active=None, started=now(), written_embedded=0, written_companions=0)
        with project.connect() as db:
            db.execute('DELETE FROM previews')
        self.persist()
        self.thread = threading.Thread(target=self._run, args=(preview['plans'],), name='verified-file-operations', daemon=False)
        self.thread.start()
        return deepcopy(self.job)

    def persist(self):
        with self.project.connect() as db:
            db.execute('INSERT OR REPLACE INTO operations VALUES (?,?)', (self.job['id'], json.dumps(self.job)))

    def update_inventory(self, photo, result):
        from .scanner import media_details
        path = self.project.photo_path(photo)
        details = media_details(path); stat = path.stat()
        note = photo['values'].get('note', '')
        with self.project.connect() as db:
            db.execute('UPDATE photos SET sha256=?,size=?,mtime_ns=?,metadata=?,error=? WHERE id=?',
                       (digest_file(path), stat.st_size, stat.st_mtime_ns, json.dumps(details['metadata']), details['error'], photo['id']))
            db.execute('INSERT OR REPLACE INTO edits VALUES (?,?,?,?,?)', (photo['id'], json.dumps({'note': note}), photo['version'] + 1, 1, now()))
            self.project.audit(db, 'write', result)

    def _run(self, plans):
        project = self.project
        failed = set(); written = set()
        started = time.monotonic(); results = []
        try:
            for plan in plans:
                self.job['active'] = plan; self.persist()
                try:
                    targets = {plan['id']} | ({plan['keeper']} if plan.get('keeper') else set())
                    photos = {p['id']: p for p in records(project, targets)}
                    p = photos[plan['id']]
                    if plan.get('already_external') or plan['kind'] == 'remove' and _absent(project.source, p['rel']) and _absent(project.source, p['rel'] + '.xmp'):
                        reconcile_external(project, [p['id']])
                        p = records(project, [p['id']])[0]
                        if p.get('removal_state') != 'external' or not _absent(project.source, p['rel']): raise ValueError('File returned or requires recovery; analyze before removing')
                        results.append(dict(id=p['id'], rel=p['rel'], kind='remove', status='already_removed'))
                        self.job['succeeded'].append(p['id']); self.job['done'] += 1; self.job['active'] = None; self.persist(); continue
                    if signature(project, p) != plan['signature']:
                        raise ValueError('File or review changed after confirmation')
                    if plan['kind'] == 'write':
                        if p['marked'] or p['removed']:
                            raise ValueError('Item is marked or removed; metadata was not written')
                        result = writer(project, p)
                        self.update_inventory(p, result)
                        self.job['written'] += 1; written.add(p['id'])
                        actual_storage = 'XMP' if result.get('metadataStorage') == 'sidecar' else p['storage']
                        self.job['written_companions' if actual_storage == 'XMP' else 'written_embedded'] += 1
                        results.append(dict(id=p['id'], rel=p['rel'], kind='write', status='verified',
                                            storage=actual_storage, changes=plan['changes'], before=plan['before'], backup=result.get('backup')))
                    else:
                        if plan.get('keeper'):
                            if plan['keeper'] in failed:
                                raise ValueError('Keeper update failed; copy retained')
                            keeper = photos[plan['keeper']]
                            if keeper['marked'] or keeper['removed']:
                                raise ValueError('Keeper is marked or removed; copy retained')
                            if plan['keeper'] not in written and signature(project, keeper) != plan['keeper_signature']:
                                raise ValueError('Keeper changed; copy retained')
                            if digest_file(project.photo_path(keeper)) != keeper['sha256']:
                                raise ValueError('Keeper verification failed')
                        moved = move(project, p, self.job['id'], plan); self.job['moved'] += 1
                        results.append(dict(id=p['id'], rel=p['rel'], kind='remove', status='moved',
                                            recovery=[str(project.folder / entry['target']) for entry in moved['files']]))
                    self.job['succeeded'].append(p['id'])
                except Exception as exc:
                    failed.add(plan['id'])
                    self.job['failed'].append(dict(id=plan['id'], rel=plan['rel'], error=str(exc)))
                    results.append(dict(id=plan['id'], rel=plan['rel'], kind=plan['kind'], status='failed', error=str(exc)))
                    if 'needs recovery' in str(exc) or 'Could not restore automatically' in str(exc):
                        self.job['state'] = 'interrupted'
                        break
                self.job['done'] += 1; self.job['active'] = None; self.persist()
            if self.job['state'] == 'running':
                self.job['state'] = 'completed'
        except Exception as exc:
            self.job['state'] = 'interrupted'
            self.job['failed'].append(dict(error=str(exc)))
        finally:
            self.job.update(finished=now(), elapsed_seconds=round(time.monotonic()-started, 2), results=results)
            self.persist()

    def reconcile(self):
        """Inspect/settle interrupted work; never replay a metadata write."""
        project = self.project
        reconcile_external(project)
        with project.connect() as db:
            removals = [(r[0], json.loads(r[1])) for r in db.execute('SELECT * FROM removed')]
            operations = [json.loads(r[0]) for r in db.execute('SELECT data FROM operations')]
        for ident, data in removals:
            if data['state'] == 'deleting':
                data.update(state='delete_failed', error='Permanent deletion was interrupted; review remaining recovery copies'); journal(project, ident, data)
                continue
            if data['state'] not in ('moving', 'copied', 'restoring'):
                continue
            # Restore a complete source set, retaining all recovery copies.
            for index, entry in enumerate(data['files']):
                source = checked_destination(project.source, data['rel'] + ('.xmp' if index else ''))
                target = checked_destination(project.folder, entry['target'])
                if source.exists():
                    if digest_file(source) != entry['sha256']:
                        raise ValueError('Source changed; recovery needs manual review: ' + str(source))
                elif target.exists() and digest_file(target) == entry['sha256']:
                    copy_verified(target, source, entry['sha256'])
                else:
                    raise ValueError('Verified recovery copy is unavailable: ' + data['rel'])
            data.update(state='restored', error=''); journal(project, ident, data)
        log = project.folder / 'backups/apply_journal.jsonl'
        entries = []
        if log.exists():
            for line in log.read_text(encoding='utf8').splitlines():
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        for operation in operations:
            if operation['state'] != 'interrupted':
                continue
            active = operation.get('active')
            if active and active['kind'] == 'write':
                matching = [r for r in entries if r.get('id') == active['id']]
                record = matching[-1] if matching else None
                photo = next(p for p in records(project) if p['id'] == active['id'])
                path = project.photo_path(photo)
                if record and record['sha256'] == active['signature']['sha256']:
                    backup = Path(record['backup'])
                    if not backup.resolve().is_relative_to((project.folder / 'backups').resolve()) or digest_file(backup) != record['sha256']:
                        raise ValueError('Backup verification failed')
                    with temporarily_writable(path):
                        shutil.copyfile(backup, path); shutil.copystat(backup, path)
                    sidecar = record.get('sidecar')
                    if sidecar:
                        target = Path(str(path) + '.xmp')
                        if sidecar['existed']:
                            original = Path(sidecar['backup'])
                            if not original.resolve().is_relative_to((project.folder / 'backups').resolve()) or digest_file(original) != sidecar['sha256']:
                                raise ValueError('Companion backup verification failed')
                            with temporarily_writable(target):
                                shutil.copyfile(original, target)
                        else:
                            target.unlink(missing_ok=True)
                    from .scanner import media_details
                    details = media_details(path); stat = path.stat()
                    with project.connect() as db:
                        db.execute('UPDATE photos SET sha256=?,size=?,mtime_ns=?,metadata=? WHERE id=?', (digest_file(path), stat.st_size, stat.st_mtime_ns, json.dumps(details['metadata']), photo['id']))
                        db.execute('INSERT OR REPLACE INTO edits VALUES (?,?,?,?,?)',
                                   (photo['id'], json.dumps({'note': photo['values'].get('note', ''), **active['changes']}), photo['version'] + 1, 1, now()))
                elif signature(project, photo) != active['signature']:
                    raise ValueError('Interrupted write needs manual recovery: ' + photo['rel'])
            operation.update(state='reconciled', active=None)
            with project.connect() as db:
                db.execute('UPDATE operations SET data=? WHERE id=?', (json.dumps(operation), operation['id']))
        self.job = None
        return self.status()
