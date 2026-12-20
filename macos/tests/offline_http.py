"""Install synthetic HTTP responses in an isolated test process, without DNS or TCP."""
from io import BytesIO
import os
import socket
import sys


def install(respond):
    # Everything below runs in a dedicated interpreter. Deny socket access
    # even if the extractor switches to a different networking library.
    def offline(event, args):
        if event in ('socket.connect', 'socket.getaddrinfo'):
            os._exit(77)
    def no_lookup(*args, **kwargs):
        raise socket.gaierror()
    socket.getaddrinfo = no_lookup
    sys.addaudithook(offline)
    from macos.engine import media_requests
    from requests.adapters import HTTPAdapter
    from requests import Response
    from urllib3.response import HTTPResponse

    def send(adapter, request, **kwargs):
        status, headers, body = respond(request)
        result = Response()
        result.request, result.url, result.status_code = request, request.url, status
        result.headers.update(headers)
        result.headers['Content-Length'] = str(len(body))
        result.raw = HTTPResponse(body=BytesIO(body), status=status, headers=result.headers, preload_content=False)
        return result

    HTTPAdapter.send = send
    media_requests.system_settings = lambda: {}
