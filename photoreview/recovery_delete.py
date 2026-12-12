"""Explicit, version-bound permanent deletion of recovery copies only."""
import hashlib
import json
from pathlib import Path
import uuid

from .library import is_removed
from .operations import checked_destination, journal
from .project import digest_file, now
from .preservation.photo_access import temporarily_writable

def eligible(record):
    return record.get('state') in ('removed','restored','returned','delete_failed') and bool(record.get('files'))

def _signature(data):return hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()

def _path(project,target):
    path=checked_destination(project.folder,target)
    if not path.resolve().is_relative_to((project.folder/'recovery').resolve()):raise ValueError('Only recovery copies can be permanently deleted')
    return path

def preview(project,payload):
    ids=payload.get('ids')
    if not isinstance(ids,list) or not 1<=len(ids)<=20000 or any(not isinstance(i,str) for i in ids) or len(set(ids))!=len(ids):raise ValueError('Choose distinct recovery items')
    entries=[]
    with project.connect() as db:
        for ident in ids:
            row=db.execute('SELECT data FROM removed WHERE photo_id=?',(ident,)).fetchone()
            if not row:raise ValueError('Recovery item changed; refresh the list')
            record=json.loads(row[0])
            if not eligible(record):raise ValueError('No recovery copies are available to delete')
            files=[]
            for f in record['files']:
                path=_path(project,f['target'])
                try:stat=path.stat()
                except FileNotFoundError:stat=None
                files.append(dict(target=f['target'],sha256=f['sha256'],exists=stat is not None,bytes=stat.st_size if stat else 0,mtime_ns=stat.st_mtime_ns if stat else None))
            entries.append(dict(id=ident,rel=record['rel'],signature=_signature(record),files=files))
        data=dict(id=uuid.uuid4().hex,kind='recovery-delete',entries=entries,files=sum(f['exists'] for e in entries for f in e['files']),bytes=sum(f['bytes'] for e in entries for f in e['files']))
        db.execute('INSERT INTO previews VALUES (?,?)',(data['id'],json.dumps(data)))
    return data

def delete(project,payload,completed_only=False):
    if payload.get('confirm') is not True:raise ValueError('Confirm permanent deletion of the recovery copies')
    with project.lock:
        with project.connect() as db:
            row=db.execute('SELECT data FROM previews WHERE id=?',(payload.get('preview'),)).fetchone()
            if not row:raise ValueError('Deletion review expired; review the recovery files again')
            plan=json.loads(row[0])
            if plan.get('kind')!='recovery-delete':raise ValueError('Choose a recovery deletion review')
            if completed_only and 'completion_revision' not in plan:raise ValueError('Review the completed project recovery files first')
            if 'completion_revision' in plan:
                revision=db.execute('SELECT COALESCE(MAX(seq),0) FROM audit').fetchone()[0]
                completed=db.execute("SELECT value FROM meta WHERE key='completed'").fetchone()
                if not completed or revision!=plan['completion_revision']:raise ValueError('Project changed; review completed project cleanup again')
            records={}
            # Check every item before deleting any file.
            for entry in plan['entries']:
                stored=db.execute('SELECT data FROM removed WHERE photo_id=?',(entry['id'],)).fetchone()
                if not stored or _signature(json.loads(stored[0]))!=entry['signature']:raise ValueError('Recovery changed; review deletion again')
                records[entry['id']]=json.loads(stored[0])
                for f in entry['files']:
                    path=_path(project,f['target'])
                    if path.exists():
                        stat=path.stat()
                        if not f['exists'] or (stat.st_size,stat.st_mtime_ns)!=(f['bytes'],f['mtime_ns']) or digest_file(path)!=f['sha256']:raise ValueError('Recovery copy changed; nothing was deleted')
                    elif f['exists']:raise ValueError('Recovery copy disappeared; review deletion again')
            db.execute('DELETE FROM previews WHERE id=?',(plan['id'],))
        deleted=0
        for entry in plan['entries']:
            data=records[entry['id']]
            source_removed=data.get('source_removed',is_removed(data))
            data.update(state='deleting',source_removed=source_removed,error='');journal(project,entry['id'],data)
            try:
                for f in data['files']:
                    path=_path(project,f['target'])
                    if path.exists():
                        if digest_file(path)!=f['sha256']:raise ValueError('Recovery copy changed; remaining copies were kept')
                        with temporarily_writable(path):path.unlink()
                        deleted+=1
                    f['deleted']=True;journal(project,entry['id'],data)
                data.update(state='purged',deleted_at=now());journal(project,entry['id'],data)
            except Exception as error:
                data.update(state='delete_failed',error='Permanent deletion stopped: '+str(error));journal(project,entry['id'],data)
                raise ValueError(f'{deleted} recovery files deleted. '+data['error']) from error
        with project.connect() as db:
            project.audit(db,'recovery-deleted',dict(ids=[e['id'] for e in plan['entries']],files=deleted));db.execute('DELETE FROM previews')
    return dict(deleted=deleted,items=len(plan['entries']))





