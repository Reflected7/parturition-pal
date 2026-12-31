#!/usr/bin/env python3
"""USV recording provenance, accepted-call export and explicit final cleanup.
Python standard library only. Never deletes outside the selected analysis run.
"""
import argparse
import csv
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import wave
from datetime import datetime, timedelta
from pathlib import Path

ACCEPTED = {'accepted', 'accept', 'real', 'yes', 'true'}
REJECTED = {'rejected', 'reject', 'no', 'false'}
MANIFEST = 'Logs/recording_manifest.json'
FINAL = 'Candidate_Review/ACCEPTED_CALLS.csv'
STATE = 'Logs/accepted_export_state.json'
OUTPUT_FOLDER = 'Candidate_Review/Analysis_Output'
IMAGE_FOLDER = 'Candidate_Review/Accepted_Call_Images'
SUMMARY = 'Candidate_Review/ACCEPTED_CALL_SUMMARY.docx'
EXTRA = ['CallID', 'OriginalSourceAudioFile', 'SourceSegments', 'SourceSegmentStart_s',
         'RecordingStartDateTime', 'CallDateTime', 'CallClockTime', 'ClockTimeBasis']
FIELDS = ['AcceptedCallNumber', 'CallID', 'SourceAudioFile', 'SourceSegments',
          'CallDateTime', 'CallClockTime', 'Start_mmss', 'Start_s', 'SourceSegmentStart_s',
          'LowFreq_kHz', 'HighFreq_kHz', 'Duration_ms', 'CenterFreq_kHz', 'Bandwidth_kHz',
          'ScreenshotFile', 'RecordingStartDateTime', 'ClockTimeBasis', 'AnalysisAudioFile',
          'Score', 'ReviewDecision', 'ReviewNotes']
FIELDS += ['AudioProvenance', 'AnalysisAudioRelativePath']


def fail(message):
    raise ValueError(message)


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=str(path.parent), prefix='.' + path.name + '.')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def save_json(path, obj):
    atomic_text(path, json.dumps(obj, indent=2) + '\n')


def read_csv(path):
    with Path(path).open(newline='', encoding='utf-8-sig') as f:
        r = csv.DictReader(f)
        return r.fieldnames or [], list(r)


def write_csv(path, fields, rows):
    import io
    f = io.StringIO(newline='')
    w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
    w.writeheader()
    w.writerows(rows)
    atomic_text(path, f.getvalue())


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dialog(script, *args):
    result = subprocess.run(['osascript', '-e', script, *map(str, args)],
                            capture_output=True, text=True)
    if result.returncode:
        fail('Cancelled, or macOS dialog could not be displayed. No cleanup performed.')
    return result.stdout.strip()


def ask_start():
    value = dialog('''display dialog "The original segment start time could not be determined reliably. Enter the LOCAL clock date/time at the beginning of the FIRST audio segment in this analysis (not an earlier missing segment)." default answer "YYYY-MM-DD HH:MM:SS" buttons {"Cancel", "Continue"} default button "Continue"
text returned of result''')
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        fail('Use YYYY-MM-DD HH:MM:SS, optionally with fractional seconds.')


def timestamp(name):
    m = re.match(r'^(20\d{6})[_-](\d{6})(?:_(\d{6})(?=_mic))?', name, re.I)
    if not m:
        return None
    try:
        dt = datetime.strptime(m[1] + m[2], '%Y%m%d%H%M%S')
        return dt.replace(microsecond=int(m[3] or 0))
    except ValueError:
        return None


def iso(dt):
    return dt.isoformat(sep=' ', timespec='milliseconds')


def safe_file(root, relative):
    root = Path(root).resolve()
    p = root / relative
    if p.is_symlink() or root not in p.resolve().parents:
        fail('Unsafe path in recording provenance: ' + str(p))
    return p


