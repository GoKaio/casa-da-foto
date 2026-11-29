import sys
from pathlib import Path
from urllib.parse import parse_qs

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server import app as studio


def app(environ, start_response):
    if environ.get('PATH_INFO') in ('/api/index', '/api/index.py'):
        query = parse_qs(environ.get('QUERY_STRING', ''))
        path = query.get('_studio_route', [''])[-1]
        if path.startswith(('/api/', '/uploads/')):
            environ = {**environ, 'PATH_INFO': path}
    return studio(environ, start_response)
