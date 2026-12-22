"""Process-local adapter for the headless upstream media core."""
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import tempfile
import threading
from uuid import uuid4


ACCESS_FAILURES = ('access_expired', 'access_denied', 'site_restricted')
RETRY_WITH_CHECKPOINT = (*ACCESS_FAILURES, 'network_failed', 'proxy_failed', 'proxy_unsupported')
TOOLS = Path(__file__).resolve().parents[2] / 'ffmpeg'


class MediaError(Exception):
    def __init__(self, code, **details):
        super().__init__(code)
        self.code = code
        self.details = details


def _disabled(*args, **kwargs):
    raise OSError('Credentials disabled')


def _display(video, result_id, options):
    # Pass only user-facing fields. Raw extractor URLs and headers stay here.
    import math
    import re

    def text(value, limit):
        value = re.sub(r'(?i)https?://\S+', '…', str(value or ''))
        return ' '.join(value.split())[:limit] or None

    def positive(value):
        if isinstance(value, (int, float)) and 0 < value < 2**63 and math.isfinite(value):
            return value
        return None

    streams = {s.get('format_id'): s for s in video.info.get('formats') or []}
    formats = []
    for key, option in options.items():
        primary = streams.get(option.streams[0][0], video.info) if option.streams else video.info
        codec = primary.get('acodec' if option.kind == 'audio' else 'vcodec')
        if codec in ('none', 'unknown'):
            codec = None
        size = positive(option.size)
        formats.append(dict(formatId=key, label=text(option.label, 256) or option.kind,
                            kind=option.kind, codec=text(codec, 48), bitrate=positive(primary.get('tbr')),
                            size=int(size) if size else None))
    return dict(resultId=result_id, title=text(video.title, 512) or '媒体', platform=text(video.platform, 64),
                author=text(video.uploader, 128), duration=positive(video.duration),
                hasCover=bool(video.info.get('thumbnail')), formats=formats)


