# -*- coding: utf-8 -*-
"""Clean up a subtitle file.

Removes hearing impaired notes, speaker names, formatting tags and
advertising/credit lines, fixes overlapping times and writes the result
as UTF-8 SubRip. No enigma2 imports, the GUI part is in subtitles.py.

Based on the SRT editor of SubsSupportPro by popking159 (MNASR).
"""
import bisect
import codecs
import os
import re

TIME_RE = re.compile(r'(\d{1,2}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})')
TAG_RE = re.compile(r'<[^>\n]*>')
ASS_TAG_RE = re.compile(r'\{[^}\n]*\}')
HI_RE = re.compile(r'\[[^\]\n]*\]|\([^)\n]*\)')
# HI speaker labels are written in capitals: "JOHN:", "- MAN 2:", "DR. HOUSE:"
SPEAKER_RE = re.compile(r"^(\s*-\s*)?[A-Z][A-Z0-9 .'&-]{0,29}:(\s+|$)")
DASH_RE = re.compile('^\\s*[-–—]\\s*')
# nothing left but punctuation, dashes and music notes
EMPTY_LINE_RE = re.compile('^[\\s\\-–—♪♫♬#*.,:;!?؟]*$')
NOTES_RE = re.compile('[♪♫♬#]')
# zero width space, word joiner and a byte order mark inside the text are always removed;
# zero width (non-)joiners and direction marks stay, Arabic/Persian/Hebrew text needs them
INVISIBLE_RE = re.compile('[​⁠﻿]')
ADS_RE = re.compile('|'.join([
    r'opensubtitles', r'subscene', r'addic7ed', r'podnapisi', r'yify', r'yts\.[a-z]{2,3}\b',
    r'subdl\b', r'subsource', r'titlovi', r'subtitlecat', r'tvsubtitles',
    r'www\.[a-z0-9-]+\.[a-z]{2,}', r'https?://\S+',
    r'\b(?:re)?synced?(?: and corrected)? by\b', r'\bsubtitles? (?:by|ripped)\b', r'\bsubtitled by\b',
    r'\bripped by\b', r'\bcorrected by\b', r'advertise your product', r'become (?:a )?vip member',
    r'support us and become',
    # Arabic credit lines: "translation:", "edited:", "sync:", "translated by", "site:"
    'ترجمة\\s*:', 'تعديل\\s*:', 'تزامن\\s*:',
    'قام بالترجمة', 'موقع\\s*:',
]), re.IGNORECASE)

# two cues starting closer than this are shown together as one
MERGE_START_MS = 100

DEFAULT_OPTIONS = {
    'hearingImpaired': True,
    'speakers': False,
    'tags': False,
    'ads': True,
    'overlaps': True,
}


def _ms(h, m, s, frac):
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(frac.ljust(3, '0')[:3])


def formatTime(ms):
    ms = max(0, int(ms))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return '%02d:%02d:%02d,%03d' % (h, m, s, ms)


def parseSrt(text):
    """SubRip text -> list of {'start': ms, 'end': ms, 'text': str}, tags are kept"""
    text = text.lstrip('﻿').replace('\r\n', '\n').replace('\r', '\n')
    cues = []
    lines = []

    def finish():
        if cues:
            # the counter line of the next cue
            if lines and lines[-1].strip().isdigit():
                lines.pop()
            cues[-1]['text'] = '\n'.join(line for line in lines if line.strip()).strip()

    # every time line starts a cue, also without the empty line in between
    for line in text.split('\n'):
        m = TIME_RE.search(line)
        if m:
            finish()
            lines = []
            g = m.groups()
            cues.append({'start': _ms(*g[:4]), 'end': _ms(*g[4:]), 'text': ''})
        else:
            lines.append(line)
    finish()
    return cues


