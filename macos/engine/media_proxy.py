"""Read one macOS proxy snapshot per operation, without consulting a keychain."""
import ctypes as c
import plistlib


def _bind(lib, name, result, *args):
    function = getattr(lib, name)
    function.restype, function.argtypes = result, args
    return function


_CF = c.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
_SC = c.CDLL('/System/Library/Frameworks/SystemConfiguration.framework/SystemConfiguration')
_P = c.c_void_p
_copy = _bind(_SC, 'SCDynamicStoreCopyProxies', _P, _P)
_get = _bind(_CF, 'CFDictionaryGetValue', _P, _P, _P)
_release = _bind(_CF, 'CFRelease', None, _P)
_serialize = _bind(_CF, 'CFPropertyListCreateData', _P, _P, _P, c.c_long, c.c_ulong, _P)
_length = _bind(_CF, 'CFDataGetLength', c.c_long, _P)
_bytes = _bind(_CF, 'CFDataGetBytePtr', _P, _P)


def _value(ref):
    data = _serialize(None, ref, 200, 0, None)  # kCFPropertyListBinaryFormat_v1_0
    if not data:
        raise ValueError
    try:
        return plistlib.loads(c.string_at(_bytes(data), _length(data)))
    finally:
        _release(data)


def system_settings():
    snapshot = _copy(None)
    if not snapshot:
        raise ValueError
    try:
        settings = {}
        for name in ('HTTPEnable', 'HTTPProxy', 'HTTPPort', 'HTTPUser',
                     'HTTPSEnable', 'HTTPSProxy', 'HTTPSPort', 'HTTPSUser',
                     'ExceptionsList', 'ExcludeSimpleHostnames', 'SOCKSEnable',
                     'ProxyAutoConfigEnable', 'ProxyAutoDiscoveryEnable'):
            key = _P.in_dll(_SC, 'kSCPropNetProxies' + name)
            if ref := _get(snapshot, key):
                # Only inspect presence for authentication. Never read usernames,
                # passwords, PAC URLs, scripts, or unrelated services.
                settings[name] = True if name.endswith('User') else _value(ref)
        return settings
    finally:
        _release(snapshot)


_NET = c.CDLL('/System/Library/Frameworks/CFNetwork.framework/CFNetwork')
_url = _bind(_CF, 'CFURLCreateWithBytes', _P, _P, c.c_char_p, c.c_long, c.c_uint32, _P)
_data = _bind(_CF, 'CFDataCreate', _P, _P, c.c_char_p, c.c_long)
_deserialize = _bind(_CF, 'CFPropertyListCreateWithData', _P, _P, _P, c.c_ulong, _P, _P)
_proxies = _bind(_NET, 'CFNetworkCopyProxiesForURL', _P, _P, _P)


def bypass(parts, settings):
    """Use CFNetwork's exception matching without enabling PAC or auto-discovery.

    A fixed marker distinguishes an actual exception from an invalid proxy that
    CFNetwork might otherwise ignore. No connection is made to this endpoint.
    """
    exceptions = settings.get('ExceptionsList', [])
    local = settings.get('ExcludeSimpleHostnames', 0)
    if (not isinstance(exceptions, list) or not all(isinstance(x, str) for x in exceptions)
            or local not in (0, 1)):
        raise ValueError
    if not exceptions and not local:
        return False
    key = parts.scheme.upper()
    encoded = plistlib.dumps({key + 'Enable': 1, key + 'Proxy': 'proxy.invalid', key + 'Port': 80,
                              'ExceptionsList': exceptions, 'ExcludeSimpleHostnames': local})
    address = f'{parts.scheme}://{parts.netloc}/'.encode()
    refs = []

    def keep(ref):
        if not ref:
            raise ValueError
        refs.append(ref)
        return ref

    try:
        url = keep(_url(None, address, len(address), 0x08000100, None))  # UTF-8
        data = keep(_data(None, encoded, len(encoded)))
        proxy = keep(_deserialize(None, data, 0, None, None))
        result, = _value(keep(_proxies(url, proxy)))
        return result['kCFProxyTypeKey'] == 'kCFProxyTypeNone'
    finally:
        for ref in reversed(refs):
            _release(ref)
