"""Portable executable and asset discovery. No machine paths in packaged builds."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile


def asset_root():
    return Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))


def executable(name, required=True):
    suffix = '.exe' if os.name == 'nt' else ''
    roots = [asset_root() / 'tools', Path(__file__).resolve().parent.parent / 'tools' / 'bin']
    for root in roots:
        for candidate in (root / (name + suffix), root / name / (name + suffix)):
            if candidate.is_file():
                return str(candidate)
    if not getattr(sys, 'frozen', False):
        found = shutil.which(name)
        if found:
            return found
        # Development fallback only; releases must contain their own tools.
        candidate = {'exiftool': Path('C:/Program Files/digiKam/exiftool.exe'),
                     'tesseract': Path('C:/Program Files/Tesseract-OCR/tesseract.exe')}.get(name)
        if candidate and candidate.is_file():
            return str(candidate)
    if required:
        raise ValueError(f'{name} is missing. Extract the complete Photo Review ZIP again.')
    return None


def run(command, **kwargs):
    return subprocess.run(command, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), **kwargs)


def run_exif(arguments):
    # Argument files preserve Unicode and avoid Windows command-line limits.
    with tempfile.TemporaryDirectory(prefix='photoreview-exif-') as folder:
        args = Path(folder) / 'arguments.txt'
        with args.open('w', encoding='utf-8', newline='\n') as stream:
            for argument in ['-charset', 'filename=UTF8', *map(str, arguments)]:
                if '\n' in argument or '\r' in argument:
                    raise ValueError('Metadata values cannot contain line breaks')
                stream.write(argument + '\n')
        return run([executable('exiftool'), '-@', str(args)], capture_output=True, timeout=120)


def exif_read(path):
    result = run_exif(['-j', '-G1', '-s', '-n', '-struct', str(path)])
    if result.returncode:
        raise ValueError(result.stderr.decode('utf-8', errors='replace')[-800:])
    values = json.loads(result.stdout)[0]
    if 'ExifTool:Error' in values:
        raise ValueError(str(values['ExifTool:Error']))
    return {key: value for key, value in values.items() if key != 'SourceFile'}


def dependencies():
    return {name: bool(executable(name, required=False))
            for name in ('exiftool', 'tesseract', 'ffmpeg', 'ffprobe')}
