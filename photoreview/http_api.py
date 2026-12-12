"""Authenticated loopback API and local-only map/media delivery."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import threading
from urllib.parse import parse_qs, urlsplit
from PIL import Image, ImageOps

from . import library, runtime, completion, recovery_delete
from .operations import restore


def choose_folder():
    import tkinter
    from tkinter import filedialog
    root = tkinter.Tk(); root.withdraw(); root.attributes('-topmost', True)
    try:
        return filedialog.askdirectory(parent=root, title='Choose folder', mustexist=True)
    finally:
        root.destroy()


def make_server(application, port=0):
    token = secrets.token_urlsafe(32)
    assets = Path(__file__).parent / 'web'
    preview_locks = {}
    preview_lock_guard = threading.Lock()
    thumbnail_workers = threading.Semaphore(4)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def valid_host(self):
            return self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'

        def send_data(self, status, data, mime='application/json', cache_control='no-store'):
            if mime == 'application/json':
                data = json.dumps(data, ensure_ascii=False).encode('utf8')
            self.send_response(status)
            self.send_header('Content-Type', mime + ('; charset=utf-8' if mime.startswith('text/') else ''))
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', cache_control)
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'strict-origin-when-cross-origin')
            self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' blob: data: https://tile.openstreetmap.org; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'")
            self.end_headers()
            if self.command != 'HEAD':
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

        def send_file(self, path, mime):
            size = path.stat().st_size
            start, end, partial = 0, size - 1, False
            header = self.headers.get('Range')
            if header:
                match = re.fullmatch(r'bytes=(\d*)-(\d*)', header)
                if not match or not any(match.groups()):
                    return self.send_data(416, {'error': 'Invalid byte range'})
                a, b = match.groups()
                if a:
                    start = int(a); end = min(size - 1, int(b)) if b else size - 1
                else:
                    start = max(0, size - int(b))
                if start > end or start >= size:
                    return self.send_data(416, {'error': 'Invalid byte range'})
                partial = True
            self.send_response(206 if partial else 200)
            self.send_header('Content-Type', mime); self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(end - start + 1)); self.send_header('Cache-Control', 'no-store')
            if partial:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.end_headers()
            if self.command != 'HEAD':
                try:
                    with path.open('rb') as stream:
                        stream.seek(start); remaining = end - start + 1
                        while remaining:
                            chunk = stream.read(min(1024 * 1024, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk); remaining -= len(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

        def do_HEAD(self):
            self.do_GET()

        def preview_media(self, project, photo, path, thumbnail, cache_thumbnail=False, playback_ticket=None):
            if photo['media_type'] == 'video' and not thumbnail:
                cache = application.playback.ready(project, photo, playback_ticket) if playback_ticket else application.playback.ensure(project, photo, path)
                return self.send_file(cache, 'video/mp4')
            key = (project.id, photo['id'], photo['sha256'], thumbnail)
            with preview_lock_guard:
                lock = preview_locks.setdefault(key, threading.Lock())
            workers = thumbnail_workers
            with lock, workers:
                if thumbnail:
                    cache = project.folder / 'thumbnails' / (photo['id'] + '-' + photo['sha256'] + '.jpg')
                    if not cache.exists():
                        if photo['media_type'] == 'video':
                            proc = runtime.run([runtime.executable('ffmpeg'), '-nostdin', '-v', 'error', '-i', str(path), '-frames:v', '1', '-vf', 'scale=640:640:force_original_aspect_ratio=decrease', '-f', 'image2pipe', '-vcodec', 'mjpeg', 'pipe:1'], capture_output=True, timeout=45)
                            if proc.returncode or not proc.stdout:
                                raise ValueError('Video preview unavailable')
                            output = proc.stdout
                        else:
                            with Image.open(path) as image:
                                image = ImageOps.exif_transpose(image); image.thumbnail((640, 640))
                                stream = io.BytesIO(); image.convert('RGB').save(stream, format='JPEG', quality=85)
                                output = stream.getvalue()
                        cache.write_bytes(output)
                else:
                    cache = path
            if thumbnail:
                return self.send_data(200, cache.read_bytes(), 'image/jpeg',
                                      'private, max-age=86400, immutable' if cache_thumbnail else 'no-store')
            return self.send_file(cache, 'video/mp4' if photo['media_type'] == 'video' else mimetypes.guess_type(path)[0] or 'application/octet-stream')

        def do_GET(self):
            if not self.valid_host():
                return self.send_data(403, {'error': 'Invalid loopback host'})
            try:
                url = urlsplit(self.path); args = parse_qs(url.query)
                if url.path in ('/', '/app.js', '/layout.js', '/map-location.js', '/place-search.js', '/video-player.js', '/style.css', '/gallery.css', '/workspace.css', '/layout.css', '/theme.css', '/feedback.css', '/feedback.js', '/comparison.css', '/comparison.js') or url.path.startswith('/vendor/'):
                    name = 'index.html' if url.path == '/' else url.path.lstrip('/')
                    path = (assets / name).resolve()
                    if not path.is_relative_to(assets.resolve()) or not path.is_file():
                        return self.send_data(404, {'error': 'Asset unavailable'})
                    mime = 'text/javascript' if path.suffix == '.js' else mimetypes.guess_type(path)[0] or 'application/octet-stream'
                    return self.send_data(200, path.read_bytes(), mime)
                if url.path in ('/api/thumbnail', '/api/media'):
                    with application.lock:
                        project = application.require_project()
                        if args.get('project', [None])[0] != project.id:
                            raise ValueError('Project changed; refresh this window')
                        photo = project.photo(args.get('id', [''])[0])
                        if photo['state'] != 'present':
                            raise ValueError('Resolve this file before previewing')
                    # Source-drive checks may block on a slow disk. They must not
                    # serialize all navigation behind thumbnail requests.
                    path = project.photo_path(photo); stat = path.stat()
                    if (stat.st_size, stat.st_mtime_ns) != (photo['size'], photo['mtime_ns']):
                        raise ValueError('File changed; analyze again')
                    thumbnail = url.path == '/api/thumbnail'
                    versioned = thumbnail and args.get('v', [''])[0] == photo['sha256']
                    return self.preview_media(project, photo, path, thumbnail, versioned, args.get('playback', [None])[0])
                if url.path == '/api/playback/status':
                    with application.lock:
                        project = application.require_project()
                        if args.get('project', [None])[0] != project.id: raise ValueError('Project changed; refresh this window')
                        return self.send_data(200, application.playback.status(project, args.get('ticket', [''])[0]))
                if url.path in ('/api/project/completion', '/api/project/files'):
                    with application.lock:
                        project = application.require_project()
                        if args.get('project', [None])[0] != project.id: raise ValueError('Project changed; refresh this window')
                    result = completion.summary(project) if url.path.endswith('completion') else completion.files(project, args.get('category', [''])[0], args.get('offset', [0])[0], args.get('limit', [100])[0])
                    return self.send_data(200, result)
                with application.lock:
                    if url.path == '/api/state':
                        return self.send_data(200, {**application.state(), 'token': token})
                    project = application.require_project()
                    if args.get('project', [None])[0] != project.id:
                        raise ValueError('Project changed; refresh this window')
                    if url.path == '/api/photos':
                        return self.send_data(200, project.photos(args.get('q', [''])[0], args.get('offset', [0])[0], args.get('limit', [48])[0]))
                    if url.path == '/api/workspace':
                        return self.send_data(200, library.query(project, json.loads(args.get('query', ['{}'])[0])))
                    if url.path == '/api/items':
                        ids = set(args.get('ids', [''])[0].split(','))
                        return self.send_data(200, {'items': [library.public(p) for p in library.view_records(project) if p['id'] in ids]})
                    if url.path == '/api/duplicate':
                        return self.send_data(200, library.duplicate(project, args.get('id', [''])[0]))
                    if url.path == '/api/duplicate-rejections':
                        with project.connect() as db:rejections=library.read_rules(db)
                        return self.send_data(200, {'rejections':rejections})
                    if url.path == '/api/recovery':
                        if not application.operations.active: library.reconcile_external(project)
                        return self.send_data(200, application.operations.status())
                    if url.path == '/api/evidence':
                        relative = Path(args.get('path', [''])[0])
                        target = (project.folder / 'evidence' / relative).resolve()
                        if relative.is_absolute() or not target.is_relative_to((project.folder / 'evidence').resolve()) or not target.is_file() or target.suffix != '.png':
                            raise ValueError('Evidence unavailable')
                        return self.send_data(200, target.read_bytes(), 'image/png')
                self.send_data(404, {'error': 'Unknown endpoint'})
            except (ValueError, OSError, KeyError, TypeError) as exc:
                self.send_data(400, {'error': str(exc)})

        def do_POST(self):
            origin = self.headers.get('Origin')
            expected = f'http://127.0.0.1:{self.server.server_port}'
            if not self.valid_host() or self.headers.get('X-PhotoReview-Token') != token or (origin and origin != expected):
                return self.send_data(403, {'error': 'Invalid local request; refresh the application'})
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 8 * 1024 * 1024:
                    raise ValueError('Invalid request size')
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError('Expected a JSON object')
                route = urlsplit(self.path).path
                if route in ('/api/playback/prepare', '/api/playback/cancel'):
                    with application.lock:
                        project = application.require_project()
                        if payload.get('project_id') != project.id: raise ValueError('Project changed; refresh this window')
                        if route.endswith('cancel'): return self.send_data(200, application.playback.cancel(project, payload.get('ticket')))
                        photo = project.photo(payload.get('id'))
                        if photo['state'] != 'present' or photo['media_type'] != 'video': raise ValueError('Choose an available video')
                    path = project.photo_path(photo); stat = path.stat()
                    if (stat.st_size, stat.st_mtime_ns) != (photo['size'], photo['mtime_ns']): raise ValueError('File changed; analyze again')
                    return self.send_data(200, application.playback.prepare(project, photo, path, payload.get('compatible') is True))
                if route == '/api/places/search':
                    with application.lock:
                        if payload.get('project_id') != application.require_project().id:
                            raise ValueError('Project changed; refresh this window')
                    # Network lookups run outside the application lock.
                    return self.send_data(200, application.place_search.search(payload.get('query'), payload.get('language'), payload.get('offline') is True))
                with application.lock:
                    if route == '/api/project/create':
                        result = application.create(payload['source'], payload.get('folder'), payload.get('name'))
                    elif route == '/api/project/open':
                        result = application.open(payload['folder'])
                    elif route == '/api/pick-folder':
                        result = {'folder': choose_folder()}
                    elif route == '/api/exit':
                        if application.operations and application.operations.active:
                            raise ValueError('Wait for the file operation to finish')
                        result = {'exiting': True}
                        threading.Thread(target=self.server.shutdown, daemon=True).start()
                    else:
                        project = application.require_project()
                        if payload.get('project_id') != project.id:
                            raise ValueError('Project changed; refresh this window')
                        if route == '/api/query':
                            result = library.query(project, payload)
                        elif route == '/api/cluster':
                            result = library.cluster(project, payload)
                        elif route == '/api/selection/range':
                            result = library.range_selection(project, payload)
                        elif route == '/api/scan/cancel' or route == '/api/analyze/cancel':
                            application.analyzer.cancel(); result = {'cancelling': True}
                        elif route == '/api/analyze/start':
                            # Queued behind a running job instead of refused.
                            application.operations.require_reconciled()
                            entry = application.jobs.submit('analysis')
                            result = {'job': entry.get('job_id'), 'queued': entry}
                        elif route == '/api/changes/write':
                            entry = application.jobs.submit('write', payload.get('preview'))
                            if entry['state'] == 'failed':
                                raise ValueError(entry['error'])
                            result = {**(application.operations.job or {}), 'queued': entry} if entry['state'] == 'running' else {'queued': entry}
                        elif route == '/api/jobs/cancel':
                            result = application.jobs.cancel(payload.get('id'))
                        else:
                            application.require_idle(route)
                            if route == '/api/scan/start':
                                application.operations.require_reconciled()
                                result = {'job': application.scanner.start()}
                            elif route == '/api/preferences':
                                project.save_preferences(payload.get('settings'), payload.get('views')); result = project.info()
                            elif route == '/api/project/complete':
                                result = completion.complete(project, payload); application._remember()
                            elif route == '/api/project/recovery/preview':
                                result = completion.preview_recovery_cleanup(project, payload)
                            elif route == '/api/project/recovery/delete':
                                result = completion.remove_recovery_copies(project, payload)
                            elif route == '/api/project/reopen':
                                result = completion.reopen(project); application._remember()
                            elif route == '/api/project/close':
                                result = application.deactivate()
                            elif route == '/api/project/export':
                                result = completion.export(project)
                            elif route == '/api/project/open-folder':
                                result = completion.open_folder(project, payload.get('key'))
                            elif route == '/api/review/note':
                                result = project.save_note(payload['id'], payload['note'], payload['expected_version'])
                            elif route == '/api/review/save':
                                result = library.save(project, payload['updates'])
                            elif route == '/api/selection':
                                result = {'items': library.selection(project, payload)}
                            elif route == '/api/duplicates/keep':
                                result = library.keep(project, payload)
                            elif route == '/api/duplicates/reject':
                                result = library.reject_duplicates(project, payload)
                            elif route == '/api/duplicates/rejections/undo':
                                result = library.undo_duplicate_rejection(project, payload)
                            elif route == '/api/removals/stage':
                                result = library.stage_removal(project, payload)
                            elif route == '/api/changes/cancel':
                                result = library.cancel_pending(project, payload)
                            elif route == '/api/changes/preview':
                                result = application.operations.preview(payload.get('ids'))
                            elif route == '/api/recovery/delete/preview':
                                result = recovery_delete.preview(project, payload)
                            elif route == '/api/recovery/delete':
                                result = recovery_delete.delete(project, payload)
                            elif route == '/api/recovery/restore':
                                result = restore(project, payload['id'])
                            elif route == '/api/recovery/reconcile':
                                result = application.operations.reconcile()
                            elif route == '/api/project/relink':
                                result = project.relink(payload['source'])
                            elif route == '/api/replacement/accept':
                                result = project.resolve_replacement(payload['id'], payload['sha256'])
                            else:
                                return self.send_data(404, {'error': 'Unknown endpoint'})
                self.send_data(200, result)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                self.send_data(400, {'error': str(exc)})

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    return server