def inspect_segments(files):
    indexed = []
    for p in files:
        if p.is_symlink():
            fail('Symbolic-link audio is not supported: ' + str(p))
        m = re.search(r'_(\d+)\.wav$', p.name, re.I)
        if not m:
            fail('Expected a numbered original segment, not a concatenated WAV: ' + p.name)
        indexed.append((int(m[1]), p))
    if not indexed:
        fail('No original WAV segments found.')
    indexed.sort(key=lambda item: item[0])
    indices = [i for i, _ in indexed]
    if indices != list(range(indices[0], indices[-1] + 1)):
        fail('Missing or duplicate segment numbers. Process one recording/microphone at a time.')
    mic_ids = set()
    for _, p in indexed:
        m = re.search(r'_mic[^_]+_([^_]+)_\d+\.wav$', p.name, re.I)
        if m:
            mic_ids.add(m[0].rsplit('_', 1)[0])
    if len(mic_ids) > 1:
        fail('More than one microphone identity found. Process one recording/microphone at a time.')
    segments = []
    offset = 0
    for i, p in indexed:
        with wave.open(str(p), 'rb') as w:
            sr, ch, width, frames = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        if (sr, ch, width) != (384000, 1, 2) or frames <= 0:
            fail('Expected nonempty 384000-Hz mono 16-bit PCM: ' + p.name)
        if p.stat().st_size < frames * ch * width:
            fail('Truncated WAV file: ' + p.name)
        segments.append(dict(index=i, filename=p.name, frames=frames, sample_rate=sr,
                             channels=ch, bits=width*8, start_sample=offset,
                             duration_s=frames/sr, size_bytes=p.stat().st_size,
                             raw_path='Raw_Audio_Files/' + p.name))
        offset += frames
    parsed = [timestamp(p.name) for _, p in indexed]
    if all(t is not None for t in parsed) and len(set(parsed)) > 1:
        if any(b <= a for a, b in zip(parsed, parsed[1:])):
            fail('Filename clock times go backwards. Check the original recording timestamps.')
        starts = parsed
        basis = 'Individual source filename timestamps; recorder local time, timezone unspecified'
    elif all(t is not None for t in parsed) and indices[0] == 0:
        starts = [parsed[0] + timedelta(seconds=s['start_sample']/384000) for s in segments]
        basis = 'Shared session filename timestamp + elapsed samples; assumes continuous recording; recorder local time'
    else:
        first = ask_start()
        starts = [first + timedelta(seconds=s['start_sample']/384000) for s in segments]
        basis = 'User-entered first retained segment start + elapsed samples; assumes continuous recording; local time'
    for s, dt in zip(segments, starts):
        s['clock_start'] = dt.isoformat(sep=' ', timespec='microseconds')
    return dict(version=1, sample_rate=384000, total_samples=offset,
                recording_start=segments[0]['clock_start'], clock_time_basis=basis,
                segments=segments)


def save_manifest(run, data):
    save_json(run / MANIFEST, data)
    fields = ['index','filename','duration_s','sample_rate','channels','bits','start_sample','clock_start','size_bytes','raw_path','frames']
    import io
    f = io.StringIO(newline='')
    w = csv.DictWriter(f, fieldnames=fields, delimiter='\t')
    w.writeheader()
    w.writerows(data['segments'])
    atomic_text(run / 'Logs/segment_manifest_with_clock.tsv', f.getvalue())


def prepare(input_dir, sorted_path, concat_path, manifest_path):
    files = [p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() == '.wav']
    data = inspect_segments(files)
    by_name = {p.name: p for p in files}
    ordered = [by_name[s['filename']].resolve() for s in data['segments']]
    if any('\n' in str(p) or '\r' in str(p) for p in ordered):
        fail('Audio paths cannot contain newlines.')
    atomic_text(sorted_path, ''.join(str(p) + '\n' for p in ordered))
    atomic_text(concat_path, ''.join("file '" + str(p).replace("'", "'\\''") + "'\n" for p in ordered))
    save_json(manifest_path, data)
    print(f"Validated {len(ordered)} original segments, indices {data['segments'][0]['index']} to {data['segments'][-1]['index']}.")


def load_manifest(run, legacy=True):
    path = run / MANIFEST
    if path.is_file():
        return json.loads(path.read_text())
    if not legacy:
        fail('Recording manifest missing.')
    # Older completed runs retained original segments here. Reconstruct before cleanup.
    raw = run / 'Raw_Audio_Files'
    originals = [p for p in raw.glob('*') if p.is_file() and p.suffix.lower() == '.wav']
    if not originals:
        info_path = run / 'Logs/concatenated_audio_info.json'
        if not info_path.is_file():
            fail('No original WAV segments found. Run the updated Step 4 to export from the concatenated recording.')
        info = json.loads(info_path.read_text())
        p = safe_file(run, info['relative_path'])
        fs, frames, channels, bits = (int(info[k]) for k in ('sample_rate','frames','channels','bits'))
        if (fs, channels, bits) != (384000, 1, 16) or frames <= 0:
            fail('Expected nonempty 384000-Hz mono 16-bit concatenated audio.')
        if not p.is_file() or p.stat().st_size != int(info['size_bytes']) or p.stat().st_size < frames*2:
            fail('Concatenated WAV is missing, changed, or truncated.')
        data = dict(version=2, mode='concatenated_only', sample_rate=fs, total_samples=frames,
                    recording_start=None, clock_time_basis='Recording start clock time unavailable; elapsed times only',
                    audio_relative_path=info['relative_path'], audio_filename=p.name,
                    segments=[dict(index=0,filename=p.name,frames=frames,sample_rate=fs,
                      channels=channels,bits=bits,start_sample=0,duration_s=frames/fs,
                      size_bytes=p.stat().st_size,raw_path=info['relative_path'],clock_start=None)])
    else:
        data = inspect_segments(originals)
    save_manifest(run, data)
    return data


