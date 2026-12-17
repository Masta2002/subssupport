# -*- coding: utf-8 -*-
"""SubsSupport page of OpenWebif (http://<box>/subssupport)

Provider settings with logins and API keys, preferred providers, the saved subtitle delays of the
DVB player and the subtitle clean-up. The page is a child of the OpenWebif root, so the OpenWebif
login protects it. Secrets (passwords, API keys) are never sent to the browser, only whether they are set.
"""
import json
import os
import traceback
from urllib.parse import parse_qs, urlparse

from twisted.web import resource, server

from Components.config import config, configfile

from . import _, __version__, cleanup
from .utils import ChannelDelayStore

WEB_PATH = 'subssupport'
# folders the clean-up may browse
BROWSE_ROOTS = ('/media', '/mnt', '/autofs', '/hdd', '/tmp', '/home/root')
SECRET_KEYS = ('api_key', 'apikey', 'token', 'secret')


def registerWebChild():
    """adds the page to OpenWebif, must run before OpenWebif builds its root (at its session start)"""
    from Tools.Directories import resolveFilename, SCOPE_PLUGINS
    if not os.path.exists(resolveFilename(SCOPE_PLUGINS, 'Extensions/OpenWebif/pluginshook.src')):
        return False
    try:
        from Plugins.Extensions.WebInterface.WebChilds.Toplevel import addExternalChild
        addExternalChild((WEB_PATH, SubsSupportWeb(), "SubsSupport", __version__, True))
        return True
    except Exception as e:
        print('[SubsSupport] cannot register the OpenWebif page:', e)
        return False


def _settings():
    from .subtitles import initSubsSettings
    return initSubsSettings()


def _seeker():
    """a new seeker: its providers create the config entries of their settings from the saved values"""
    from .subtitles import E2SubsSeeker
    return E2SubsSeeker(None, _settings().search)


def _isSecret(key, definition):
    return definition.get('type') == 'password' or any(x in key.lower() for x in SECRET_KEYS)


def _canTest(provider):
    module = getattr(provider, 'module', None)
    return module is not None and hasattr(module, 'test_credentials')


def _delayStore():
    return ChannelDelayStore(os.path.join(_settings().search.downloadHistory.path.value, 'subsdvbdelay.json'))


def _serviceName(channel):
    try:
        from ServiceReference import ServiceReference
        name = ServiceReference(channel).getServiceName()
        return name.replace('\xc2\x86', '').replace('\xc2\x87', '').replace('\x86', '').replace('\x87', '') or channel
    except Exception:
        return channel


def _allowed(path):
    real = os.path.realpath(path)
    roots = set(BROWSE_ROOTS)
    try:
        roots.add(_settings().search.downloadPath.value)
    except Exception:
        pass
    for root in roots:
        root = os.path.realpath(root)
        if real == root or real.startswith(root.rstrip('/') + '/'):
            return True
    return False


def _subsExtensions():
    from .subtitles import PARSERS
    extensions = set()
    for parser in PARSERS:
        extensions.update(parser.parsing)
    return extensions


def _startFolder():
    for path in (getattr(getattr(config.usage, 'default_path', None), 'value', None), '/media/hdd/movie', '/media/hdd', '/media'):
        if path and os.path.isdir(path) and _allowed(path):
            return os.path.realpath(path)
    return '/media'


class WebError(Exception):
    pass


