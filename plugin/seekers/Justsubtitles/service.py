# -*- coding: utf-8 -*-
# JustSubtitles (justsubtitles.com): TMDb movie search + server action of the movie page; the files are
# subdl.com archives which the site, like we do, fetches straight from dl.subdl.com
import json
import os
import re

import requests

from .. import _
from ..seeker import BaseSubtitlesError, SubtitlesErrors
from ..user_agents import get_api_user_agent
from ..utilities import createSession, log, matchTitle, normalizeTitle, saveSubtitle, stripYear, wantedLanguages

MAIN_URL = "https://www.justsubtitles.com"
SEARCH_URL = "https://search.justsubtitles.com/api/search"
DOWNLOAD_URL = "https://dl.subdl.com"
TIMEOUT = 15
DOWNLOAD_TIMEOUT = 30

# languages the site offers (code shown on the page -> name it expects in the server action)
SITE_LANGS = {'en': 'English', 'ar': 'Arabic', 'de': 'German', 'it': 'Italian', 'id': 'Indonesian',
              'ja': 'Japanese', 'ko': 'Korean'}

session = createSession(MAIN_URL + '/')
_action_ids = {}  # script url -> "findSubsForLang" server action id (changes with every site deployment)
# "<hash>#findSubsForLang" (vinext) or the hex id of the older Next.js build
ACTION_RE = re.compile(r'[`"\']([0-9a-f]+#findSubsForLang)[`"\']|createServerReference\)\("([0-9a-f]+)"')


def find_movie(title, year):
    """Returns (tmdb_id, year) of the best matching movie or (None, None)."""
    r = session.get(SEARCH_URL, params={'q': title}, timeout=TIMEOUT)
    r.raise_for_status()
    results = []
    for movie in r.json().get('results') or []:
        found = (movie.get('id'), (movie.get('release_date') or '')[:4])
        results += [(movie.get('title'), found[1], found), (movie.get('original_title'), found[1], found)]
    return matchTitle(title, year, results) or (None, None)


def movie_url(tmdb_id):
    return '%s/movie/%s/x' % (MAIN_URL, tmdb_id)


def get_action_id(tmdb_id):
    page = session.get(movie_url(tmdb_id), timeout=TIMEOUT)
    page.raise_for_status()
    # the scripts have hashed names, the one with the action is not marked: look for it in page order
    scripts = []
    for script in re.findall(r'/_next/static/chunks/[^"\'\s<>]+\.js', page.text):
        if script not in scripts:
            scripts.append(script)
    if not scripts:
        raise BaseSubtitlesError(SubtitlesErrors.UNKNOWN_ERROR, _("justsubtitles: movie page script not found"))
    for script in scripts:
        if script in _action_ids:
            return _action_ids[script]
    for script in scripts:
        js = session.get(MAIN_URL + script, timeout=TIMEOUT)
        if js.status_code != 200:
            continue
        m = ACTION_RE.search(js.text)
        if m:
            _action_ids[script] = m.group(1) or m.group(2)
            return _action_ids[script]
    raise BaseSubtitlesError(SubtitlesErrors.UNKNOWN_ERROR, _("justsubtitles: server action id not found"))


def find_subs(action_id, tmdb_id, code, year):
    """Calls the site's findSubsForLang server action, returns the list of subtitle dicts."""
    body = json.dumps([str(tmdb_id), {'code': code.upper(), 'language': SITE_LANGS[code]}, year or ''])
    # the action has to be posted to the movie page, posted to "/" the site answers "{}"
    r = session.post(movie_url(tmdb_id), data=body, timeout=TIMEOUT, headers={
        'Accept': 'text/x-component', 'Content-Type': 'text/plain;charset=UTF-8', 'Next-Action': action_id,
        'Origin': MAIN_URL})
    r.raise_for_status()
    decoder = json.JSONDecoder(strict=False)
    for m in re.finditer(r'(?m)^[0-9a-f]+:(?=[{\[])', r.text):  # RSC rows, one of them holds the result
        try:
            data = decoder.raw_decode(r.text, m.end())[0]
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get('returnValue'), dict):  # vinext: {"returnValue": {"ok", "data"}}
            data = data['returnValue'].get('data')
        if isinstance(data, dict) and 'subtitles' in data:
            return data.get('subtitles') or []
    return []


def search_subtitles(file_original_path, title, tvshow, year, season, episode, set_temp, rar, lang1, lang2, lang3, stack):
    if tvshow:  # the site only lists movies
        return [], "", ""
    wanted = dict((code, name) for code, name in wantedLanguages(lang1, lang2, lang3).items() if code in SITE_LANGS)
    title = stripYear(title)
    if not wanted or not title:
        return [], "", ""
    tmdb_id, found_year = find_movie(title, year)
    log(__name__, "search '%s' (%s) -> tmdb %s" % (title, year, tmdb_id))
    if not tmdb_id:
        return [], "", ""
    action_id = get_action_id(tmdb_id)
    year = found_year or year or ''
    video = normalizeTitle(os.path.splitext(os.path.basename(file_original_path or ''))[0])
    subtitles_list = []
    for code, lang in wanted.items():
        for sub in find_subs(action_id, tmdb_id, code, year):
            if not sub.get('url'):
                continue
            name = sub.get('release_name') or sub.get('name') or title
            # old ".rar" entries answer 404/502, subdl serves every upload as ".zip" now
            url = re.sub(r'\.rar$', '.zip', sub['url'].split('?')[0])
            subtitles_list.append({'filename': name, 'language_name': lang,
                                   'sync': bool(video) and normalizeTitle(name) == video,
                                   'url': url, 'movie': title, 'year': year, 'tmdb_id': tmdb_id})
    return subtitles_list, "", ""


def download_subtitles(subtitles_list, pos, zip_subs, tmp_sub_dir, sub_folder, session_id):
    sub = subtitles_list[pos]
    url = sub['url'] if sub['url'].startswith('http') else DOWNLOAD_URL + sub['url']
    log(__name__, "downloading %s" % url)
    # the site's /api/download proxy is gone, its page fetches the file straight from the cdn; the cdn's bot
    # check blocks a browser user agent sent from a non-browser, our own agent name passes
    r = requests.get(url, timeout=DOWNLOAD_TIMEOUT, headers={'User-Agent': get_api_user_agent(), 'Accept': '*/*'})
    r.raise_for_status()
    name = os.path.splitext(os.path.basename(sub['url']))[0]
    return False, sub['language_name'], saveSubtitle(tmp_sub_dir, name, r.content)
