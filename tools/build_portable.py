"""Build a self-contained Windows folder bundle and ZIP from local tools."""
import hashlib
import importlib.util
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile
import importlib.metadata
import uuid
import argparse

ROOT = Path(__file__).resolve().parent.parent
__version__ = re.search(r"__version__ = '([^']+)'", (ROOT / 'photoreview/__init__.py').read_text(encoding='utf8')).group(1)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools/build-deps'))
from photoreview import runtime


def copy_distribution():
    destination = ROOT / 'build/tool-distributions'
    destination.mkdir(parents=True, exist_ok=True)
    exif = Path(runtime.executable('exiftool'))
    target = destination / 'exiftool'; target.mkdir(exist_ok=True)
    shutil.copy2(exif, target / 'exiftool.exe')
    companion = exif.parent / 'exiftool_files'
    if not companion.is_dir():
        raise RuntimeError('Complete ExifTool distribution is required')
    shutil.copytree(companion, target / companion.name, dirs_exist_ok=True)
    tess = Path(runtime.executable('tesseract')).parent
    shutil.copytree(tess, destination / 'tesseract', dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('*uninstall*'))
    for name in ('ffmpeg', 'ffprobe'):
        tool = Path(runtime.executable(name)); shutil.copy2(tool, destination / tool.name)
    notices = destination / 'notices'; notices.mkdir(exist_ok=True)
    ffmpeg_root = Path(runtime.executable('ffmpeg')).parent.parent
    for path in ffmpeg_root.iterdir():
        if path.is_file() and ('license' in path.name.lower() or 'readme' in path.name.lower() or 'copying' in path.name.lower()):
            shutil.copy2(path, notices / ('ffmpeg-' + path.name))
    # Source, executable, and accompanying legal material are shipped together.
    (notices / 'THIRD-PARTY.txt').write_text(
        'Python: https://docs.python.org/3/license.html\n'
        'Pillow: https://github.com/python-pillow/Pillow/blob/main/LICENSE\n'
        'ExifTool: https://exiftool.org/ (Perl artistic/GPL; complete companion distribution included)\n'
        'Tesseract: https://github.com/tesseract-ocr/tesseract (Apache-2.0; distribution and tessdata included)\n'
        'FFmpeg: https://ffmpeg.org/legal.html (see bundled FFmpeg license and build information)\n'
        'FFmpeg source: https://www.gyan.dev/ffmpeg/builds/\n'
        'Leaflet: https://github.com/Leaflet/Leaflet/blob/main/LICENSE\n'
        'Natural Earth: https://www.naturalearthdata.com/about/terms-of-use/ (public domain)\n', encoding='utf8')
    python_license = Path(sys.base_prefix) / 'LICENSE.txt'
    if python_license.is_file():
        shutil.copy2(python_license, notices / 'Python-LICENSE.txt')
    for package in ('Pillow', 'numpy'):
        distribution = importlib.metadata.distribution(package)
        for item in distribution.files or []:
            if 'license' in str(item).casefold() and distribution.locate_file(item).is_file():
                shutil.copy2(distribution.locate_file(item), notices / (package + '-' + Path(item).name))
    leaflet_license = ROOT / 'photoreview/web/vendor/leaflet/LICENSE'
    if leaflet_license.is_file():
        shutil.copy2(leaflet_license, notices / 'Leaflet-LICENSE.txt')
    return destination


def deploy(source, destination):
    """Replace release files only; never delete or package a user's projects/state."""
    source, destination = Path(source).resolve(), Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    files = sorted((p for p in source.rglob('*') if p.is_file()),
                   key=lambda p: (p.name == 'BUILD-MANIFEST.json', p.name == 'PhotoReview.exe', str(p)))
    for item in files:
        relative = item.relative_to(source)
        if relative.parts[0].casefold() in {'projects', 'user-data', 'backups', 'recovery'}:
            raise ValueError('Release source must not contain user data')
        target = destination / relative
        if not target.resolve().is_relative_to(destination):
            raise ValueError('Release destination escaped its folder')
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + '.update-' + uuid.uuid4().hex)
        try:
            shutil.copy2(item, temporary)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, default=ROOT / 'dist/PhotoReview',
                        help='Application folder to update; use a separate folder while the current app is running.')
    args = parser.parse_args()
    if not importlib.util.find_spec('PyInstaller'):
        raise SystemExit('Install the build dependency into tools/build-deps: python -m pip install --target tools/build-deps pyinstaller')
    tools = copy_distribution()
    import PyInstaller.__main__
    PyInstaller.__main__.run([
        '--noconfirm', '--clean', '--onedir', '--name', 'PhotoReview',
        '--distpath', str(ROOT / 'build/frozen'), '--workpath', str(ROOT / 'build/pyinstaller'),
        '--specpath', str(ROOT / 'build'), '--paths', str(ROOT),
        '--add-data', str(ROOT / 'photoreview/web') + ';photoreview/web',
        '--add-data', str(tools) + ';tools', '--collect-all', 'PIL',
        str(ROOT / 'tools/launch.py')])
    folder = ROOT / 'build/frozen/PhotoReview'
    shutil.copy2(ROOT / 'README.md', folder / 'README.md')
    shutil.copy2(ROOT / 'USER-GUIDE.md', folder / 'USER-GUIDE.md')
    manifest = {}
    for item in folder.rglob('*'):
        if item.is_file():
            with item.open('rb') as stream:
                manifest[item.relative_to(folder).as_posix()] = hashlib.file_digest(stream, 'sha256').hexdigest()
    (folder / 'BUILD-MANIFEST.json').write_text(json.dumps({'version': __version__, 'files': manifest}, indent=2), encoding='utf8')
    archive = ROOT / 'dist/PhotoReview-Windows-x64.zip'
    archive.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for item in folder.rglob('*'):
            if item.is_file():
                bundle.write(item, Path('PhotoReview') / item.relative_to(folder))
    installed = args.destination.resolve()
    deploy(folder, installed)
    print(json.dumps({'executable': str(installed / 'PhotoReview.exe'), 'zip': str(archive), 'files': len(manifest)}, indent=2))


if __name__ == '__main__':
    main()