class SubsSupportWeb(resource.Resource):
    isLeaf = True

    def render_GET(self, request):
        route = self._route(request)
        if route in ('', 'index.html'):
            request.setHeader(b'Content-Type', b'text/html; charset=utf-8')
            request.setHeader(b'Cache-Control', b'no-store')
            return self._page().encode('utf-8')
        args = dict((k, v[0]) for k, v in parse_qs(urlparse(request.uri.decode('utf-8', 'replace')).query).items())
        handler = {
            'api/providers': self.getProviders,
            'api/delays': self.getDelays,
            'api/files': self.getFiles,
        }.get(route)
        return self._call(request, handler, args)

    def render_POST(self, request):
        route = self._route(request)
        # a JSON request cannot be sent by a form of another site (no CSRF without a CORS preflight)
        contentType = (request.getHeader(b'content-type') or b'').decode('latin-1').split(';')[0].strip().lower()
        if contentType != 'application/json':
            request.setResponseCode(415)
            return self._json({'error': 'application/json expected'})
        try:
            body = json.loads(request.content.read().decode('utf-8') or '{}')
        except Exception:
            request.setResponseCode(400)
            return self._json({'error': 'invalid JSON'})
        if route == 'api/provider/test':
            return self.testProvider(request, body)
        handler = {
            'api/provider': self.saveProvider,
            'api/preferred': self.savePreferred,
            'api/delay': self.editDelay,
            'api/delay/delete': self.deleteDelay,
            'api/cleanup/preview': self.previewCleanup,
            'api/cleanup/apply': self.applyCleanup,
            'api/cleanup/restore': self.restoreCleanup,
        }.get(route)
        return self._call(request, handler, body)

    @staticmethod
    def _route(request):
        return '/'.join(p.decode('utf-8', 'replace') for p in request.postpath).strip('/')

    @staticmethod
    def _json(data):
        return json.dumps(data).encode('utf-8')

    def _call(self, request, handler, args):
        request.setHeader(b'Content-Type', b'application/json; charset=utf-8')
        request.setHeader(b'Cache-Control', b'no-store')
        if handler is None:
            request.setResponseCode(404)
            return self._json({'error': 'not found'})
        try:
            return self._json(handler(args))
        except WebError as e:
            request.setResponseCode(400)
            return self._json({'error': str(e)})
        except Exception as e:
            traceback.print_exc()
            request.setResponseCode(500)
            return self._json({'error': str(e)})

    # providers

    def getProviders(self, args):
        search = _settings().search
        providers = []
        for p in _seeker().seekers:
            fields = []
            for key, definition in sorted(p.default_settings.items(), key=lambda x: x[1].get('pos', 99)):
                if key == 'enabled':
                    continue
                entry = p.settings_provider.getConfigEntry(key)
                if entry is None:
                    continue
                field = {'key': key, 'label': str(definition.get('label', key)), 'type': definition.get('type')}
                if _isSecret(key, definition):
                    field['secret'] = True
                    field['isSet'] = bool(str(entry.value or '').strip())
                else:
                    field['value'] = entry.value
                fields.append(field)
            providers.append({
                'id': p.id,
                'name': p.provider_name,
                'langs': list(p.supported_langs),
                'movie': bool(p.movie_search),
                'tvshow': bool(p.tvshow_search),
                'enabled': bool(p.settings_provider.getSetting('enabled')),
                'error': p.error is not None and str(p.error) or None,
                'canTest': _canTest(p),
                'fields': fields,
            })
        providers.sort(key=lambda x: x['name'].lower())
        preferred = {}
        for kind, entry in (('movie', search.movieProvider), ('tvshow', search.tvshowProvider)):
            value = entry.value
            if value == 'all':  # the choices are set when a search opens, before only the saved value knows it
                value = getattr(entry, 'saved_value', None) or value
            preferred[kind] = value
        return {'providers': providers, 'preferred': preferred}

    @staticmethod
    def _provider(seeker, providerId):
        for p in seeker.seekers:
            if p.id == providerId:
                return p
        raise WebError(_("Provider not found"))

    def saveProvider(self, body):
        provider = self._provider(_seeker(), body.get('id'))
        settings = provider.settings_provider
        if 'enabled' in body:
            settings.getConfigEntry('enabled').value = bool(body['enabled'])
            settings.getConfigEntry('enabled').save()
        values = body.get('settings') or {}
        clear = body.get('clear') or []
        for key, definition in provider.default_settings.items():
            entry = settings.getConfigEntry(key)
            if key == 'enabled' or entry is None:
                continue
            if key in clear and _isSecret(key, definition):
                entry.value = ''
            elif key in values:
                value = values[key]
                if definition.get('type') == 'yesno':
                    entry.value = bool(value)
                else:
                    value = str(value).strip()
                    if _isSecret(key, definition) and not value:
                        continue  # empty secret field: unchanged
                    entry.value = value
            else:
                continue
            entry.save()
        configfile.save()
        return {'ok': True}

    def savePreferred(self, body):
        seeker = _seeker()
        search = _settings().search
        for kind, entry, movie in (('movie', search.movieProvider, True), ('tvshow', search.tvshowProvider, False)):
            if kind not in body:
                continue
            providers = seeker.getProviders(movie=movie, tvshow=not movie)
            choices = [('all', _("All"))] + [(p.id, p.provider_name) for p in providers]
            if body[kind] not in [c[0] for c in choices]:
                raise WebError(_("Provider not found"))
            entry.setChoices(choices, default='all')
            entry.value = body[kind]
            entry.save()
        configfile.save()
        return {'ok': True}

    def testProvider(self, request, body):
        request.setHeader(b'Content-Type', b'application/json; charset=utf-8')
        try:
            provider = self._provider(_seeker(), body.get('id'))
            if not _canTest(provider):
                raise WebError(_("Provider not found"))
            d = provider.test_credentials()
        except Exception as e:
            request.setResponseCode(400)
            return self._json({'ok': False, 'message': str(e)})

        finished = []
        request.notifyFinish().addErrback(lambda failure: finished.append(True))  # browser gone

        def done(message, ok=True):
            if not finished:
                request.write(self._json({'ok': ok, 'message': str(message)}))
                request.finish()

        def failed(failure):
            error = failure.value
            done(getattr(error, 'msg', None) or str(error), False)
        d.addCallbacks(done, failed)
        return server.NOT_DONE_YET

    # saved delays of the DVB player

    def getDelays(self, args):
        channels = []
        for channel, entry in _delayStore().entries().items():
            if not isinstance(entry, dict):
                continue
            events = [{'event': name, 'delay': e.get('delay', 0), 'fps': e.get('fps'), 'time': e.get('time', 0)}
                      for name, e in entry.get('events', {}).items() if isinstance(e, dict)]
            events.sort(key=lambda x: x['event'])
            channels.append({'channel': channel, 'name': _serviceName(channel), 'delay': entry.get('delay', 0),
                             'fps': entry.get('fps'), 'time': entry.get('time', 0), 'events': events})
        channels.sort(key=lambda x: x['name'].lower())
        return {'channels': channels}

    def editDelay(self, body):
        try:
            delay = int(round(float(body.get('delay'))))
        except (TypeError, ValueError):
            raise WebError(_("Invalid delay"))
        if not _delayStore().edit(body.get('channel'), body.get('event'), delay):
            raise WebError(_("Entry not found"))
        return {'ok': True}

    def deleteDelay(self, body):
        if not _delayStore().remove(body.get('channel'), body.get('event')):
            raise WebError(_("Entry not found"))
        return {'ok': True}

    # subtitle clean-up

    def getFiles(self, args):
        path = args.get('path') or _startFolder()
        if not os.path.isdir(path) or not _allowed(path):
            path = _startFolder()
        path = os.path.realpath(path)
        extensions = _subsExtensions()
        dirs, files = [], []
        try:
            names = os.listdir(path)
        except OSError as e:
            raise WebError(str(e))
        for name in names:
            if name.startswith('.'):
                continue
            full = os.path.join(path, name)
            if os.path.isdir(full):
                dirs.append(name)
            elif os.path.splitext(name)[1].lower() in extensions:
                try:
                    size = os.path.getsize(full)
                except OSError:
                    size = 0
                files.append({'name': name, 'size': size, 'backup': os.path.isfile(cleanup.backupPath(full))})
        dirs.sort(key=str.lower)
        files.sort(key=lambda x: x['name'].lower())
        parent = os.path.dirname(path)
        return {'path': path, 'parent': parent if parent != path and _allowed(parent) else None,
                'dirs': dirs, 'files': files}

    @staticmethod
    def _subsPath(body):
        path = body.get('path') or ''
        if not os.path.isfile(path) or not _allowed(path) or os.path.splitext(path)[1].lower() not in _subsExtensions():
            raise WebError(_("Invalid path"))
        return os.path.realpath(path)

    @staticmethod
    def _options(body):
        given = body.get('options') or {}
        return dict((name, bool(given.get(name, default))) for name, default in cleanup.DEFAULT_OPTIONS.items())

    def _clean(self, body):
        from .subtitles import ALL_LANGUAGES_ENCODINGS, ENCODINGS, readCleanupCues
        path = self._subsPath(body)
        group = body.get('encodingGroup')
        if group not in ENCODINGS:
            group = _settings().encodingsGroup.value
        try:
            fps = float(body.get('fps') or 23.976)
        except ValueError:
            fps = 23.976
        try:
            cues, encoding = readCleanupCues(path, ALL_LANGUAGES_ENCODINGS + ENCODINGS[group], fps)
        except Exception as e:
            raise WebError(_("Cannot clean up subtitles") + ': ' + (str(e) or e.__class__.__name__))
        options = self._options(body)
        cleaned, stats = cleanup.cleanCues(cues, options)
        return path, cues, cleaned, stats, encoding, options

    def previewCleanup(self, body):
        path, cues, cleaned, stats, encoding, options = self._clean(body)
        changes, count = cleanup.previewChanges(cues, cleaned)
        for change in changes:
            change['start'] = cleanup.formatTime(change['start'])
            change['end'] = cleanup.formatTime(change['end'])
            change['newEnd'] = change['newEnd'] is not None and cleanup.formatTime(change['newEnd']) or None
        return {'stats': stats, 'changes': changes, 'changed': count, 'total': len(cues), 'left': len(cleaned),
                'encoding': encoding, 'output': os.path.basename(cleanup.outputPath(path))}

    def applyCleanup(self, body):
        path, cues, cleaned, stats, encoding, options = self._clean(body)
        if not cleaned:
            raise WebError(_("No subtitles left"))
        outPath = cleanup.outputPath(path)
        cleanup.writeSrt(outPath, cleaned)
        settings = _settings().cleanup
        for name, value in options.items():
            getattr(settings, name).value = value
            getattr(settings, name).save()
        configfile.save()
        return {'stats': stats, 'output': os.path.basename(outPath)}

    def restoreCleanup(self, body):
        path = self._subsPath(body)
        if not cleanup.restoreBackup(path):
            raise WebError(_("No backup found"))
        return {'ok': True}

    # page

    def _page(self):
        from .subtitles import ENCODINGS
        settings = _settings()
        texts = {
            'title': 'SubsSupport',
            'providers': _("Providers"), 'delays': _("Saved delays"), 'cleanup': _("Clean up subtitles"),
            'enabled': _("Enabled"), 'error': _("error"), 'save': _("Save"), 'test': _("Test login"),
            'saved': _("Saved"), 'isSet': _("set - leave empty to keep it"), 'notSet': _("not set"),
            'clear': _("Remove"), 'langs': _("Supported languages"), 'movies': _("Movies"), 'tvshows': _("TV shows"),
            'prefMovie': _("Preferred Movie provider"), 'prefTv': _("Preferred TV show provider"), 'all': _("All"),
            'channel': _("Channel"), 'event': _("Event"), 'delay': _("Delay (s)"), 'fps': _("FPS"),
            'date': _("Saved on"), 'delete': _("Delete"), 'channelDefault': _("Channel (all other events)"),
            'noDelays': _("No saved delays yet. In the DVB player key 6 saves the delay."),
            'confirmDelete': _("Delete this entry?"), 'confirmChannel': _("Delete the channel with all its events?"),
            'folder': _("Folder"), 'noFiles': _("No subtitle files in this folder."),
            'preview': _("Preview"), 'apply': _("Clean up"), 'restore': _("Restore original"),
            'encodingGroup': _("Encoding"), 'before': _("Before"), 'after': _("After"), 'removed': _("removed"),
            'merged': _("merged into the subtitle before"),
            'changes': _("%d of %d subtitles change, %d are left."), 'more': _("Only the first %d changes are shown."),
            'confirmApply': _("Clean up the file? The original is kept as .bak."),
            'confirmRestore': _("Restore the original file from the backup?"),
            'done': _("Saved as %s"), 'restored': _("Original restored"), 'backup': _("backup"),
            'hearingImpaired': _("Remove hearing impaired notes"), 'speakers': _("Remove speaker names"),
            'tags': _("Remove formatting tags"), 'ads': _("Remove advertising lines"), 'overlaps': _("Fix overlapping times"),
            'statHearingImpaired': _("Hearing impaired notes: %d"), 'statSpeakers': _("Speaker names: %d"),
            'statTags': _("Formatting tags: %d"), 'statAds': _("Advertising lines: %d"),
            'statEmpty': _("Empty subtitles removed: %d"), 'statOverlaps': _("Overlapping times fixed: %d"),
            'fpsHint': _("Frame rate, only for MicroDVD files"), 'failed': _("Error"),
        }
        options = dict((name, getattr(settings.cleanup, name).value) for name in cleanup.DEFAULT_OPTIONS)
        groups = [(name, _(name)) for name in ENCODINGS]
        data = {'t': texts, 'options': options, 'groups': groups, 'group': settings.encodingsGroup.value,
                'version': __version__}
        # </ in a JSON string must not end the script element
        return PAGE.replace('%DATA%', json.dumps(data).replace('</', '<\\/'))


