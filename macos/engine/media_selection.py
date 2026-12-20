"""A bounded visible name and an opaque reconstruction key for a media choice."""
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from macos.engine.media_core import MediaError


def visible(text, fallback, limit=140):
    text = unquote(str(text or ''))
    if re.search(r'(?i)https?://|[?&=]|cookie|bearer|authorization|signature|token|password|'
                 r'提取码|口令|[a-zA-Z0-9_-]{32,}', text):
        return fallback
    text = ''.join(' ' if unicodedata.category(c).startswith('C') or c in '/:\\' else c for c in text)
    return ' '.join(text.split()).encode()[:limit].decode(errors='ignore').strip(' .') or fallback


def previews(video, option):
    title = visible(video.title, '媒体')
    tag = visible(option.tag, '音频' if option.kind == 'audio' else '原画质', 50)
    info = video.info
    track = next((f for f in info.get('formats') or [] if f.get('format_id') == option.format), info)
    ext = 'mp4' if '+' in option.format else track.get('ext', '')
    return dict(basenameTitle=title, basenameQuality=f'{title} [{tag}]',
                extension=ext if isinstance(ext, str) and re.fullmatch('[a-z0-9]{1,8}', ext) else '')


def basename(video, option, params, naming):
    if 'basename' not in params:
        return previews(video, option)['basenameTitle' if naming == 'title' else 'basenameQuality']
    name = params['basename']
    if (not isinstance(name, str) or not name.strip() or name.strip().startswith('.')
            or len(name.strip().encode()) > 200 or any(
                c in '/:\\' or unicodedata.category(c).startswith('C') for c in name)):
        raise MediaError('invalid_name')
    return name.strip()