def number(row, name):
    try:
        value = float(row[name])
        if not math.isfinite(value):
            raise ValueError()
        return value
    except (KeyError, ValueError, TypeError):
        fail('Missing/invalid numeric value for ' + name)


def locate(row, data):
    start = number(row, 'Start_s')
    duration = number(row, 'Duration_ms') / 1000
    fs = data['sample_rate']
    if start < 0 or duration <= 0 or (start + duration)*fs > data['total_samples'] + 1:
        fail('Call lies outside the original recording.')
    # CSV exports can round sample times by a tiny fraction of one sample.
    a = int(round(start * fs))
    b = max(a + 1, int(math.ceil((start + duration) * fs - 1e-4)))
    segments = [s for s in data['segments'] if s['start_sample'] < b and s['start_sample'] + s['frames'] > a]
    if not segments:
        fail('Cannot map a call to its original segments.')
    segment = segments[0]
    offset = start - segment['start_sample']/fs
    dt = (datetime.fromisoformat(segment['clock_start']) + timedelta(seconds=offset)
          if segment.get('clock_start') else None)
    return segments, offset, dt


def enrich_rows(rows, data):
    used = set()
    for i, row in enumerate(rows, 1):
        call_id = row.get('CallID') or f'Call_{i:06d}'
        if not re.fullmatch(r'Call_[A-Za-z0-9_-]+', call_id) or call_id in used:
            fail('Duplicate or unsafe CallID.')
        used.add(call_id)
        segments, offset, dt = locate(row, data)
        start = number(row, 'Start_s')
        # Round before splitting minutes to avoid 00:60.00 at a minute boundary.
        centis = int(round(start * 100))
        row.update(CallID=call_id, OriginalSourceAudioFile=segments[0]['filename'],
                   SourceSegments=';'.join(s['filename'] for s in segments),
                   SourceSegmentStart_s=f'{offset:.9f}',
                   RecordingStartDateTime=data['recording_start'],
                   CallDateTime=iso(dt) if dt else '', CallClockTime=dt.strftime('%H:%M:%S.%f')[:-3] if dt else '',
                   ClockTimeBasis=data['clock_time_basis'],
                   Start_mmss=f'{centis//6000:02d}:{(centis%6000)/100:05.2f}')
        low, high = number(row, 'LowFreq_kHz'), number(row, 'HighFreq_kHz')
        if high <= low:
            fail('High frequency must be greater than low frequency.')
        row['CenterFreq_kHz'] = f'{(low+high)/2:.9g}'
        row['Bandwidth_kHz'] = f'{high-low:.9g}'
        if data.get('mode') == 'concatenated_only':
            row.update(OriginalSourceAudioFile='', SourceSegments='', SourceSegmentStart_s='',
                       RecordingStartDateTime='',
                       AudioProvenance='Concatenated recording only; individual original WAVs unavailable',
                       AnalysisAudioRelativePath=data['audio_relative_path'])
    return rows


def enrich(run):
    organize(run)
    data = load_manifest(run)
    save_manifest(run, data)
    paths = list(analysis_output(run).glob('*_calls.csv'))
    paths += [master_file(run)]
    for path in paths:
        if path.is_file():
            fields, rows = read_csv(path)
            rows = enrich_rows(rows, data)
            for name in EXTRA + ['Start_mmss','CenterFreq_kHz','Bandwidth_kHz']:
                if name not in fields:
                    fields.append(name)
            write_csv(path, fields, rows)


def analysis_output(run):
    nested, legacy = run / OUTPUT_FOLDER, run / 'Analysis_Output'
    if nested.exists() and legacy.exists():
        fail('Both old and nested Analysis_Output folders exist. Nothing merged; choose a recording with one analysis output folder.')
    return legacy if legacy.is_dir() else nested