PAGE = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SubsSupport</title>
<style>
:root { --bg: #f4f5f7; --card: #fff; --text: #1d2330; --muted: #667085; --line: #d9dde5; --accent: #2563eb; --ok: #15803d; --err: #b91c1c; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #15181e; --card: #1f232b; --text: #e6e8ec; --muted: #98a2b3; --line: #343a46; --accent: #60a5fa; --ok: #4ade80; --err: #f87171; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text); font: 15px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
header { padding: 14px 20px; border-bottom: 1px solid var(--line); background: var(--card); display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; }
header h1 { margin: 0; font-size: 20px; }
header .ver { color: var(--muted); font-size: 13px; }
nav { display: flex; gap: 4px; margin-left: auto; flex-wrap: wrap; }
nav button { background: none; color: var(--text); border: 1px solid transparent; }
nav button.active { border-color: var(--line); background: var(--bg); font-weight: 600; }
main { max-width: 1100px; margin: 0 auto; padding: 18px 20px 40px; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 14px 16px; margin-bottom: 12px; }
.card h2 { margin: 0; font-size: 16px; }
.row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.muted { color: var(--muted); font-size: 13px; }
.badge { font-size: 12px; padding: 1px 8px; border-radius: 10px; border: 1px solid var(--line); color: var(--muted); }
.badge.err { color: var(--err); border-color: var(--err); }
label.field { display: block; margin-top: 10px; }
label.field span { display: block; font-size: 13px; color: var(--muted); margin-bottom: 3px; }
label.field.row { display: flex; }
label.field.row span { margin: 0; font-size: 15px; color: var(--text); }
input[type=text], input[type=password], input[type=number], select { font: inherit; color: var(--text); background: var(--bg); border: 1px solid var(--line); border-radius: 6px; padding: 6px 8px; }
input[type=text], input[type=password] { width: 100%; max-width: 480px; }
input.num { width: 90px; }
button { font: inherit; cursor: pointer; border-radius: 6px; padding: 6px 12px; border: 1px solid var(--line); background: var(--bg); color: var(--text); }
button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
button:disabled { opacity: .5; cursor: default; }
.actions { margin-top: 12px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.msg { font-size: 13px; }
.msg.ok { color: var(--ok); }
.msg.err { color: var(--err); }
table { width: 100%; border-collapse: collapse; }
th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { font-size: 13px; color: var(--muted); font-weight: 600; }
tr.sub td:first-child { padding-left: 26px; }
.files { max-height: 360px; overflow: auto; border: 1px solid var(--line); border-radius: 6px; }
.files div { padding: 5px 10px; cursor: pointer; border-bottom: 1px solid var(--line); display: flex; gap: 8px; }
.files div:hover { background: var(--bg); }
.files div.sel { background: var(--accent); color: #fff; }
.files div.dir::before { content: "\\1F4C1"; }
.diff td { white-space: pre-wrap; font-size: 14px; }
.diff td.before { color: var(--muted); }
.diff td.gone { color: var(--err); font-style: italic; }
details summary { cursor: pointer; color: var(--muted); font-size: 13px; }
.hidden { display: none; }
</style>
</head>
<body>
<header><h1 id="title"></h1><span class="ver" id="version"></span>
<nav><button data-tab="providers"></button><button data-tab="delays"></button><button data-tab="cleanup"></button></nav></header>
<main>
<section id="tab-providers"></section>
<section id="tab-delays" class="hidden"></section>
<section id="tab-cleanup" class="hidden"></section>
</main>
<script>
const DATA = %DATA%;
const T = DATA.t;
const $ = (id) => document.getElementById(id);

function el(tag, props, children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === 'text') e.textContent = v;
    else if (k === 'cls') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) e.setAttribute(k, v === true ? '' : v);
  }
  for (const c of [].concat(children || [])) if (c) e.append(c);
  return e;
}
function fmt(s, ...args) { let i = 0; return s.replace(/%[ds]/g, () => args[i++]); }
async function api(path, body) {
  const opts = body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)};
  const res = await fetch('/subssupport/' + path, opts);
  let data = {};
  try { data = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok || data.error) throw new Error(data.error || data.message || res.statusText);
  return data;
}
function show(msgEl, text, ok) { msgEl.textContent = text; msgEl.className = 'msg ' + (ok ? 'ok' : 'err'); }

