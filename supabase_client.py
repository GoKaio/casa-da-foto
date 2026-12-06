import mimetypes
import os
from urllib.parse import quote

import requests
from dotenv import load_dotenv

load_dotenv()

PRIVATE_MARKER = 'supabase-private:'


class SupabaseError(RuntimeError):
    def __init__(self, status, code=None):
        super().__init__('Serviço Supabase indisponível' if code != '40001' else 'Dados alterados em outra operação')
        self.status = status
        self.code = code


def get_supabase_url():
    return (os.environ.get('SUPABASE_URL') or os.environ.get('NEXT_PUBLIC_SUPABASE_URL', '')).rstrip('/')


def get_supabase_key():
    return os.environ.get('SUPABASE_KEY') or os.environ.get('SUPABASE_SERVICE_ROLE_KEY', '')


def is_supabase_configured():
    return bool(get_supabase_url() and get_supabase_key())


def get_auth_header():
    key = get_supabase_key()
    headers = {'apikey': key}
    if key.startswith('eyJ'):
        headers['Authorization'] = f'Bearer {key}'
    return headers


def _request(method, path, *, headers=None, **kwargs):
    try:
        result = requests.request(method, f'{get_supabase_url()}{path}',
                                  headers={**get_auth_header(), **(headers or {})},
                                  timeout=(5, 30), **kwargs)
    except requests.RequestException as error:
        raise SupabaseError(502) from error
    return result


def _raise_for_error(result):
    if not result.ok:
        try:
            content = result.json()
        except ValueError:
            content = {}
        raise SupabaseError(result.status_code, content.get('code'))


def supabase_db(operations, preview=False):
    result = _request('POST', '/rest/v1/rpc/studio_db',
                      json={'operations': operations, 'preview': preview})
    _raise_for_error(result)
    return result.json()


def get_storage_bucket(private=False):
    if private:
        return os.environ.get('SUPABASE_PRIVATE_BUCKET', 'casadafoto-galerias')
    return os.environ.get('SUPABASE_STORAGE_BUCKET', 'casadafoto-uploads')


def _object_path(filename, private):
    if not filename or any(part in ('', '.', '..') for part in filename.split('/')):
        raise ValueError('Caminho de arquivo inválido')
    return f'{quote(get_storage_bucket(private), safe="")}/{quote(filename, safe="/")}'


def upload_para_supabase_storage(file_bytes, filename, content_type=None, private=False, *, overwrite=False):
    if not is_supabase_configured():
        return None
    path = _object_path(filename, private)
    content_type = content_type or mimetypes.guess_type(filename)[0] or 'application/octet-stream'
    result = _request('POST', f'/storage/v1/object/{path}', data=file_bytes,
                      headers={'Content-Type': content_type, 'x-upsert': 'true' if overwrite else 'false'})
    _raise_for_error(result)
    if private:
        return PRIVATE_MARKER + filename
    return f'{get_supabase_url()}/storage/v1/object/public/{path}'


def assinar_upload_supabase(filename, private=True):
    path = _object_path(filename, private)
    result = _request('POST', f'/storage/v1/object/upload/sign/{path}', json={},
                      headers={'x-upsert': 'false'})
    _raise_for_error(result)
    return f'{get_supabase_url()}/storage/v1{result.json()["url"]}'


def arquivo_supabase_existe(filename, private=True):
    path = _object_path(filename, private)
    result = _request('HEAD', f'/storage/v1/object/{path}')
    if result.status_code in (400, 404):
        return False
    _raise_for_error(result)
    return True


def ler_imagem_supabase(value, max_bytes):
    from urllib.parse import unquote

    prefix = f'{get_supabase_url()}/storage/v1/object/public/{get_storage_bucket()}/'
    if value.startswith(PRIVATE_MARKER):
        path = _object_path(value.removeprefix(PRIVATE_MARKER), private=True)
    elif value.startswith(prefix):
        path = _object_path(unquote(value.removeprefix(prefix)), private=False)
    else:
        return b''
    with _request('GET', f'/storage/v1/object/authenticated/{path}', stream=True) as result:
        _raise_for_error(result)
        return result.raw.read(max_bytes + 1)


def remover_arquivo_supabase(value):
    from urllib.parse import unquote

    public_prefix = f'{get_supabase_url()}/storage/v1/object/public/{get_storage_bucket()}/'
    if value.startswith(PRIVATE_MARKER):
        filename = value.removeprefix(PRIVATE_MARKER)
        private = True
    elif value.startswith(public_prefix):
        filename = unquote(value.removeprefix(public_prefix))
        private = False
    else:
        return
    result = _request('DELETE', f'/storage/v1/object/{_object_path(filename, private)}')
    if result.status_code != 404:
        _raise_for_error(result)


def resolver_arquivos_supabase(values, expires_in=3600):
    paths = sorted({value.removeprefix(PRIVATE_MARKER) for value in values
                    if value and value.startswith(PRIVATE_MARKER)})
    if not paths:
        return {}
    bucket = quote(get_storage_bucket(private=True), safe='')
    result = _request('POST', f'/storage/v1/object/sign/{bucket}',
                      json={'paths': paths, 'expiresIn': expires_in})
    _raise_for_error(result)
    base_url = get_supabase_url()
    return {
        f'{PRIVATE_MARKER}{item["path"]}': f'{base_url}/storage/v1{item["signedURL"]}'
        for item in result.json() if item.get('signedURL')
    }


def resolver_arquivo_supabase(value, expires_in=3600, download=False):
    if not value or not value.startswith(PRIVATE_MARKER):
        return value
    url = resolver_arquivos_supabase([value], expires_in).get(value, '')
    return f'{url}&download={quote(download if isinstance(download, str) else "", safe="")}' if url and download else url