def master_file(run):
    path = analysis_output(run) / 'batch_call_locations_master.csv'
    if not path.is_file():
        fail('Choose one recording analysis folder containing Analysis_Output/batch_call_locations_master.csv.')
    return path


def organize(run):
    """Move a legacy output folder without copying or deleting its audio."""
    master_file(run)  # Validate selection before creating/moving anything.
    review = run / 'Candidate_Review'
    if review.is_symlink() or analysis_output(run).is_symlink() or any(p.is_symlink() for p in analysis_output(run).rglob('*')):
        fail('Cannot reorganize a recording containing symbolic links.')
    output = analysis_output(run)
    if output != run / OUTPUT_FOLDER:
        review.mkdir(exist_ok=True)
        record = run / 'Logs' / ('layout_migration_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.json')
        save_json(record, {'from': str(output.relative_to(run)), 'to': OUTPUT_FOLDER, 'completed': False})
        output.rename(run / OUTPUT_FOLDER)
        output = run / OUTPUT_FOLDER
        save_json(record, {'from': 'Analysis_Output', 'to': OUTPUT_FOLDER, 'completed': True})
    target = run / IMAGE_FOLDER
    for old in (output / 'Accepted_Call_Images', run / 'Accepted_Call_Images'):
        if old.is_symlink() or target.is_symlink():
            fail('Cannot reorganize symbolic-link image folders.')
        if old.is_dir() and not target.exists():
            old.rename(target)
    # Refresh paths in CSVs, preserving exact originals before changing them.
    paths = list(output.glob('*.csv'))
    paths += list(review.glob('*REVIEWED*.csv'))
    for path in paths:
        fields, rows = read_csv(path)
        changed = False
        for row in rows:
            for key in ('SourceAudioPath', 'SourceMatFile'):
                value = row.get(key)
                if value and (output / Path(value).name).is_file():
                    resolved = str((output / Path(value).name).resolve())
                    if value != resolved:
                        row[key] = resolved
                        changed = True
        if changed:
            backup = run / 'Logs/Layout_CSV_Backups' / (datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '_' + path.name)
            backup.parent.mkdir(parents=True, exist_ok=True)
            with backup.open('xb') as saved:
                saved.write(path.read_bytes())
            write_csv(path, fields, rows)


def review_file(run):
    canonical = run / 'Candidate_Review/batch_call_locations_master_REVIEWED.csv'
    if canonical.is_file():
        return canonical
    matches = list(run.rglob('*REVIEWED*.csv'))
    if len(matches) != 1:
        fail('Expected one reviewed CSV. Use Step 3 and save your review first.')
    return matches[0]


MATCH_TOLERANCES = {'Start_s': 0.0001, 'Duration_ms': 0.0001,
                    'LowFreq_kHz': 0.000001, 'HighFreq_kHz': 0.000001}


def match_review(master, reviewed):
    """Match every candidate once; never guess among nearby/duplicate calls.

    Compare differences directly instead of rounding into bins: even tiny CSV
    changes can land on opposite sides of a sample or frequency rounding bin.
    A 0.1-ms start tolerance accommodates decimal CSV saves of long recordings.
    Source name and detector must agree exactly. IDs alone are not evidence.
    """
    def identity(row):
        return (row.get('SourceAudioFile', ''), row.get('Detector', ''))

    def values(row):
        return tuple(number(row, name) for name in MATCH_TOLERANCES)

    master_values = [values(r) for r in master]
    review_values = [values(r) for r in reviewed]
    groups = {}
    for i, r in enumerate(master):
        groups.setdefault(identity(r), []).append(i)
    options = []
    for r, rv in zip(reviewed, review_values):
        options.append([i for i in groups.get(identity(r), [])
                        if all(abs(a-b) <= limit for a, b, limit in
                               zip(master_values[i], rv, MATCH_TOLERANCES.values()))])
    hits = [0] * len(master)
    for matches in options:
        for i in matches:
            hits[i] += 1
    if (len(master) == len(reviewed) and all(len(m) == 1 for m in options)
            and all(n == 1 for n in hits)):
        return [m[0] for m in options], None
    lines = ['The reviewed CSV does not cover exactly the candidates in the master CSV.',
             'No export or cleanup allowed.',
             f'Master candidates: {len(master)}; reviewed candidates: {len(reviewed)}.',
             f'Review rows with no match: {sum(not m for m in options)}; '
             f'ambiguous review rows: {sum(len(m)>1 for m in options)}; '
             f'master rows not covered: {sum(n==0 for n in hits)}; '
             f'master rows matched more than once: {sum(n>1 for n in hits)}.',
             'Master source/detector pairs: ' + repr(sorted({identity(r) for r in master})),
             'Review source/detector pairs: ' + repr(sorted({identity(r) for r in reviewed}))]
    for j in [j for j, m in enumerate(options) if len(m) != 1][:5]:
        r = reviewed[j]
        lines.append(f'Review CSV row {j+2}: Start_s={r.get("Start_s")}; matches={len(options[j])}.')
        candidates = groups.get(identity(r), [])
        if candidates:
            nearest = min(candidates, key=lambda i: abs(master_values[i][0]-review_values[j][0]))
            differences = ', '.join(f'{name}={a-b:.12g}' for name, a, b in
                                    zip(MATCH_TOLERANCES, review_values[j], master_values[nearest]))
            lines.append(f'Nearest master CSV row {nearest+2}; review minus master: {differences}.')
    return None, '\n'.join(lines)