$('title').textContent = T.title;
$('version').textContent = DATA.version;
document.title = T.title;
const loaded = {};
const loaders = {providers: loadProviders, delays: loadDelays, cleanup: loadCleanup};
document.querySelectorAll('nav button').forEach((b) => {
  b.textContent = T[b.dataset.tab];
  b.addEventListener('click', () => openTab(b.dataset.tab));
});
function openTab(name) {
  document.querySelectorAll('nav button').forEach((b) => b.classList.toggle('active', b.dataset.tab === name));
  for (const tab of Object.keys(loaders)) $('tab-' + tab).classList.toggle('hidden', tab !== name);
  if (!loaded[name] || name === 'delays') { loaded[name] = true; loaders[name](); }
  history.replaceState(null, '', '#' + name);
}

// providers
async function loadProviders() {
  const root = $('tab-providers');
  root.replaceChildren(el('p', {cls: 'muted', text: '...'}));
  let data;
  try { data = await api('api/providers'); } catch (e) { root.replaceChildren(el('p', {cls: 'msg err', text: e.message})); return; }
  root.replaceChildren(preferredCard(data), ...data.providers.map(providerCard));
}
function preferredCard(data) {
  const msg = el('span', {cls: 'msg'});
  const selects = {};
  const card = el('div', {cls: 'card'});
  for (const [kind, label, flag] of [['movie', T.prefMovie, 'movie'], ['tvshow', T.prefTv, 'tvshow']]) {
    const sel = el('select', {}, [el('option', {value: 'all', text: T.all})]);
    for (const p of data.providers) {
      if (p.enabled && !p.error && p[flag]) sel.append(el('option', {value: p.id, text: p.name}));
    }
    sel.value = data.preferred[kind];
    if (sel.value !== data.preferred[kind]) sel.value = 'all';
    selects[kind] = sel;
    card.append(el('label', {cls: 'field'}, [el('span', {text: label}), sel]));
  }
  const save = el('button', {cls: 'primary', text: T.save, onclick: async () => {
    try { await api('api/preferred', {movie: selects.movie.value, tvshow: selects.tvshow.value}); show(msg, T.saved, true); }
    catch (e) { show(msg, e.message, false); }
  }});
  card.append(el('div', {cls: 'actions'}, [save, msg]));
  return card;
}
function providerCard(p) {
  const msg = el('span', {cls: 'msg'});
  const enabled = el('input', {type: 'checkbox', checked: p.enabled, disabled: !!p.error});
  const inputs = {};
  const clear = new Set();
  const kinds = [p.movie ? T.movies : null, p.tvshow ? T.tvshows : null].filter(Boolean).join(', ');
  const langs = p.langs.length > 12 ? p.langs.length + ' ' + T.langs : p.langs.join(', ');
  const card = el('div', {cls: 'card'}, [
    el('div', {cls: 'row'}, [el('label', {cls: 'row'}, [enabled, el('h2', {text: p.name})]),
      p.error ? el('span', {cls: 'badge err', text: T.error}) : null,
      el('span', {cls: 'muted', text: [kinds, langs].filter(Boolean).join(' \\u00b7 ')})]),
  ]);
  if (p.error) card.append(el('p', {cls: 'msg err', text: p.error}));
  for (const f of p.fields) {
    let input;
    if (f.type === 'yesno') {
      input = el('input', {type: 'checkbox', checked: !!f.value});
      card.append(el('label', {cls: 'field row'}, [input, el('span', {text: f.label})]));
    } else {
      input = el('input', {type: f.secret ? 'password' : 'text', autocomplete: 'off',
        value: f.secret ? '' : (f.value === null ? '' : String(f.value)),
        placeholder: f.secret ? (f.isSet ? T.isSet : T.notSet) : ''});
      const parts = [el('span', {text: f.label}), input];
      if (f.secret && f.isSet) {
        parts.push(el('button', {text: T.clear, style: 'margin-left:8px', onclick: (ev) => {
          clear.add(f.key); input.value = ''; input.placeholder = T.notSet; ev.target.disabled = true;
        }}));
      }
      card.append(el('label', {cls: 'field'}, parts));
    }
    inputs[f.key] = input;
  }
  async function save() {
    const settings = {};
    for (const [key, input] of Object.entries(inputs)) settings[key] = input.type === 'checkbox' ? input.checked : input.value;
    await api('api/provider', {id: p.id, enabled: enabled.checked, settings: settings, clear: [...clear]});
  }
  const buttons = [el('button', {cls: 'primary', text: T.save, onclick: async () => {
    try { await save(); show(msg, T.saved, true); } catch (e) { show(msg, e.message, false); }
  }})];
  if (p.canTest) {
    buttons.push(el('button', {text: T.test, onclick: async (ev) => {
      ev.target.disabled = true; show(msg, '...', true);
      try { await save(); const r = await api('api/provider/test', {id: p.id}); show(msg, r.message, r.ok); }
      catch (e) { show(msg, e.message, false); }
      ev.target.disabled = false;
    }}));
  }
  card.append(el('div', {cls: 'actions'}, [...buttons, msg]));
  return card;
}