def cuesFromSubList(sublist):
    """cues from the parser output (times in 90 kHz pts, tags already removed), the style is kept as <i>/<b>"""
    cues = []
    for sub in sublist:
        if 'rows' in sub:
            rows = [(row['text'], row.get('style')) for row in sub['rows']]
        else:
            rows = [(sub['text'], sub.get('style'))]
        lines = []
        for text, style in rows:
            if style == 'italic':
                text = '<i>%s</i>' % text
            elif style == 'bold':
                text = '<b>%s</b>' % text
            lines.append(text)
        cues.append({'start': sub['start'] // 90, 'end': sub['end'] // 90, 'text': '\n'.join(lines).strip()})
    return cues


def formatSrt(cues):
    blocks = []
    for idx, cue in enumerate(cues, 1):
        blocks.append('%d\n%s --> %s\n%s\n' % (idx, formatTime(cue['start']), formatTime(cue['end']), cue['text']))
    return '\n'.join(blocks)


def _cleanLine(line, options, stats):
    original = line
    if options.get('ads') and ADS_RE.search(line):
        stats['ads'] += 1
        return None
    if options.get('tags'):
        cleaned = ASS_TAG_RE.sub('', TAG_RE.sub('', line))
        if cleaned != line:
            stats['tags'] += 1
            line = cleaned
    if options.get('hearingImpaired'):
        cleaned = HI_RE.sub('', line)
        if cleaned != line:
            stats['hearingImpaired'] += 1
            line = cleaned
    if options.get('speakers'):
        cleaned = SPEAKER_RE.sub(lambda m: m.group(1) or '', line)
        if cleaned != line:
            stats['speakers'] += 1
            line = cleaned
    # nothing left but tags/punctuation after a removal ("<i>[music]</i>" -> "<i></i>", "- (sighs)" -> "- "),
    # or only music notes; an untouched "..." stays
    bare = TAG_RE.sub('', ASS_TAG_RE.sub('', line))
    if not bare.strip():
        return None
    if EMPTY_LINE_RE.match(bare) and (line != original or (options.get('hearingImpaired') and NOTES_RE.search(bare))):
        return None
    return re.sub(r'[ \t]{2,}', ' ', line).strip()


def _cleanText(text, options, stats):
    lines = INVISIBLE_RE.sub('', text).split('\n')
    dashed = sum(1 for line in lines if DASH_RE.match(line))
    cleaned = [x for x in (_cleanLine(line, options, stats) for line in lines) if x]
    # "- [door opens]\n- Hello" -> "Hello"
    if len(cleaned) == 1 and dashed > 1:
        cleaned[0] = DASH_RE.sub('', cleaned[0])
    return '\n'.join(cleaned)


def cleanCues(cues, options=None):
    """returns (cleaned cues, statistics), the input is not changed"""
    options = options or DEFAULT_OPTIONS
    stats = {'hearingImpaired': 0, 'speakers': 0, 'tags': 0, 'ads': 0, 'empty': 0, 'overlaps': 0}
    result = []
    for cue in sorted(cues, key=lambda c: c['start']):
        text = _cleanText(cue['text'], options, stats)
        if not text:
            stats['empty'] += 1
            continue
        result.append({'start': cue['start'], 'end': max(cue['end'], cue['start']), 'text': text})
    if options.get('overlaps'):
        merged = []
        for cue in result:
            prev = merged and merged[-1]
            if prev and prev['end'] > cue['start']:
                stats['overlaps'] += 1
                if cue['start'] - prev['start'] < MERGE_START_MS:
                    if cue['text'] != prev['text']:
                        prev['text'] += '\n' + cue['text']
                    prev['end'] = max(prev['end'], cue['end'])
                    continue
                prev['end'] = cue['start']
            merged.append(cue)
        result = merged
    return result, stats


def previewChanges(cues, cleaned, limit=500):
    """(changed cues, number of changed cues) for a before/after view, a cleaned cue keeps the start of its original:
    [{'start': ms, 'before': text, 'after': text or None, 'merged': bool, 'end': ms, 'newEnd': ms}]
    after None: removed, or with merged into the cue before it (same start, e.g. a duplicated line)"""
    byStart = {}
    for cue in cleaned:
        byStart.setdefault(cue['start'], cue)
    starts = sorted(byStart)
    changes = []
    count = 0
    for cue in sorted(cues, key=lambda c: c['start']):
        after = byStart.pop(cue['start'], None)
        if after is not None and after['text'] == cue['text'] and after['end'] == cue['end']:
            continue
        count += 1
        if len(changes) < limit:
            # the overlap fix merges a cue starting within MERGE_START_MS after a kept one into it
            idx = bisect.bisect_right(starts, cue['start'])
            merged = after is None and idx > 0 and cue['start'] - starts[idx - 1] < MERGE_START_MS
            changes.append({'start': cue['start'], 'before': cue['text'], 'after': after and after['text'],
                            'merged': merged, 'end': cue['end'], 'newEnd': after and after['end']})
    return changes, count


def outputPath(subsPath):
    """cleaned SubRip file: the file itself for .srt, else <name>.srt"""
    base, ext = os.path.splitext(subsPath)
    return subsPath if ext.lower() == '.srt' else base + '.srt'


def backupPath(path):
    return path + '.bak'


def writeSrt(path, cues):
    """writes UTF-8 with BOM (decode() trusts it over a remembered encoding), keeps the first backup of an existing file"""
    data = codecs.BOM_UTF8 + formatSrt(cues).encode('utf-8')
    backup = backupPath(path)
    if os.path.isfile(path) and not os.path.isfile(backup):
        os.rename(path, backup)
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, path)


def restoreBackup(path):
    backup = backupPath(path)
    if not os.path.isfile(backup):
        return False
    os.replace(backup, path)
    return True