def write_summary(run, master, accepted, data):
    """Write a small, portable DOCX using only the Python standard library."""
    import io
    import zipfile
    from xml.sax.saxutils import escape

    def elapsed(value):
        millis = int(round(value * 1000))
        return f'{millis//3600000:02d}:{millis//60000%60:02d}:{millis//1000%60:02d}.{millis%1000:03d}'

    def start_text(row):
        dt = locate(row, data)[2]
        label = f'elapsed {elapsed(number(row, "Start_s"))}'
        return label + (f' ({iso(dt)} local clock time)' if dt else '')

    names = ([data['audio_filename']] if data.get('mode') == 'concatenated_only'
             else sorted({r['SourceAudioFile'] for r in master}))
    if not names:
        names = sorted(p.name for p in analysis_output(run).glob('*_concatenated.wav'))
    if not names:
        names = [run.name]
    paragraphs = [('Title', 'Ultrasonic call summary'),
                  ('Normal', 'Recording file: ' + '; '.join(names))]
    n, a = len(master), len(accepted)
    if n:
        ordered = sorted(master, key=lambda row: number(row, 'Start_s'))
        paragraphs.append(('Normal',
            f'The detector identified {n} candidate call{"s" if n != 1 else ""}. The first candidate started at '
            f'{start_text(ordered[0])}, and the last candidate started at {start_text(ordered[-1])}. '
            f'Manual review accepted {a} call{"s" if a != 1 else ""} and rejected {n-a}.'))
    else:
        paragraphs.append(('Normal', 'No candidate calls were detected, and no calls were accepted.'))
    if accepted:
        ordered = sorted(accepted, key=lambda row: number(row, 'Start_s'))
        mean_duration = sum(number(r, 'Duration_ms') for r in accepted) / a
        mean_bandwidth = sum(number(r, 'Bandwidth_kHz') for r in accepted) / a
        if a == 1:
            timing = f'The accepted call started at {start_text(ordered[0])}. '
        else:
            timing = (f'The first accepted call started at {start_text(ordered[0])}, '
                      f'and the last accepted call started at {start_text(ordered[-1])}. ')
        paragraphs.append(('Normal', timing +
            f'Mean accepted-call duration was {mean_duration:.3f} ms, and mean accepted-call '
            f'bandwidth was {mean_bandwidth:.3f} kHz. Bandwidth is the upper minus the lower '
            'frequency of the detector box. Each accepted call contributes equally to these means.'))
    else:
        paragraphs.append(('Normal', 'No calls were accepted. Accepted-call start times, mean duration, and mean bandwidth are not applicable.'))
    if data.get('recording_start'):
        paragraphs.append(('Normal', 'Recording start: ' + data['recording_start'] + '. Clock-time basis: ' + data['clock_time_basis'] + '.'))
    else:
        paragraphs.append(('Normal', 'Clock start time is unavailable; all reported times are elapsed from the beginning of the concatenated WAV. Individual original WAV files are unavailable, so original segment filenames cannot be assigned. The concatenated recording is retained as the source audio.'))
    # WordprocessingML, Letter paper, one-inch margins and restrained typography.
    def xml_text(value):
        return escape(''.join(c for c in value if c in '\t\n\r' or ord(c) >= 32))

    body = ''.join('<w:p><w:pPr><w:pStyle w:val="' + style + '"/></w:pPr>'
                   '<w:r><w:t xml:space="preserve">' + xml_text(value) + '</w:t></w:r></w:p>'
                   for style, value in paragraphs)
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>' + body +
        '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1440" w:right="1440" '
        'w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/></w:sectPr></w:body></w:document>')
    styles = ('<?xml version="1.0" encoding="UTF-8"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/>'
        '<w:sz w:val="22"/><w:color w:val="000000"/></w:rPr></w:rPrDefault>'
        '<w:pPrDefault><w:pPr><w:spacing w:after="160" w:line="276" w:lineRule="auto"/>'
        '</w:pPr></w:pPrDefault></w:docDefaults>'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/>'
        '<w:pPr><w:keepNext/><w:spacing w:after="240"/></w:pPr><w:rPr><w:b/><w:sz w:val="36"/>'
        '<w:color w:val="000000"/></w:rPr></w:style></w:styles>')
    types = ('<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    doc_rels = ('<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, value in {'[Content_Types].xml':types, '_rels/.rels':rels,
                            'word/document.xml':document, 'word/styles.xml':styles,
                            'word/_rels/document.xml.rels':doc_rels}.items():
            archive.writestr(name, value.encode('utf-8'))
    path = run / SUMMARY
    fd, temp = tempfile.mkstemp(dir=str(path.parent), prefix='.call_summary_', suffix='.docx')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(buffer.getvalue())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    print('Word summary: ' + str(path))


def export(run):
    organize(run)
    data = load_manifest(run)
    source = review_file(run)
    fields, rows = read_csv(source)
    if 'ReviewDecision' not in fields:
        fail('Reviewed CSV is missing ReviewDecision.')
    master_fields, master = read_csv(master_file(run))
    matches, problem = match_review(master, rows)
    if problem:
        report = run / 'Logs/review_candidate_mismatch.txt'
        atomic_text(report, problem + '\n')
        fail(problem + '\nDiagnostic report: ' + str(report))
    # Use the original master measurements for images/segment boundaries while
    # retaining each user's decision, notes, IDs and any added review columns.
    reconciled = []
    for r, i in zip(rows, matches):
        aligned = dict(r)
        aligned.update(master[i])
        for key in ('ReviewDecision', 'ReviewNotes'):
            aligned[key] = r.get(key, '')
        reconciled.append(aligned)
    rows = reconciled
    fields += [name for name in master_fields if name not in fields]
    rows = enrich_rows(rows, data)
    unknown = [r for r in rows if r.get('ReviewDecision','').strip().lower() not in ACCEPTED | REJECTED]
    if unknown:
        fail(f'{len(unknown)} candidates are still unreviewed. Finish Step 3 before Step 4 or cleanup.')
    for name in EXTRA + ['Start_mmss','CenterFreq_kHz','Bandwidth_kHz']:
        if name not in fields:
            fields.append(name)
    # Retain the exact pre-export review CSV before normalizing any numbers.
    backup = run / 'Logs/Review_CSV_Backups' / (datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '_' + source.name)
    backup.parent.mkdir(parents=True, exist_ok=True)
    with backup.open('xb') as saved:
        saved.write(source.read_bytes())
    write_csv(source, fields, rows)
    output = []
    for r in sorted(rows, key=lambda r: number(r, 'Start_s')):
        if r['ReviewDecision'].strip().lower() not in ACCEPTED:
            continue
        o = {k: r.get(k, '') for k in FIELDS}
        o.update(AcceptedCallNumber=len(output)+1,
                 SourceAudioFile=r['OriginalSourceAudioFile'] or data.get('audio_filename', r['SourceAudioFile']),
                 AnalysisAudioFile=data.get('audio_filename', r['SourceAudioFile']),
                 ScreenshotFile=IMAGE_FOLDER + '/' + r['CallID'] + '.png')
        output.append(o)
    write_csv(run / FINAL, FIELDS, output)
    write_csv(run / 'Candidate_Review/CONSOLIDATED_CALL_FINDINGS.csv', FIELDS, output)
    write_summary(run, master, output, data)
    state = dict(reviewed_csv=str(source.relative_to(run)), reviewed_sha256=digest(source),
                 accepted_sha256=digest(run / FINAL), manifest_sha256=digest(run / MANIFEST),
                 master_sha256=digest(master_file(run)), screenshots_complete=False,
                 accepted_count=len(output))
    save_json(run / STATE, state)
    print(f'Accepted calls: {len(output)}. CSV: {run / FINAL}')


def validate_state(run, require_images=True):
    if not (run / STATE).is_file():
        fail('Run Step 4 successfully before cleanup.')
    state = json.loads((run / STATE).read_text())
    for name, key in [(state['reviewed_csv'], 'reviewed_sha256'), (FINAL, 'accepted_sha256'),
                      (MANIFEST, 'manifest_sha256'),
                      (str(master_file(run).relative_to(run)), 'master_sha256')]:
        path = safe_file(run, name)
        if not path.is_file() or digest(path) != state[key]:
            fail('Review, export, or provenance changed. Rerun Step 4 before cleanup.')
    if require_images and not state.get('screenshots_complete'):
        fail('Accepted-call image export has not completed. Rerun Step 4.')
    return state


def seal(run):
    state = validate_state(run, require_images=False)
    _, rows = read_csv(run / FINAL)
    images = {}
    for row in rows:
        path = safe_file(run, row['ScreenshotFile'])
        if not path.is_file() or path.stat().st_size < 100 or path.read_bytes()[:8] != b'\x89PNG\r\n\x1a\n':
            fail('Missing or invalid accepted-call image: ' + str(path))
        images[row['ScreenshotFile']] = digest(path)
    state.update(screenshots_complete=True, image_sha256=images)
    save_json(run / STATE, state)
    if load_manifest(run).get('mode') == 'concatenated_only':
        print('Accepted-call export and images verified. Concatenated-only recording retained; Step 5 cleanup is disabled for this run.')
    else:
        print('Accepted-call export and images verified. Step 5 is available.')


def cleanup_plan(run):
    run = run.resolve()
    if not (run.parent.name == 'Completed_Analyses' and analysis_output(run).is_dir()):
        fail('Cleanup requires ONE recording folder directly inside Completed_Analyses.')
    if (run / 'Logs/cleanup_complete.json').exists():
        fail('This recording has already been cleaned. No files changed.')
    if load_manifest(run, legacy=False).get('mode') == 'concatenated_only':
        fail('Cleanup disabled for this concatenated-only recording. Keep the concatenated WAV: it is the only source audio.')
    if analysis_output(run) != run / OUTPUT_FOLDER or not (run / SUMMARY).is_file():
        fail('Run Step 4 to organize the recording and create its Word summary before cleanup.')
    # Reject symlinks anywhere in a selected run, including directory symlinks.
    if any(p.is_symlink() for p in run.rglob('*')):
        fail('Cleanup stopped: selected analysis contains symbolic links.')
    state = validate_state(run)
    data = load_manifest(run, legacy=False)
    _, rows = read_csv(run / FINAL)
    required = set()
    for row in rows:
        image = safe_file(run, row['ScreenshotFile'])
        if digest(image) != state['image_sha256'].get(row['ScreenshotFile']):
            fail('An accepted-call image changed or is missing. Rerun Step 4.')
        segments, _, _ = locate(row, data)
        required.update(s['filename'] for s in segments)
    # Check every original segment before calculating deletion, including format and size.
    raw_paths = {}
    for s in data['segments']:
        p = safe_file(run, s['raw_path'])
        if not p.is_file() or p.stat().st_size != s['size_bytes']:
            fail('Original recording missing or changed: ' + str(p))
        with wave.open(str(p), 'rb') as w:
            if (w.getnframes(),w.getframerate(),w.getnchannels(),w.getsampwidth()*8) != (s['frames'],s['sample_rate'],s['channels'],s['bits']):
                fail('Original WAV header changed: ' + str(p))
        raw_paths[p] = s['filename']
    _, master = read_csv(master_file(run))
    concat_names = {r.get('SourceAudioFile') for r in master}
    output = analysis_output(run)
    concat_names.update(p.name for p in output.glob('*_concatenated.wav'))
    delete = []
    rejected_dirs = {'rejected_calls','rejected_call_audio','rejected_call_files'}
    for p in run.rglob('*'):
        if not p.is_file() or p.suffix.lower() not in {'.wav','.flac','.aiff','.aif'}:
            continue
        if p in raw_paths:
            if raw_paths[p] not in required:
                delete.append(p)
        elif p.parent == output and p.name in concat_names:
            delete.append(p)
        elif any(part.lower() in rejected_dirs for part in p.relative_to(run).parts[:-1]):
            delete.append(p)
        else:
            fail('Unclassified audio found; cleanup stopped without deleting anything: ' + str(p))
    # Previously accepted calls can become rejected on re-review. Remove their
    # old exported figures only during the explicit, confirmed cleanup step.
    wanted_images = {str(safe_file(run, r['ScreenshotFile'])) for r in rows}
    for folder in (run / IMAGE_FOLDER, output / 'Accepted_Call_Images', run / 'Accepted_Call_Images'):
        for image in folder.glob('Call_*.png'):
            if re.fullmatch(r'Call_[A-Za-z0-9_-]+\.png', image.name) and str(image) not in wanted_images:
                delete.append(image)
    return sorted(delete), sorted(required), state


def cleanup(run, dry_run=False):
    delete, keep, _ = cleanup_plan(run)
    total = sum(p.stat().st_size for p in delete)
    plan = dict(created=datetime.now().isoformat(), keep_originals=keep,
                permanently_delete=[str(p.relative_to(run)) for p in delete], bytes=total)
    save_json(run / 'Logs/cleanup_plan.json', plan)
    print(f'Keep {len(keep)} original segments. Permanently delete {len(delete)} files ({total/1024**3:.3f} GiB).')
    if dry_run:
        print('Preview only. No audio deleted.')
        return
    message = (f'WARNING: PERMANENT DELETION\n\nRecording: {run.name}\n\n'
               f'This will permanently delete the concatenated recording, rejected-call audio, '
               f'old images of calls now rejected, and original five-minute recordings with NO accepted calls.\n\n'
               f'Delete: {len(delete)} files ({total/1024**3:.3f} GiB).\n'
               f'Keep: {len(keep)} original recordings containing accepted calls.\n\n'
               'CSV results, current accepted-call images, MAT results, and logs will be kept. '
               'Deleted audio will NOT go to Trash. Full-session review will no longer be available. '
               'Close the MATLAB reviewer before continuing.\n\nProceed?')
    answer = dialog('''on run argv
set resultDialog to display dialog (item 1 of argv) with title "USV file cleanup" buttons {"Cancel", "Permanently Delete"} default button "Cancel" cancel button "Cancel" with icon caution
return button returned of resultDialog
end run''', message)
    if answer != 'Permanently Delete':
        fail('Cancelled. No audio deleted.')
    # Recheck after the user dialog, before the first unlink.
    again, keep_again, _ = cleanup_plan(run)
    if again != delete or keep_again != keep:
        fail('Files changed during confirmation. Nothing deleted; rerun Step 5.')
    log = run / 'Logs/cleanup_deleted.jsonl'
    for p in delete:
        relative = str(p.relative_to(run))
        p.unlink()
        with log.open('a', encoding='utf-8') as f:
            f.write(json.dumps({'deleted':relative, 'at':datetime.now().isoformat()}) + '\n')
    # Verify the actual surviving audio, not just the intended deletion list.
    data = load_manifest(run, legacy=False)
    expected = {safe_file(run, s['raw_path']) for s in data['segments'] if s['filename'] in keep}
    remaining = {p for p in run.rglob('*') if p.is_file() and p.suffix.lower() in {'.wav','.flac','.aiff','.aif'}}
    if remaining != expected:
        fail('Cleanup verification failed. Remaining audio does not match the accepted-call original recordings. Inspect Logs/cleanup_deleted.jsonl before proceeding.')
    plan['verified_remaining_audio'] = sorted(str(p.relative_to(run)) for p in remaining)
    plan['audio_retention_verified'] = True
    save_json(run / 'Logs/cleanup_complete.json', plan)
    for old_images in (run / 'Accepted_Call_Images', analysis_output(run) / 'Accepted_Call_Images'):
        if old_images.is_dir() and not any(old_images.iterdir()):
            old_images.rmdir()
    print(f'Cleanup verified: kept {len(keep)} original recordings containing accepted calls. No concatenated or rejected-call audio remains.')
    print('Accepted-call images and analysis results retained.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare','organize','enrich','export','seal','cleanup'])
    parser.add_argument('paths', nargs='+', type=Path)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    if args.action == 'prepare':
        if len(args.paths) != 4:
            fail('prepare needs input, sorted list, concat list, and manifest JSON paths')
        prepare(*args.paths)
    else:
        run = args.paths[0].expanduser().resolve()
        if args.action == 'cleanup':
            cleanup(run, args.dry_run)
        else:
            globals()[args.action](run)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, wave.Error, KeyError, json.JSONDecodeError) as e:
        print('ERROR: ' + str(e), file=sys.stderr)
        sys.exit(1)