// saved delays
async function loadDelays() {
  const root = $('tab-delays');
  root.replaceChildren(el('p', {cls: 'muted', text: '...'}));
  let data;
  try { data = await api('api/delays'); } catch (e) { root.replaceChildren(el('p', {cls: 'msg err', text: e.message})); return; }
  if (!data.channels.length) { root.replaceChildren(el('div', {cls: 'card'}, [el('p', {cls: 'muted', text: T.noDelays})])); return; }
  const tbody = el('tbody');
  for (const c of data.channels) {
    tbody.append(delayRow(c.channel, null, el('strong', {text: c.name, title: c.channel}), c, T.confirmChannel));
    tbody.append(delayRow(c.channel, null, el('span', {cls: 'muted', text: T.channelDefault}), c, null, true));
    for (const e of c.events) tbody.append(delayRow(c.channel, e.event, el('span', {text: e.event}), e, T.confirmDelete, true));
  }
  root.replaceChildren(el('div', {cls: 'card'}, [el('table', {}, [
    el('thead', {}, [el('tr', {}, [T.channel + ' / ' + T.event, T.delay, T.fps, T.date, ''].map((h) => el('th', {text: h})))]),
    tbody])]));
}
function delayRow(channel, event, label, entry, confirmText, sub) {
  const msg = el('span', {cls: 'msg'});
  // the channel heading row only deletes, the "all other events" row edits the channel value
  if (!sub) {
    return el('tr', {}, [el('td', {colspan: 4}, [label]), el('td', {}, [el('button', {text: T.delete, onclick: async () => {
      if (!confirm(confirmText)) return;
      try { await api('api/delay/delete', {channel: channel, event: null}); loadDelays(); } catch (e) { alert(e.message); }
    }})])]);
  }
  const input = el('input', {type: 'number', step: '0.1', cls: 'num', value: (entry.delay / 1000).toFixed(1)});
  const actions = [el('button', {text: T.save, onclick: async () => {
    try { await api('api/delay', {channel: channel, event: event, delay: parseFloat(input.value) * 1000}); show(msg, T.saved, true); }
    catch (e) { show(msg, e.message, false); }
  }})];
  if (event !== null) {
    actions.push(el('button', {text: T.delete, style: 'margin-left:6px', onclick: async () => {
      if (!confirm(confirmText)) return;
      try { await api('api/delay/delete', {channel: channel, event: event}); loadDelays(); } catch (e) { alert(e.message); }
    }}));
  }
  actions.push(msg);
  const date = entry.time ? new Date(entry.time * 1000).toLocaleString() : '';
  return el('tr', {cls: 'sub'}, [el('td', {}, [label]), el('td', {}, [input]), el('td', {text: entry.fps || ''}),
    el('td', {cls: 'muted', text: date}), el('td', {}, actions)]);
}

