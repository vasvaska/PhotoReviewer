"""Project handoff: pending work, storage inventory, and an explicit completion."""
import csv
import io
import json
import os
import uuid
from pathlib import Path

from . import library, recovery_delete
from .project import atomic_json, is_link, now

LOCATIONS = {'library': '', 'project': '', 'recovery': 'recovery', 'backups': 'backups/originals', 'report': 'completion'}

def location(project, key):
    if key not in LOCATIONS:
        raise ValueError('Unknown project folder')
    return project.source if key == 'library' else project.folder / LOCATIONS[key]

def open_folder(project, key):
    path=location(project,key)
    if not path.is_dir() or is_link(path):
        raise ValueError('Folder is unavailable')
    if os.name != 'nt':
        raise ValueError('Open the folder using its displayed path')
    os.startfile(str(path))
    return dict(opened=str(path))

def _tree(root):
    """List storage without following links or reading photo contents."""
    result=[];issues=[];pending=[root]
    while pending:
        folder=pending.pop()
        if not folder.exists():continue
        if is_link(folder):issues.append(str(folder));continue
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    stat=entry.stat(follow_symlinks=False)
                    if entry.is_symlink() or getattr(stat,'st_file_attributes',0)&0x400:
                        issues.append(entry.path);continue
                    if entry.is_dir(follow_symlinks=False):pending.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):result.append(dict(path=entry.path,bytes=stat.st_size))
        except OSError:issues.append(str(folder))
    return result,issues

def _state(project):
    photos=library.records(project)
    with project.connect() as db:
        removed={r[0]:json.loads(r[1]) for r in db.execute('SELECT * FROM removed')}
        groups=[json.loads(r[0]) for r in db.execute('SELECT data FROM duplicate_groups')]
        decisions=[json.loads(r[0]) for r in db.execute('SELECT data FROM duplicate_decisions')]
        jobs=[json.loads(r[0]) for r in db.execute('SELECT data FROM operations ORDER BY rowid')]
        interrupted=any(j.get('state')=='interrupted' for j in jobs)
        completed=db.execute("SELECT value FROM meta WHERE key='completed'").fetchone()
        revision=db.execute('SELECT COALESCE(MAX(seq),0) FROM audit').fetchone()[0]
    write_status={}
    for job in jobs:
        for item in job.get('results',[]):
            if item.get('kind')=='write':write_status[item['id']]=item.get('status')
    kept=[p for p in photos if not p['removed']]
    pending=sum(bool(p['changes']) and not p['marked'] for p in kept)
    removals=sum(bool(p['marked']) for p in kept)
    available={p['id'] for p in kept if not p['marked']}
    matches={ident for g in groups if len(available.intersection(g['ids']))>1 for ident in available.intersection(g['ids'])}
    problem=sum(bool(p['error']) or p['state']!='present' for p in kept)
    interrupted=interrupted or any(r['state'] in ('moving','copied','restoring','deleting') for r in removed.values())
    blockers=[]
    if pending:blockers.append(dict(kind='writes',count=pending,text=f'{pending} metadata edits to write'))
    if removals:blockers.append(dict(kind='removals',count=removals,text=f'{removals} queued removals'))
    if interrupted:blockers.append(dict(kind='recovery',count=1,text='Interrupted operation needs recovery'))
    if problem:blockers.append(dict(kind='files',count=problem,text=f'{problem} changed, missing, or unreadable files'))
    return dict(photos=photos,kept=kept,write_status=write_status,removed=removed,decisions=decisions,blockers=blockers,revision=revision,
                completed=json.loads(completed[0]) if completed else None,
                counts=dict(kept=len(kept),pending=pending,removals=removals,duplicates=len(matches),
                            no_date=sum(not p['values']['date'] for p in kept),no_gps=sum(not p['values']['latitude'] or not p['values']['longitude'] for p in kept)))

def _journal_status(project):
    path=project.folder/'backups/apply_journal.jsonl'
    try:stat=path.stat()
    except OSError:return {}
    key=(stat.st_size,stat.st_mtime_ns);cached=getattr(project,'_completion_journal',None)
    if cached and cached[0]==key:return cached[1]
    statuses={}
    try:
        with path.open(encoding='utf8') as stream:
            for line in stream:
                try:record=json.loads(line)
                except ValueError:continue
                ident=record.get('id')
                if not ident:continue
                verified=record.get('status')=='applied' and any(record.get(k) for k in ('verifiedPixelIdentical','verifiedEncodedImageIdentical','verifiedEncodedMediaIdentical'))
                statuses[ident]='verified' if verified else record.get('status','unverified')
    except OSError:return {}
    project._completion_journal=(key,statuses)
    return statuses

