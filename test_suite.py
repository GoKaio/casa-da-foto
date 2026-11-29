import base64
import io
import json
import os
import tempfile
from contextlib import contextmanager
from http.cookies import SimpleCookie
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')
ADMIN = {'login': 'admin-test', 'senha': 'admin-local-test'}


class Client:
    def __init__(self, app):
        self.app = app
        self.cookie = SimpleCookie()

    def request(self, path, method='GET', data=None, status=200, *, content_type=None, headers=None, rewrite=True):
        parts = urlsplit(path)
        env = {}
        setup_testing_defaults(env)
        if isinstance(data, dict):
            data = json.dumps(data).encode()
            content_type = 'application/json'
        body = data or b''
        env.update(REQUEST_METHOD=method, PATH_INFO=parts.path, QUERY_STRING=parts.query,
                   CONTENT_LENGTH=str(len(body)), **{'wsgi.input': io.BytesIO(body)})
        if content_type:
            env['CONTENT_TYPE'] = content_type
        cookie = '; '.join(f'{key}={value.coded_value}' for key, value in self.cookie.items())
        if cookie:
            env['HTTP_COOKIE'] = cookie
        env.update(headers or {})
        if rewrite and parts.path.startswith(('/api/', '/uploads/')):
            routing = urlencode({'_studio_route': parts.path})
            env['PATH_INFO'] = '/api/index'
            env['QUERY_STRING'] = '&'.join(filter(None, (parts.query, routing)))
        result = {}

        def start_response(line, response_headers, exc_info=None):
            result['status'] = int(line.split()[0])
            result['headers'] = dict(response_headers)

        iterable = self.app(env, start_response)
        try:
            payload = b''.join(iterable)
        finally:
            if hasattr(iterable, 'close'):
                iterable.close()
        self.headers = result['headers']
        if 'Set-Cookie' in self.headers:
            self.cookie.load(self.headers['Set-Cookie'])
        assert result['status'] == status, (method, path, result['status'], payload[:1200])
        if self.headers.get('Content-Type', '').startswith('application/json'):
            return json.loads(payload)
        return payload


@contextmanager
def studio():
    with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
        'DB_FILE': str(Path(temp) / 'studio.db'), 'UPLOAD_DIR': str(Path(temp) / 'uploads'),
        'ADMIN_USER': ADMIN['login'], 'ADMIN_PASS': ADMIN['senha'], 'ADMIN_PASS_HASH': '',
        'SECRET_KEY': 'integration-test-key', 'DATABASE_URL': '', 'SUPABASE_DB_URL': '',
        'SUPABASE_URL': '', 'SUPABASE_KEY': '', 'SUPABASE_SERVICE_ROLE_KEY': '',
        'NEXT_PUBLIC_SUPABASE_URL': '', 'VERCEL': '', 'VERCEL_ENV': '',
        'ALLOWED_ORIGINS': 'https://allowed.example',
    }):
        from api.index import app
        import server

        with patch.multiple(server, UPLOAD_DIR=os.environ['UPLOAD_DIR'],
                            ALLOWED_ORIGINS={'https://allowed.example'}):
            Path(os.environ['UPLOAD_DIR']).mkdir(exist_ok=True)
            yield lambda: Client(app)


def test_suite():
    with studio() as client:
        admin, photographer, visitor = client(), client(), client()
        for name in ('index', 'projetos', 'admin-login', 'admin', 'login', 'escolha-fotos'):
            assert b'<!DOCTYPE html>' in visitor.request(f'/{name}.html')[:100]
        css = visitor.request('/styles.css')
        assert all(selector in css for selector in (
            b'.kanban-columns-grid', b'.kanban-item-card', b'.watermark-overlay',
            b'.selection-top-section', b'.proofing-section', b'.summary-card',
        ))
        assert visitor.request('/api/site/fotos', rewrite=False) == []
        with patch.dict(os.environ, {'VERCEL_ENV': 'production'}):
            unavailable = visitor.request('/api/auth/login-fotografo', 'POST',
                                          {'email': 'foto@example.test', 'senha': 'senha-teste'}, status=503)
            assert not unavailable['ok'] and 'Banco de dados indisponível' in unavailable['error']
        for route in ('fotos', 'categorias', 'pacotes'):
            assert visitor.request(f'/api/site/{route}') == []
        assert not visitor.request('/api/galerias', status=401)['ok']
        assert not admin.request('/api/auth/login-admin', 'POST', {}, status=400)['ok']
        assert not admin.request('/api/auth/login-admin', 'POST', {**ADMIN, 'senha': 'incorreta'}, status=401)['ok']
        assert admin.request('/api/auth/login-admin', 'POST', ADMIN)['user']['tipo'] == 'admin'
        assert 'HttpOnly' in admin.headers['Set-Cookie']
        assert admin.request('/api/auth/session')['ok']
        assert admin.request('/api/galerias') == []
        assert not admin.request('/api/auth/inexistente', status=404)['ok']
        assert not admin.request('/api/auth/login-admin', status=405)['ok']

        visitor.request('/api/auth/login-cliente', 'OPTIONS', status=204,
                        headers={'HTTP_ORIGIN': 'https://allowed.example'})
        assert visitor.headers['Access-Control-Allow-Origin'] == 'https://allowed.example'
        visitor.request('/api/auth/login-cliente', 'OPTIONS', status=403,
                        headers={'HTTP_ORIGIN': 'https://other.example'})

        conta = {'nome': 'Fotógrafa', 'email': 'foto@example.test', 'senha': 'fotografa-teste'}
        usuario = admin.request('/api/admin/fotografos', 'POST', conta, status=201)
        assert photographer.request('/api/auth/login-fotografo', 'POST', conta)['user']['tipo'] == 'fotografo'
        photographer.request('/api/admin/fotografos', status=403)

        categoria = admin.request('/api/site/categorias', 'POST', {'nome': 'Gestante'})
        foto = admin.request('/api/upload', 'POST', {'image': base64.b64encode(PNG).decode()}, status=201)
        assert visitor.request(foto['url']) == PNG
        item = admin.request('/api/site/fotos', 'POST', {'titulo': 'Ensaio', 'categoria_nome': 'Gestante', 'arquivo': foto['url']})
        assert visitor.request('/api/site/fotos')[0]['arquivo'] == foto['url']
        admin.request(f"/api/site/fotos/{item['id']}", 'PUT', {'titulo': 'Ensaio atualizado'})
        assert visitor.request('/api/site/fotos')[0]['titulo'] == 'Ensaio atualizado'
        admin.request(f"/api/site/fotos/{item['id']}", 'DELETE')
        admin.request(f"/api/site/categorias/{categoria['id']}", 'DELETE')
        assert visitor.request('/api/site/fotos') == []
        login_foto = admin.request('/api/site/login-foto', 'POST', {'image': base64.b64encode(PNG).decode()})
        assert visitor.request('/api/site/login-foto')['url'] == login_foto['url']
        admin.request(f"/api/admin/fotografos/{usuario['id']}", 'DELETE')
        photographer.request('/api/galerias', status=401)

        admin.request('/api/auth/logout', 'POST')
        assert admin.request('/api/auth/session')['user'] is None
        admin.request('/api/auth/galerias', status=401)


if __name__ == '__main__':
    test_suite()
    print('test_suite: OK')