class MediaCore:
    """One instance per dedicated interpreter. Never import app before isolation."""
    capabilities = ["anonymous", "parse", "resolve", "cover", "release", "download", "cancel", "videoListsV1"]

    def __init__(self):
        self.library = self.jobs = None
        self.results = {}
        self.lock = threading.Lock()
        self.home = tempfile.TemporaryDirectory(prefix='link-anonymous-')
        home = self.home.name
        # The offline harness may only narrow access. It cannot supply a proxy
        # or authorize a non-loopback connection.
        loopback_only = os.environ.get('VD_MEDIA_LOOPBACK_ONLY') == '1'
        os.environ.clear()
        os.environ.update(HOME=home, APPDATA=home, TMPDIR=home, NO_PROXY='*',
                          PATH=str(TOOLS), LANG='en_US.UTF-8')
        # An existing config makes upstream skip even looking for legacy files
        # in the source tree. Never reuse an old import_pending directory.
        data = Path(home, 'VideoDownloader')
        data.mkdir(mode=0o700)
        (data / 'config.json').write_text('{}', encoding='utf-8')

        from app import secure_store
        # set_backend would incorrectly advertise credential support. Reject
        # both directions, including old VDS0 plaintext and file migrations.
        secure_store.protect = secure_store.unprotect = _disabled
        secure_store.read = secure_store.write = secure_store.remove = _disabled
        secure_store.import_plain_cookies = secure_store.dpapi = _disabled
        self.credentials_available = secure_store.available()
        if self.credentials_available:
            raise MediaError('unsafe_environment')

        from app import core, config
        from macos.engine import media_requests, media_subtitles
        from macos.engine.media_access import AccessStore
        from macos.engine.media_selection import install_player_routes
        self.access = AccessStore(loopback_only=loopback_only)
        media_requests.Network.loopback_only = loopback_only
        media_requests.install(core.yt())
        install_player_routes(core.yt().extractors)
        media_subtitles.install()
        core.folder_cookies = lambda: []
        core.browser_mode_cookies = _disabled
        core.site_logged_in = core.site_cookies_fresh = lambda *a, **kw: False
        core.ensure_js_runtime = lambda *a, **kw: None
        self.settings = config.Settings(check_core_update=False, auto_core_update=False,
                                        check_app_update=False, douyin_live=False,
                                        save_subs=False, embed_cover=False, cookie_browser='')

        from macos.engine.media_download import Downloads
        self.downloads = Downloads(self.settings)

    def download(self, result_id, format_id, directory, task_id, update, expected=None, params=None):
        try:
            with self.lock:
                video, formats = self.results[result_id]
            option = formats[format_id]
        except KeyError:
            raise MediaError("invalid_selection") from None
        for name in ('ffmpeg', 'ffprobe'):
            tool = TOOLS / name
            alias = TOOLS / (name + '.exe')
            if not tool.is_file() or not os.access(tool, os.X_OK) or not alias.is_file() or not alias.samefile(tool):
                raise MediaError('missing_tool', tool=name)
        name = None
        if self.library:
            from macos.engine.media_selection import basename
            name = basename(video, option, params, self.library.settings()['naming'])
        return self.downloads.start(video, option, directory, task_id, update, expected, name,
                                    jobs=self.jobs, params=params)

    def cancel(self, task_id):
        self.downloads.cancel(task_id)

    def stop_downloads(self):
        if self.jobs:
            self.jobs.stop_checks()
        if self.downloads is not None:
            self.downloads.close()
            if self.jobs:
                self.jobs.confirm_saved()
            self.downloads = None

    def close(self):
        self.stop_downloads()
        if self.library:
            self.library.close()
        self.home.cleanup()

    def parse(self, url, network=None, *, access_revision=None):
        from app import core
        from macos.engine.media_requests import Network
        # The GUI parser has no completion callback. Use the same synchronous
        # extractor and quality builder so a playlist has exactly one end.
        if access_revision is not None:
            network = Network(access=self.access.lookup(url, access_revision))
        network = network or Network()
        if network.access:
            network.access.check_source(url)
        try:
            options = core.base_options(self.settings, core._Logger())
            options.update(playlistend=64, cachedir=False, mac_network=network)
            info = core.extract(options, url)
        except Exception as exc:
            # The note extractor can receive an HTML login prompt with HTTP
            # 200. Missing or withdrawn notes are a different failure.
            from app.login_check import key_of
            reason = network.failure
            if not reason and key_of(url) == 'xiaohongshu.com':
                if core.needs_login(str(exc)):
                    reason = 'site_restricted'
                elif network.xiaohongshu_hint:
                    reason = network.xiaohongshu_hint
                elif ('小红书没有返回笔记内容' in str(exc)
                      and not parse_qs(urlsplit(url).query).get('xsec_token')):
                    reason = 'share_required'
            raise MediaError(reason or 'parse_failed') from exc
        entries = info.get('entries') if info.get('_type') == 'playlist' else [info]
        for item in (entries or [])[:64]:
            if not item or item.get('is_live') or item.get('_type', 'video') != 'video':
                continue
            # As in the desktop Parser, discard the extractor’s default selection.
            item = core.yt().YoutubeDL.sanitize_info(item, True)
            video = core.Parser._make(url, item, self.settings)
            if not item.get('title') and not item.get('id'):
                video.title = 'Media'  # Never use the request URL as the fallback filename.
            video.options = [o for o in video.options if o.kind in ('video', 'audio') and not o.convert]
            if not video.options:
                continue
            video.access = network.access
            if video.access:
                video.access.guard(video.title, video.platform, video.uploader, *video.options)
            result_id = uuid4().hex
            formats = {uuid4().hex: option for option in video.options}
            display = _display(video, result_id, formats)
            address = urlsplit(url)
            if (address.hostname == 'www.bilibili.com' and address.path.startswith('/video/')
                    and not parse_qs(address.query).get('p')):
                display['needsEpisode'] = address.path.strip('/').split('/')[-1] != network.single_episode
            if self.library:
                from macos.engine.media_selection import previews
                for item in display['formats']:
                    item.update(previews(video, formats[item['formatId']]))
            if video.access:
                video.access.guard(display)
            yield display, video, formats

    def retain(self, result_id, video, formats):
        with self.lock:
            if len(self.results) >= 64:
                del self.results[next(iter(self.results))]
            self.results[result_id] = video, formats

    def cover_url(self, result_id):
        with self.lock:
            if result_id not in self.results:
                raise MediaError('invalid_selection')
            video, _ = self.results[result_id]
            return video.info.get('thumbnail')

    def fetch_cover(self, result_id):
        from macos.engine.media_requests import fetch_cover
        with self.lock:
            if result_id not in self.results:
                return None
            video, _ = self.results[result_id]
        return fetch_cover(video.info.get('thumbnail'), video.access)

    def release(self, result_id):
        with self.lock:
            if self.results.pop(result_id, None) is None:
                raise MediaError('invalid_selection')