def inventory(project):
    library.reconcile_external(project)
    state=_state(project);rows=[];issues=[]
    photo_paths={p['rel'].replace('\\','/').casefold():p['id'] for p in state['photos']}
    by_path={};dupes={ident for d in state['decisions'] for ident in d.get('remove',[])}
    for ident,record in state['removed'].items():
        for entry in record.get('files',[]):
            relative=Path(entry.get('target',''))
            if relative.is_absolute() or '..' in relative.parts:issues.append(str(relative));continue
            by_path[str((project.folder/relative).absolute()).casefold()]=(ident,record,entry)
    for photo in state['kept']:
        relative=Path(photo['rel'])
        if relative.is_absolute() or '..' in relative.parts:issues.append(photo['rel']);continue
        path=project.source/relative
        try:
            stat=path.stat()
            changed=(stat.st_size,stat.st_mtime_ns)!=(photo['size'],photo['mtime_ns'])
            if changed:issues.append(str(path))
            rows.append(dict(category='library',path=str(path),bytes=stat.st_size,photo_id=photo['id'],status='Changed' if changed else 'Keep',rel=photo['rel']))
        except OSError:issues.append(str(path))
        companion=Path(str(path)+'.xmp')
        if companion.is_file():rows.append(dict(category='library',path=str(companion),bytes=companion.stat().st_size,photo_id=photo['id'],status='Keep with media',rel=photo['rel']+'.xmp'))
    for category in ('recovery','backups'):
        files,problems=_tree(location(project,category));issues.extend(problems)
        for entry in files:
            ident,record,detail=by_path.get(str(Path(entry['path']).absolute()).casefold(),('',{},{}))
            if category=='backups':
                relative=Path(entry['path']).relative_to(location(project,category))
                original='/'.join(relative.parts[1:]).casefold()
                ident=photo_paths.get(original) or photo_paths.get(original[:-4] if original.endswith('.xmp') else '', '')
            status='Pre-edit backup' if category=='backups' else 'Recovery copy'
            if category=='recovery':
                status='Restored copy retained' if record.get('state')=='restored' else 'Removed duplicate' if ident in dupes or record.get('reason')=='duplicate' else 'Removed file' if record.get('state')=='removed' else status
            rows.append(dict(category=category,**entry,photo_id=ident,status=status,rel=str(Path(entry['path']).relative_to(location(project,category)))))
    if issues and not any(b['kind']=='files' for b in state['blockers']):state['blockers'].append(dict(kind='files',count=len(issues),text=f'{len(issues)} unavailable or changed storage items'))
    original_backups=[r for r in rows if r['category']=='backups']
    recovery_ids={ident for ident,record in state['removed'].items() if recovery_delete.eligible(record)}
    recovery_rows=[r for r in rows if r['category']=='recovery' and r['photo_id'] in recovery_ids]
    recovery_cleanup=dict(ids=sorted({r['photo_id'] for r in recovery_rows}),files=len(recovery_rows),bytes=sum(r['bytes'] for r in recovery_rows),eligible=bool(recovery_rows) and not state['blockers'])
    if any(r['photo_id'] and r['photo_id'] not in state['write_status'] for r in original_backups):
        for ident,status in _journal_status(project).items():state['write_status'].setdefault(ident,status)
    unverified=sum(state['write_status'].get(r['photo_id'])!='verified' for r in original_backups)
    cleanup=dict(path=str(location(project,'backups')),files=len(original_backups),bytes=sum(r['bytes'] for r in original_backups),unverified_files=unverified,eligible=bool(original_backups) and not state['blockers'] and not unverified)
    folders=[]
    descriptions={
        'library':('Edited library','Keep photos/videos and their .xmp companions together. After moving the library, use Settings → Relink.'),
        'recovery':('Removed files','Remove recovery copies from the drive after completion, or keep them to retain Restore.'),
        'backups':('Original backups','Writes verified. Manually delete this folder in File Explorer when ready.' if cleanup['eligible'] else 'Pre-edit originals. Finish and verify writes before manually deleting these copies.'),
        'project':('Project archive','Close the project, then move this entire folder. Open existing project at its new location. Keep the edited library separate.'),
    }
    for key,(title,guidance) in descriptions.items():
        members=[r for r in rows if r['category']==key]
        folders.append(dict(key=key,title=title,path=str(location(project,key)),exists=location(project,key).is_dir(),files=len(members),bytes=sum(r['bytes'] for r in members),guidance=guidance))
    result=dict(project_id=project.id,name=project.name,generated=now(),revision=state['revision'],completed=state['completed'],counts=state['counts'],blockers=state['blockers'],folders=folders,issues=issues,
                backup_cleanup=cleanup,recovery_cleanup=recovery_cleanup,report_folder=str(location(project,'report')),report_exists=location(project,'report').is_dir(),archive_guidance='Archive the whole project folder while it is closed. Keep recovery with the project for Restore. After successful verified writes, original backups may be deleted manually. Duplicate candidates still in the library are not approved extras.')
    return result,rows

