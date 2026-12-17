# -*- coding: utf-8 -*-
"""Prijevodi-Online.org seeker (JSON API of the 2026 site).

Searching is public. Downloads need an API key of the site's "API pristup" subscription (the web login has
a captcha): POST downloads/ticket gives a one-minute ticket, translations/<kind>/<id>/download?ticket= the
file. Paid translations are bought with the account's tokens when the ticket is issued.
"""
import re

from .. import _
from ..seeker import BaseSubtitlesError, SubtitlesDownloadError, SubtitlesErrors
from ..user_agents import get_api_user_agent
from ..utilities import createSession, log, matchTitle, saveSubtitle, wantedLanguages

API_URL = 'https://www.prijevodi-online.org/api/v1/'
SEARCH_TIMEOUT = 20
DOWNLOAD_TIMEOUT = 30

# set by XBMCSubtitlesAdapter
settings_provider = None

# site language code -> ISO 639-1 ('cnr', 'mix' and '??' have no mapping and are skipped)
SITE_LANGS = {'bs': 'bs', 'hr': 'hr', 'sr': 'sr', 'sr-cyr': 'sr', 'mk': 'mk', 'en': 'en'}
# list kind -> "section" of the download ticket
SECTIONS = {'movies': 'movie', 'series': 'series'}
# reasons of a refused ticket
REFUSALS = {'daily_cap': 'daily download limit reached', 'movie_cap': 'download limit for this film reached',
            'cooldown': 'too many downloads, try again in a moment', 'temporarily_blocked': 'downloads are blocked for now',
            'captcha_required': 'the site asks for a captcha, download it once on the website',
            'bulk_not_allowed': 'bulk downloads are not allowed'}

session = createSession()
session.headers['User-Agent'] = get_api_user_agent()
session.headers['Accept'] = 'application/json'


def _api_key():
    return (settings_provider.getSetting('PrijevodiOnline_API_KEY') or '').strip() if settings_provider else ''


def _headers():
    key = _api_key()
    return {'Authorization': 'Bearer ' + key} if key else {}


def _error(r):
    try:
        error = r.json().get('error') or {}
    except ValueError:
        error = {}
    return error.get('code') or 'HTTP %d' % r.status_code, error.get('message') or ''


def _check(r):
    """Raises a readable error for a rejected key or a lapsed subscription."""
    if r.status_code in (401, 402, 403):
        code, message = _error(r)
        if code == 'API_KEY_INVALID':
            raise BaseSubtitlesError(SubtitlesErrors.INVALID_CREDENTIALS_ERROR, 'Prijevodi-Online API key rejected')
        if code.startswith('Subscription/'):
            raise BaseSubtitlesError(SubtitlesErrors.INVALID_CREDENTIALS_ERROR,
                                     'Prijevodi-Online: the "API pristup" subscription of this key is not active')
        raise BaseSubtitlesError(SubtitlesErrors.NO_CREDENTIALS_ERROR, 'Prijevodi-Online: %s %s' % (code, message))
    r.raise_for_status()
    return r


def _get(path, **params):
    # searching is public, sent without the key so that a wrong key does not break it
    return _check(session.get(API_URL + path, params=params, timeout=SEARCH_TIMEOUT)).json()


def test_credentials():
    if not _api_key():
        raise BaseSubtitlesError(SubtitlesErrors.NO_CREDENTIALS_ERROR, 'Prijevodi-Online: no API key set')
    r = session.get(API_URL + 'auth/me', headers=_headers(), timeout=SEARCH_TIMEOUT)
    if r.status_code == 403 and _error(r)[0] == 'Auth/Forbidden':
        # a valid key which may not read the account
        return 'Prijevodi-Online API key OK'
    me = _check(r).json()
    me = me.get('user', me) if isinstance(me, dict) else {}
    return 'Prijevodi-Online API key OK (%s, tokens: %s)' % (me.get('displayName') or me.get('name') or '?', me.get('tokenSpendable', '?'))


def _pick(items, name, year=None):
    """Best title or original title match."""
    results = []
    for item in items:
        found_year = (item.get('releaseDate') or '')[:4] or None
        results += [(item.get('title'), found_year, item), (item.get('originalTitle'), found_year, item)]
    return matchTitle(name, year, results)


