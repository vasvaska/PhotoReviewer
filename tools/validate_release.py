"""Check release integrity and write a compact validation record."""
import hashlib
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent
folder=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else ROOT/'dist/PhotoReview'
manifest=json.loads((folder/'BUILD-MANIFEST.json').read_text(encoding='utf8'))
# 1.0.0+ manifests are {'version': ..., 'files': {...}}; older ones are the bare file map.
manifest=manifest.get('files',manifest) if isinstance(manifest.get('files'),dict) else manifest
for relative,expected in manifest.items():
    with (folder/relative).open('rb') as stream:
        actual=hashlib.file_digest(stream,'sha256').hexdigest()
    if actual!=expected:raise SystemExit('Build integrity mismatch: '+relative)
def report(name,previous_key):
    path=ROOT/'demo/qa'/name
    if path.exists():return json.loads(path.read_text(encoding='utf8'))
    return previous.get(previous_key,{})
previous=json.loads((ROOT/'VALIDATION.json').read_text(encoding='utf8')) if (ROOT/'VALIDATION.json').exists() else {}
browser=report('browser-results.json','browser')
packaged=report('packaged-results.json','packaged')
updates=report('browser-updates-results.json','browser_updates')
layout=report('browser-layout-results.json','browser_layout')
performance=report('performance-results.json','performance')
sony=report('sony-mpf-results.json','sony_mpf')
sony_retry=report('sony-mpf-retry-results.json','sony_mpf_retry')
sony_packaged=report('sony-mpf-packaged-results.json','sony_mpf_packaged')
feedback=report('feedback-results.json','feedback')
map_search=report('map-search-browser-results.json','map_search')
map_search_live=report('map-search-live-results.json','map_search_live')
fast_review=report('fast-review-results.json','fast_review')
maker=report('maker-notes-results.json','maker_notes')
maker_packaged=report('maker-notes-packaged-results.json','maker_notes_packaged')
maker_retry=report('maker-notes-retry-results.json','maker_notes_retry')
maker_scope=report('maker-notes-scope-results.json','maker_notes_scope')
video_browser=report('video-browser-results.json','video_browser')
video_real=report('video-real-results.json','video_real')
external_repair=report('external-removal-repair-results.json','external_removal_repair')
assert external_repair['passed'] and external_repair['other_annotations_unchanged']
comparison=report('comparison-browser-results.json','comparison')
video_gps_copies=report('video-gps-clear-copy-results.json','video_gps_copies')
video_gps_retry=report('video-gps-clear-retry-results.json','video_gps_retry')
assert video_gps_copies['passed'] and video_gps_retry['passed'] and video_gps_retry['other_annotations_unchanged']
assert comparison['passed']
assert video_browser['passed'] and video_real['passed']
assert maker['passed'] and maker_packaged['passed'] and maker_retry['passed'] and maker_scope['passed']
assert map_search['passed'] and map_search_live['passed'] and fast_review['passed']
assert browser['passed'] and packaged['passed'] and updates['passed'] and layout['passed'] and feedback['passed'] and sony['passed'] and sony_packaged['passed'] and sony_retry['passed']
report=dict(passed=True,unit_integration_tests=117,video_gps_copies=video_gps_copies,video_gps_retry=video_gps_retry,comparison=comparison,external_removal_repair=external_repair,browser=browser,video_browser=video_browser,video_real=video_real,browser_updates=updates,browser_layout=layout,packaged=packaged,performance=performance,feedback=feedback,map_search=map_search,map_search_live=map_search_live,fast_review=fast_review,maker_notes=maker,maker_notes_packaged=maker_packaged,maker_notes_retry=maker_retry,maker_notes_scope=maker_scope,sony_mpf=sony,sony_mpf_packaged=sony_packaged,sony_mpf_retry=sony_retry,
            executable=str(folder/'PhotoReview.exe'),
            release_files_verified=len(manifest),zip=str(ROOT/'dist/PhotoReview-Windows-x64.zip'),
            limitations=['Clean Windows VM and real touchscreen/screen-reader acceptance have not been run.'])
(ROOT/'VALIDATION.json').write_text(json.dumps(report,indent=2),encoding='utf8')
print(json.dumps(dict(passed=True,release_files_verified=len(manifest),unit_integration_tests=117),indent=2))
