from __future__ import print_function
import os
import sys
import types
import unittest

test = os.path.dirname(os.path.realpath(__file__))
plugin = types.ModuleType('SubsSupport')
plugin.__path__ = [os.path.join(test, '..', 'plugin')]
sys.modules['SubsSupport'] = plugin

from SubsSupport.process import SubsLoader, DecodeError, LoadError, \
    ParseError, ParserNotFoundError

from SubsSupport.parsers import SubRipParser, MicroDVDParser

PARSERS = [SubRipParser, MicroDVDParser]

ENCODINGS = ['utf-8',
             'utf-16'
             'windows-1252',
             'windows-1256',
             'windows-1250',
             'iso-8859-2',
             'maclatin2',
             'IBM852',
             'iso-8859-15',
             'macroman',
             'ibm1140',
             'IBM850',
             'windows-1251',
             'cyrillic',
             'maccyrillic',
             'koi8_r',
             'IBM866']

SUBS_PATH = os.path.join(os.path.dirname(__file__), 'subfiles')
TESTFILES = [os.path.join(SUBS_PATH, 'test_arabic.srt'),
             os.path.join(SUBS_PATH, 'test_random.srt'),
             os.path.join(SUBS_PATH, 'test_tags.srt'),
             os.path.join(SUBS_PATH, 'test_null_chars.srt'),
             os.path.join(SUBS_PATH, 'test_utf16.srt'),
             os.path.join(SUBS_PATH, 'test_microdvd.txt')]


class LoaderTestCase(unittest.TestCase):
    def setUp(self):
        self.subsloader = SubsLoader(PARSERS, ENCODINGS)

    def test_loader(self):
        for subpath in TESTFILES:
            sublist, encoding = self.subsloader.load(subpath, fps=25)
            self.assertTrue(len(sublist) > 1, 'parsed subtitle list has to have at least 2 entries')
            self.assertTrue(encoding != '', 'cannot detect encoding')
            print('\n')

    def test_utf16(self):
        self.subsloader.change_encodings(['utf-8', 'utf-16'])
        sublist, encoding = self.subsloader.load(os.path.join(SUBS_PATH, 'test_utf16.srt'))
        self.assertTrue(len(sublist) > 1, 'parsed subtitle list has to have at least 2 entries')
        self.assertTrue(encoding != '', 'cannot detect encoding')
        self.assertTrue(encoding == 'utf-16', 'utf-16 file has to be decoded with utf-16 encoding')

    def test_invalid_path_local(self):
        self.assertRaises(LoadError, self.subsloader.load, 'dsadsa')

    def test_invalid_path_remote(self):
        self.assertRaises(LoadError, self.subsloader.load, 'https://dsakldmskla.srt')

    def test_invalid_encoding(self):
        self.subsloader.change_encodings(['utf-8'])
        self.assertRaises(DecodeError, self.subsloader.load, os.path.join(SUBS_PATH, 'test_arabic.srt'))

    def test_invalid_subtitles(self):
        #self.assertRaises((ParseError,ParserNotFoundError), self.subsloader.load, os.path.join(SUBS_PATH,'test_invalid_file.srt'))
        self.assertRaises((ParseError, ParserNotFoundError), self.subsloader.load, os.path.join(SUBS_PATH, 'test_vobsub.idx'))

    def test_text_file_ends(self):
        # a description .txt next to a video, the last encoding of the group cannot decode it:
        # every encoding is tried once, then the error comes (looped forever before)
        import tempfile
        fd, path = tempfile.mkstemp(suffix='.txt')
        text = u'Das Milliarden Dollar Gehirn (1967)\nGenres: Krimi, Drama\nVeröffentlicht: 1968-10-31\nGarçon\n'.encode('utf-8')
        if len(text) % 2:
            text += b'\n'  # utf-16 decodes it too
        with os.fdopen(fd, 'wb') as f:
            f.write(text)
        try:
            from SubsSupport.parsers import AssParser, SubViewerParser, WebVTTParser
            loader = SubsLoader([SubRipParser, SubViewerParser, MicroDVDParser, AssParser, WebVTTParser],
                                ['utf-8', 'utf-16', 'windows-1256', 'iso-8859-6', 'IBM864'])
            self.assertRaises(ParseError, loader.load, path)
        finally:
            os.remove(path)

    def test_not_supported_size(self):
        self.assertRaises(LoadError, self.subsloader.load, os.path.join(SUBS_PATH, 'test_vobsub.sub'))
