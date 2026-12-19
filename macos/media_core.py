"""Process-local adapter for the anonymous, headless upstream media core."""
import os
from pathlib import Path
import tempfile


TOOLS = Path(__file__).resolve().parents[1] / 'ffmpeg'


class MediaError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _disabled(*args, **kwargs):
    raise OSError('Credentials disabled')


class MediaCore:
    """One instance per dedicated interpreter. Never import app before isolation."""
    capabilities = ['anonymous']

    def __init__(self):
        self.home = tempfile.TemporaryDirectory(prefix='link-anonymous-')
        home = self.home.name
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
        core.folder_cookies = lambda: []
        core.browser_mode_cookies = _disabled
        core.site_logged_in = core.site_cookies_fresh = lambda *a, **kw: False
        core.ensure_js_runtime = lambda *a, **kw: None
        self.settings = config.Settings(check_core_update=False, auto_core_update=False,
                                        check_app_update=False, douyin_live=False,
                                        save_subs=False, embed_cover=False, cookie_browser='')

    def close(self):
        self.home.cleanup()