// clean-up
const cleanupState = {path: null, file: null};
function loadCleanup() {
  const root = $('tab-cleanup');
  const options = el('div', {});
  for (const name of ['hearingImpaired', 'speakers', 'tags', 'ads', 'overlaps']) {
    options.append(el('label', {cls: 'field row'}, [el('input', {type: 'checkbox', id: 'opt-' + name, checked: DATA.options[name]}), el('span', {text: T[name]})]));
  }
  const group = el('select', {id: 'cleanup-group'}, DATA.groups.map(([v, l]) => el('option', {value: v, text: l})));
  group.value = DATA.group;
  const fps = el('select', {id: 'cleanup-fps', title: T.fpsHint}, ['23.976', '24', '25', '29.97', '30'].map((v) => el('option', {value: v, text: v})));
  root.replaceChildren(
    el('div', {cls: 'card'}, [el('div', {cls: 'row'}, [el('strong', {text: T.folder}), el('span', {id: 'cleanup-path', cls: 'muted'})]),
      el('div', {id: 'cleanup-files', cls: 'files', style: 'margin-top:8px'})]),
    el('div', {cls: 'card'}, [options,
      el('div', {cls: 'row', style: 'margin-top:10px'}, [el('label', {cls: 'row'}, [el('span', {cls: 'muted', text: T.encodingGroup}), group]),
        el('label', {cls: 'row'}, [el('span', {cls: 'muted', text: T.fps}), fps])]),
      el('div', {cls: 'actions'}, [
        el('strong', {id: 'cleanup-file'}),
        el('button', {id: 'btn-preview', text: T.preview, disabled: true, onclick: previewCleanup}),
        el('button', {id: 'btn-apply', cls: 'primary', text: T.apply, disabled: true, onclick: applyCleanup}),
        el('button', {id: 'btn-restore', text: T.restore, disabled: true, onclick: restoreCleanup}),
        el('span', {id: 'cleanup-msg', cls: 'msg'})])]),
    el('div', {id: 'cleanup-result'}));
  browse(cleanupState.path);
}
async function browse(path) {
  const box = $('cleanup-files');
  let data;
  try { data = await api('api/files' + (path ? '?path=' + encodeURIComponent(path) : '')); }
  catch (e) { box.replaceChildren(el('div', {cls: 'msg err', text: e.message})); return; }
  cleanupState.path = data.path;
  $('cleanup-path').textContent = data.path;
  const rows = [];
  if (data.parent) rows.push(el('div', {cls: 'dir', text: '..', onclick: () => browse(data.parent)}));
  for (const d of data.dirs) rows.push(el('div', {cls: 'dir', text: d, onclick: () => browse(data.path.replace(/\\/$/, '') + '/' + d)}));
  for (const f of data.files) {
    const row = el('div', {onclick: () => selectFile(row, data.path.replace(/\\/$/, '') + '/' + f.name, f)}, [
      el('span', {text: f.name}), el('span', {cls: 'muted', text: Math.ceil(f.size / 1024) + ' KB'}),
      f.backup ? el('span', {cls: 'badge', text: T.backup}) : null]);
    rows.push(row);
  }
  if (!data.files.length) rows.push(el('div', {cls: 'muted', text: T.noFiles}));
  box.replaceChildren(...rows);
  selectFile(null, null, null);
}
function selectFile(row, path, file) {
  document.querySelectorAll('#cleanup-files div.sel').forEach((r) => r.classList.remove('sel'));
  if (row) row.classList.add('sel');
  cleanupState.file = path;
  $('cleanup-file').textContent = file ? file.name : '';
  $('btn-preview').disabled = $('btn-apply').disabled = !path;
  $('btn-restore').disabled = !(file && file.backup);
  $('cleanup-msg').textContent = '';
  $('cleanup-result').replaceChildren();
}
function cleanupBody() {
  const options = {};
  for (const name of Object.keys(DATA.options)) options[name] = $('opt-' + name).checked;
  return {path: cleanupState.file, options: options, encodingGroup: $('cleanup-group').value, fps: $('cleanup-fps').value};
}
function statsList(stats) {
  return el('ul', {}, [['statHearingImpaired', 'hearingImpaired'], ['statSpeakers', 'speakers'], ['statTags', 'tags'],
    ['statAds', 'ads'], ['statEmpty', 'empty'], ['statOverlaps', 'overlaps']].map(([t, k]) => el('li', {text: fmt(T[t], stats[k])})));
}
async function previewCleanup() {
  const msg = $('cleanup-msg');
  show(msg, '...', true);
  let r;
  try { r = await api('api/cleanup/preview', cleanupBody()); } catch (e) { show(msg, e.message, false); return; }
  msg.textContent = '';
  const tbody = el('tbody');
  for (const c of r.changes) {
    const time = c.start + ' \\u2192 ' + c.end + (c.newEnd && c.newEnd !== c.end ? ' (' + c.newEnd + ')' : '');
    tbody.append(el('tr', {}, [el('td', {cls: 'muted', text: time}), el('td', {cls: 'before', text: c.before}),
      c.after === null ? el('td', {cls: c.merged ? 'muted' : 'gone', text: c.merged ? T.merged : T.removed}) : el('td', {text: c.after})]));
  }
  const parts = [el('p', {text: fmt(T.changes, r.changed, r.total, r.left) + ' \\u00b7 ' + r.encoding + ' \\u2192 ' + r.output}), statsList(r.stats)];
  if (r.changed > r.changes.length) parts.push(el('p', {cls: 'muted', text: fmt(T.more, r.changes.length)}));
  parts.push(el('table', {cls: 'diff'}, [el('thead', {}, [el('tr', {}, ['', T.before, T.after].map((h) => el('th', {text: h})))]), tbody]));
  $('cleanup-result').replaceChildren(el('div', {cls: 'card'}, parts));
}
async function applyCleanup() {
  if (!confirm(T.confirmApply)) return;
  const msg = $('cleanup-msg');
  try {
    const r = await api('api/cleanup/apply', cleanupBody());
    $('cleanup-result').replaceChildren(el('div', {cls: 'card'}, [el('p', {cls: 'msg ok', text: fmt(T.done, r.output)}), statsList(r.stats)]));
    msg.textContent = '';
    await browse(cleanupState.path);
  } catch (e) { show(msg, e.message, false); }
}
async function restoreCleanup() {
  if (!confirm(T.confirmRestore)) return;
  const msg = $('cleanup-msg');
  try {
    await api('api/cleanup/restore', {path: cleanupState.file});
    await browse(cleanupState.path);
    show($('cleanup-msg'), T.restored, true);
  } catch (e) { show(msg, e.message, false); }
}

openTab(loaders[location.hash.slice(1)] ? location.hash.slice(1) : 'providers');
</script>
</body>
</html>
"""
