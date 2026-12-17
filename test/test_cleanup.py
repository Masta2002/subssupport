# -*- coding: utf-8 -*-
import codecs
import os
import shutil
import sys
import tempfile
import unittest
test = os.path.dirname(os.path.realpath(__file__))
sys.path.append(os.path.join(test, '..', 'plugin'))
import cleanup  # noqa: E402
from utils import decode  # noqa: E402

SRT = """﻿1
00:00:01,000 --> 00:00:03,000
<i>[door opens]</i>

2
00:00:04,000 --> 00:00:06,500
- [sighs]
- Where were you?

3
00:00:06,000 --> 00:00:08,000
JOHN: At work.
(laughs)

4
00:00:09,000 --> 00:00:10,000
...

5
00:00:11,000 --> 00:00:12,000
♪ ♪

6
00:00:13,000 --> 00:00:15,000
Subtitles by www.example-subs.com

7
00:00:16,000 --> 00:00:18,000
{\\an8}Top line
00:00:16,050 --> 00:00:17,000
Second cue at the same time
"""


class TestCleanup(unittest.TestCase):

    def test_parse_and_format(self):
        cues = cleanup.parseSrt(SRT.replace('\n', '\r\n'))
        self.assertEqual(len(cues), 8)  # also without the empty line before a cue
        self.assertEqual(cues[1]['start'], 4000)
        self.assertEqual(cues[1]['end'], 6500)
        self.assertEqual(cleanup.formatTime(3723004), '01:02:03,004')
        self.assertEqual(cleanup.parseSrt('1\n00:00:01,5 --> 00:00:02.25\nx')[0]['end'], 2250)

    def test_default_options(self):
        cues, stats = cleanup.cleanCues(cleanup.parseSrt(SRT))
        texts = [c['text'] for c in cues]
        self.assertEqual(texts[0], 'Where were you?')  # dialogue dash removed, other line was a note
        self.assertEqual(texts[1], 'JOHN: At work.')  # speakers are off by default
        self.assertEqual(texts[2], '...')  # untouched punctuation stays
        self.assertNotIn('♪ ♪', texts)
        self.assertFalse(any('example-subs' in t for t in texts))
        self.assertIn('{\\an8}Top line', texts[-1])  # tags are off by default
        self.assertEqual(stats['ads'], 1)
        self.assertEqual(stats['empty'], 3)
        # cue 2 ended after cue 3 started
        self.assertEqual(cues[0]['end'], 6000)
        self.assertEqual(stats['overlaps'], 2)  # and the two cues at 16 s are merged
        self.assertTrue(texts[-1].endswith('Top line\nSecond cue at the same time'))

    def test_all_options(self):
        options = dict(cleanup.DEFAULT_OPTIONS, speakers=True, tags=True)
        cues, stats = cleanup.cleanCues(cleanup.parseSrt(SRT), options)
        texts = [c['text'] for c in cues]
        self.assertEqual(texts[1], 'At work.')
        self.assertEqual(texts[-1], 'Top line\nSecond cue at the same time')
        self.assertEqual(stats['speakers'], 1)
        self.assertEqual(cleanup.cleanCues([{'start': 0, 'end': 1, 'text': '- DR. HOUSE: Hi'}], options)[0][0]['text'], '- Hi')

    def test_merge_same_start(self):
        cues = [{'start': 1000, 'end': 3000, 'text': 'top'}, {'start': 1050, 'end': 2000, 'text': 'bottom'}]
        result, stats = cleanup.cleanCues(cues)
        self.assertEqual(result, [{'start': 1000, 'end': 3000, 'text': 'top\nbottom'}])
        self.assertEqual(stats['overlaps'], 1)
        self.assertEqual(cues[0]['text'], 'top')  # input unchanged

    def test_preview_changes(self):
        cues = cleanup.parseSrt(SRT)
        cleaned = cleanup.cleanCues(cues)[0]
        changes, count = cleanup.previewChanges(cues, cleaned)
        self.assertEqual(count, 7)  # only "..." is unchanged
        self.assertEqual([c['start'] for c in changes], [1000, 4000, 6000, 11000, 13000, 16000, 16050])
        self.assertIsNone(changes[0]['after'])  # removed
        self.assertFalse(changes[0]['merged'])
        self.assertTrue(changes[6]['merged'])
        duplicated = [{'start': 0, 'end': 1000, 'text': 'a'}, {'start': 0, 'end': 1000, 'text': 'a'}]
        self.assertEqual(cleanup.previewChanges(duplicated, cleanup.cleanCues(duplicated)[0])[0][0]['merged'], True)
        self.assertEqual((changes[1]['after'], changes[1]['end'], changes[1]['newEnd']), ('Where were you?', 6500, 6000))
        self.assertTrue(changes[5]['after'].endswith('Second cue at the same time'))
        self.assertIsNone(changes[6]['after'])  # merged into the one before
        self.assertEqual(len(cleanup.previewChanges(cues, cleaned, limit=2)[0]), 2)
        self.assertEqual(cleanup.previewChanges(cues, cues), ([], 0))

    def test_invisible_characters(self):
        options = dict((k, False) for k in cleanup.DEFAULT_OPTIONS)
        cues = [{'start': 0, 'end': 1000, 'text': '​​<b>​ ​ Ich habe⁠ jedes Set </b>'},
                {'start': 2000, 'end': 3000, 'text': '<i>​</i>'},
                {'start': 4000, 'end': 5000, 'text': 'می‌خواهم ‏سلام'}]
        result, stats = cleanup.cleanCues(cues, options)
        self.assertEqual(result[0]['text'], '<b> Ich habe jedes Set </b>')
        self.assertEqual(len(result), 2)  # nothing visible left in the second one
        self.assertEqual(result[1]['text'], cues[2]['text'])  # joiner and direction mark stay

    def test_options_off(self):
        options = dict((k, False) for k in cleanup.DEFAULT_OPTIONS)
        cues = cleanup.parseSrt(SRT)
        result, stats = cleanup.cleanCues(cues, options)
        self.assertEqual(len(result), len(cues))
        self.assertEqual(sum(stats.values()), 0)

    def test_sublist(self):
        sublist = [{'text': 'a', 'style': 'italic', 'color': 'default', 'start': 90000, 'end': 180000},
                   {'rows': [{'text': 'b', 'style': 'regular'}, {'text': 'c', 'style': 'bold'}], 'start': 270000, 'end': 360000}]
        self.assertEqual(cleanup.cuesFromSubList(sublist), [{'start': 1000, 'end': 2000, 'text': '<i>a</i>'},
                                                           {'start': 3000, 'end': 4000, 'text': 'b\n<b>c</b>'}])

    def test_write_backup_restore(self):
        tmpdir = tempfile.mkdtemp()
        try:
            path = os.path.join(tmpdir, 'movie.srt')
            with open(path, 'wb') as f:
                f.write('1\n00:00:01,000 --> 00:00:02,000\n\xe4\n'.encode('cp1252'))
            self.assertEqual(cleanup.outputPath(path), path)
            self.assertEqual(cleanup.outputPath(os.path.join(tmpdir, 'movie.ass')), path)
            cleanup.writeSrt(path, [{'start': 1000, 'end': 2000, 'text': '\xe4'}])
            cleanup.writeSrt(path, [{'start': 1000, 'end': 2000, 'text': 'second'}])
            with open(path, 'rb') as f:
                data = f.read()
            self.assertTrue(data.startswith(codecs.BOM_UTF8))
            # the BOM wins over a remembered encoding
            self.assertEqual(decode(data, ['utf-8', 'utf-16', 'cp1252'], preferred='cp1252')[1], 'utf-8')
            with open(path + '.bak', 'rb') as f:
                self.assertEqual(f.read()[-2:], b'\xe4\n')  # the first backup is kept
            self.assertTrue(cleanup.restoreBackup(path))
            self.assertFalse(os.path.exists(path + '.bak'))
            self.assertFalse(cleanup.restoreBackup(path))
        finally:
            shutil.rmtree(tmpdir)


if __name__ == '__main__':
    unittest.main()