def _episode_translations(tvshow, season, episode):
    series = _pick(_get('series', search=tvshow)['series']['items'], tvshow)
    if not series:
        log(__name__, 'series "%s" not found' % tvshow)
        return []
    episodes = _get('series/%d/episodes' % series['id'])['episodes']['items']
    ep = [e for e in episodes if e['seasonNumber'] == season and e['episodeNumber'] == episode]
    if not ep:
        log(__name__, '%s S%02dE%02d not found' % (series['title'], season, episode))
        return []
    items = _get('translations/series', episodeId=ep[0]['id'], perPage=100)['translations']['items']
    for item in items:
        item['kind'] = 'series'
        release = item.get('description') or item.get('name') or ''
        item['label'] = '%s S%02dE%02d %s' % (series['title'], season, episode, release)
    return items


def _movie_translations(title, year):
    movie = _pick(_get('movies', search=title)['movies']['items'], title, year)
    if not movie:
        log(__name__, 'movie "%s" not found' % title)
        return []
    items = _get('translations/movies', movieId=movie['id'], perPage=100)['movieTranslations']['items']
    for item in items:
        item['kind'] = 'movies'
        release = re.sub(r'(\.srt)?\.(zip|rar)$', '', item.get('title') or '', flags=re.I)
        item['label'] = '%s (%s) %s' % (movie['title'], (movie.get('releaseDate') or '')[:4], release or item.get('releaseFormatName') or '')
    return items


def search_subtitles(file_original_path, title, tvshow, year, season, episode, set_temp, rar, lang1, lang2, lang3, stack):
    wanted = wantedLanguages(lang1, lang2, lang3)
    if not wanted:
        return [], "", ""
    if tvshow:
        if not (int(season or 0) and int(episode or 0)):  # season and episode are required
            return [], "", ""
        items = _episode_translations(tvshow, int(season), int(episode))
    else:
        items = _movie_translations(title, year)

    subtitles_list = []
    for item in items:
        code = SITE_LANGS.get(item.get('languageCode'))
        if code not in wanted:
            continue
        subtitles_list.append({'filename': ' '.join(item['label'].split()),
                               'language_name': wanted[code],
                               'ID': str(item['id']),
                               'kind': item['kind'],
                               'sync': False})
    log(__name__, 'found %d subtitles' % len(subtitles_list))
    return subtitles_list, "", ""


def download_subtitles(subtitles_list, pos, zip_subs, tmp_sub_dir, sub_folder, session_id):
    params = subtitles_list[pos]
    if not _api_key():
        raise SubtitlesDownloadError(SubtitlesErrors.NO_CREDENTIALS_ERROR,
                                     'Prijevodi-Online downloads need an API key ("API pristup" subscription), see the provider settings')
    r = session.post(API_URL + 'downloads/ticket', headers=_headers(), timeout=DOWNLOAD_TIMEOUT,
                     json={'section': SECTIONS[params['kind']], 'translationIds': [int(params['ID'])]})
    if r.status_code == 402 or _error(r)[0] == 'Tokens/InsufficientBalance':
        raise SubtitlesDownloadError(SubtitlesErrors.UNKNOWN_ERROR, 'Prijevodi-Online: not enough tokens for this subtitle')
    ticket = _check(r).json()
    if ticket.get('outcome') != 'ticket':
        reason = (ticket.get('refusal') or {}).get('reason') or '?'
        raise SubtitlesDownloadError(SubtitlesErrors.UNKNOWN_ERROR, 'Prijevodi-Online: %s' % REFUSALS.get(reason, reason))
    if ticket.get('tokensSpent'):
        log(__name__, 'bought with %s tokens' % ticket['tokensSpent'])
    url = '%stranslations/%s/%s/download' % (API_URL, params['kind'], params['ID'])
    log(__name__, 'downloading %s' % url)
    r = _check(session.get(url, params={'ticket': ticket['ticket']}, headers=dict(_headers(), Accept='*/*'), timeout=DOWNLOAD_TIMEOUT))
    if r.content.lstrip()[:1] == b'{':  # json error
        raise SubtitlesDownloadError(SubtitlesErrors.UNKNOWN_ERROR, _("Prijevodi-Online did not return a subtitle file"))
    return False, params['language_name'], saveSubtitle(tmp_sub_dir, 'prijevodionline_%s' % params['ID'], r.content)