def summary(project):
    result,rows=inventory(project)
    # Per-project snapshot for paged file lists; callers explicitly refresh inventory.
    project._completion_inventory=(result,rows)
    return result

def files(project,category,offset=0,limit=100):
    if category not in ('library','recovery','backups'):raise ValueError('Unknown file category')
    offset=max(0,int(offset));limit=min(200,max(1,int(limit)))
    cached=getattr(project,'_completion_inventory',None)
    if not cached:summary(project);cached=project._completion_inventory
    rows=sorted((r for r in cached[1] if r['category']==category),key=lambda r:r['path'].casefold())
    return dict(items=rows[offset:offset+limit],total=len(rows),offset=offset,limit=limit)

def _text(path,text,encoding):
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temporary.open('x',encoding=encoding,newline='') as stream:stream.write(text)
        os.replace(temporary,path)
    finally:temporary.unlink(missing_ok=True)

def _export(project,result,rows):
    folder=location(project,'report');folder.mkdir(parents=True,exist_ok=True)
    if is_link(folder):raise ValueError('Report folder must not be a link')
    atomic_json(folder/'summary.json',result)
    stream=io.StringIO(newline='');writer=csv.DictWriter(stream,fieldnames=['category','status','path','rel','bytes','photo_id']);writer.writeheader()
    for row in rows:writer.writerow({k:("'"+str(v) if isinstance(v,str) and v.startswith(('=','+','-','@','\t','\r')) else v) for k,v in row.items()})
    _text(folder/'files.csv',stream.getvalue(),'utf-8-sig')
    guide=[result['name'],f"Generated: {result['generated']}",'',result['archive_guidance'],'']
    if result['backup_cleanup']['eligible']:guide.extend(['MANUAL BACKUP CLEANUP','Writes verified. You may manually delete this original-backup folder:',result['backup_cleanup']['path'],'Keep the recovery folder and edited library.',''])
    for item in result['folders']:guide.extend([item['title'],item['path'],item['guidance'],''])
    _text(folder/'READ-ME.txt','\n'.join(guide),'utf8')
    return dict(folder=str(folder),files=[str(folder/name) for name in ('summary.json','files.csv','READ-ME.txt')])

def export(project):
    result,rows=inventory(project);return _export(project,result,rows)

def preview_recovery_cleanup(project,payload):
    with project.lock:
        result,_=inventory(project)
        if not result['completed']:raise ValueError('Complete the project before removing its recovery copies')
        if result['blockers']:raise ValueError('Resolve project issues before removing recovery copies')
        if payload.get('revision')!=result['revision']:raise ValueError('Project changed; refresh completion review')
        ids=result['recovery_cleanup']['ids']
        if not ids:raise ValueError('No recovery copies remain to remove')
        plan=recovery_delete.preview(project,dict(ids=ids))
        plan['completion_revision']=result['revision']
        with project.connect() as db:db.execute('UPDATE previews SET data=? WHERE id=?',(json.dumps(plan),plan['id']))
        return plan

def remove_recovery_copies(project,payload):
    result=recovery_delete.delete(project,payload,completed_only=True)
    # Keep the exported handoff inventory in sync with this explicit cleanup.
    try:result['report']=export(project)
    except (OSError,ValueError) as error:result['report_error']='Files removed. Report update failed: '+str(error)
    return result

def complete(project,payload):
    result,rows=inventory(project)
    if result['blockers']:raise ValueError('Finish pending changes and resolve storage issues before completing')
    if payload.get('revision')!=result['revision']:raise ValueError('Project changed; refresh completion review')
    if result['counts']['duplicates'] and payload.get('keep_duplicates') is not True:
        raise ValueError('Confirm that remaining duplicate candidates should stay in the library')
    with project.lock,project.connect() as db:
        if db.execute('SELECT COALESCE(MAX(seq),0) FROM audit').fetchone()[0]!=result['revision']:
            raise ValueError('Project changed; refresh completion review')
        record=dict(at=now(),counts=result['counts'],kept_duplicate_candidates=result['counts']['duplicates'])
        result['completed']=record;exported=_export(project,result,rows)
        db.execute("INSERT OR REPLACE INTO meta VALUES ('completed',?)",(json.dumps(record),))
        project.audit(db,'project-completed',record)
    return dict(completed=record,report=exported)

def reopen(project):
    with project.lock,project.connect() as db:
        db.execute("DELETE FROM meta WHERE key='completed'");project.audit(db,'project-reopened',{})
    return dict(completed=None)














