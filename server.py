"""
Casa da Foto Studio - Servidor Full Stack com Segurança Completa
Tecnologias: Python 3.14 · Bottle 0.13 · SQLite3 · bcrypt
Segurança: Rate Limiting · Bcrypt · Security Headers · CORS · Input Validation · Audit Log
"""

import os
import json
import re
import time
import hashlib
import secrets
import sqlite3
import base64
import uuid
import tempfile
import hmac
from io import BytesIO
from contextlib import closing
from datetime import datetime, time as clock_time, timedelta, timezone
from urllib.parse import quote
from collections import defaultdict
from functools import wraps
from bottle import Bottle, request, response, static_file, run, abort, HTTPResponse, BaseRequest
from PIL import Image, ImageDraw, ImageFont, ImageOps, UnidentifiedImageError
BaseRequest.MEMFILE_MAX = 50 * 1024 * 1024  # 50 MB (permite uploads de fotos e logos em alta resolução)

# Carrega variáveis de ambiente (.env se existir, caso contrário usa padrões)
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from db import (DatabaseUnavailable, get_connection, init_db, verificar_senha, hash_senha, get_site_textos,
                update_site_textos, is_serverless_env, lock_galeria)
from supabase_client import (PRIVATE_MARKER, SupabaseError, arquivo_supabase_existe,
                             assinar_upload_supabase, get_supabase_url, is_supabase_configured, ler_imagem_supabase,
                             remover_arquivo_supabase, resolver_arquivo_supabase,
                             resolver_arquivos_supabase, upload_para_supabase_storage)

# ── Inicializa banco de dados ─────────────────────────────────────────────────
try:
    init_db()
except Exception as e:
    print(f"[Init DB] Aviso ao inicializar banco: {e}")

app = Bottle()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.environ.get('UPLOAD_DIR') or os.path.join(BASE_DIR, 'uploads')
try:
    os.makedirs(UPLOAD_DIR, exist_ok=True)
except OSError:
    UPLOAD_DIR = tempfile.mkdtemp(prefix='casa-uploads-')

def salvar_imagem_upload(file_bytes: bytes, filename: str, private=False) -> str:
    if is_supabase_configured():
        return upload_para_supabase_storage(file_bytes, filename, private=private)
    if is_serverless_env():
        halt_json('Configure o Storage para receber uploads neste ambiente.', 503)
    with open(os.path.join(UPLOAD_DIR, filename), 'wb') as f:
        f.write(file_bytes)
    return f'/uploads/{filename}'


def resolve_assets(rows, *keys):
    values = [row.get(key) for row in rows for key in keys]
    signed = resolver_arquivos_supabase(values)
    for row in rows:
        for key in keys:
            value = row.get(key)
            if isinstance(value, str) and value.startswith(PRIVATE_MARKER):
                row[key] = signed.get(value, '')
    return rows

# ── Configurações de Segurança ────────────────────────────────────────────────
SECRET_KEY = os.environ.get('SECRET_KEY') or (
    '' if is_serverless_env() else secrets.token_hex(32)
)
DEBUG             = os.environ.get('DEBUG', 'false').lower() == 'true'
RATE_LIMIT_GERAL  = int(os.environ.get('RATE_LIMIT_PER_MIN', 120))
RATE_LIMIT_AUTH   = int(os.environ.get('RATE_LIMIT_AUTH_PER_MIN', 15))
ALLOWED_ORIGINS = {origin.strip() for origin in os.environ.get('ALLOWED_ORIGINS', '').split(',') if origin.strip()}
SESSION_COOKIE = 'casa_session'
SESSION_DURATION = 8 * 60 * 60
STUDIO_TIMEZONE = timezone(timedelta(hours=-4))

# ── Rate Limiting: armazenamento in-memory por IP ─────────────────────────────
_rate_store = defaultdict(list)          # IP -> [timestamps]
_blocked_ips = {}                         # IP -> desbloqueio em Unix timestamp
MAX_CONSECUTIVE_FAILURES = 10
BLOCK_DURATION_SECONDS   = 60 * 15       # 15 minutos

def get_client_ip() -> str:
    """Obtém IP real do cliente respeitando proxies confiáveis."""
    x_forwarded = request.environ.get('HTTP_X_FORWARDED_FOR', '')
    if x_forwarded:
        return x_forwarded.split(',')[0].strip()
    return request.environ.get('REMOTE_ADDR', '0.0.0.0')

def is_ip_blocked(ip: str) -> bool:
    """Verifica se IP está bloqueado temporariamente."""
    if ip in ('127.0.0.1', 'localhost', '::1', '0.0.0.0') or ip.startswith('127.'):
        return False
    blocked_until = _blocked_ips.get(ip)
    if blocked_until and time.time() < blocked_until:
        return True
    if ip in _blocked_ips and time.time() >= _blocked_ips[ip]:
        del _blocked_ips[ip]
    return False

def check_rate_limit(ip: str, limit_per_min: int = RATE_LIMIT_GERAL) -> bool:
    """True = dentro do limite; False = bloqueado por excesso."""
    if ip in ('127.0.0.1', 'localhost', '::1', '0.0.0.0') or ip.startswith('127.'):
        return True
    now = time.time()
    # Remove timestamps mais velhos que 60s
    key = (ip, request.route.rule, request.method)
    _rate_store[key] = [t for t in _rate_store[key] if now - t < 60]
    if len(_rate_store[key]) >= limit_per_min:
        return False
    _rate_store[key].append(now)
    return True

def rate_limit(limit: int = RATE_LIMIT_GERAL):
    """Decorator de rate limiting para rotas."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            ip = get_client_ip()
            if is_ip_blocked(ip):
                return json_response({'error': 'IP bloqueado temporariamente por excesso de tentativas.'}, 429)
            if not check_rate_limit(ip, limit):
                _blocked_ips[ip] = time.time() + BLOCK_DURATION_SECONDS
                audit(ip, request.path, request.method, None, 'RATE_LIMIT_BLOCK',
                      f'IP bloqueado por exceder {limit} req/min', 429)
                return json_response({'error': 'Muitas requisições. Aguarde alguns minutos.'}, 429)
            return fn(*args, **kwargs)
        return wrapper
    return decorator

# ── Helpers de Resposta ───────────────────────────────────────────────────────

import decimal
from datetime import date

class CustomJSONEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, (datetime, date)):
            return obj.isoformat()
        if isinstance(obj, decimal.Decimal):
            return float(obj)
        return super().default(obj)

def json_response(data, status: int = 200):
    if isinstance(data, dict):
        data.setdefault('ok', 200 <= status < 300 and data.get('success', True))
    response.content_type = 'application/json; charset=utf-8'
    response.status = status
    return json.dumps(data, ensure_ascii=False, cls=CustomJSONEncoder)

def get_body() -> dict:
    try:
        if isinstance(request.json, dict):
            return request.json
    except Exception:
        pass
    try:
        if hasattr(request, 'body') and request.body:
            raw = request.body.read()
            if raw:
                parsed = json.loads(raw.decode('utf-8'))
                return parsed if isinstance(parsed, dict) else {}
    except Exception:
        pass
    return {}

# ── Sanitização e Validação de Input ─────────────────────────────────────────

def sanitize_str(value: str, max_len: int = 300) -> str:
    """Remove caracteres perigosos e limita tamanho."""
    if not isinstance(value, str):
        return ''
    # Remove tags HTML/script
    value = re.sub(r'<[^>]*>', '', value)
    # Remove sequências de injeção SQL básicas (a defesa principal é parameterized queries)
    value = value.strip()
    return value[:max_len]

def is_valid_email(email: str) -> bool:
    pattern = r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$'
    return bool(re.match(pattern, email))

def is_valid_status_projeto(s: str) -> bool:
    return s in ('novos', 'andamento', 'revisao', 'entrega', 'finalizados', 'prova')

def is_valid_status_foto(s: str) -> bool:
    return s in ('pacote', 'extra', 'nao_selecionada')

# ── Log de Auditoria ──────────────────────────────────────────────────────────

def audit(ip, rota, metodo, usuario_id, acao, detalhe='', status=200):
    try:
        conn = get_connection()
        conn.execute("""
        INSERT INTO audit_log (ip, rota, metodo, usuario_id, acao, detalhe, status)
        VALUES (?,?,?,?,?,?,?)
        """, (ip, rota, metodo, usuario_id, acao, detalhe[:500], status))
        conn.commit()
        conn.close()
    except Exception:
        pass  # Não deixa falha no log quebrar a requisição

# ── Log de Erros do Sistema (Frontend e Backend) ─────────────────────────────

def log_error(origem: str, mensagem: str, detalhe: str = '', rota: str = '', ip: str = None, user_agent: str = None):
    try:
        if not ip:
            ip = get_client_ip()
        if not user_agent and hasattr(request, 'headers'):
            user_agent = request.headers.get('User-Agent', '')[:250]
        conn = get_connection()
        conn.execute("""
        INSERT INTO error_log (origem, mensagem, detalhe, rota, ip, user_agent)
        VALUES (?,?,?,?,?,?)
        """, (origem[:20], mensagem[:500], detalhe[:2000], rota[:250], ip[:50], (user_agent or '')[:250]))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[LogError] Falha ao registrar erro: {e}")

# ── Hook: Security Headers em TODAS as respostas ─────────────────────────────

@app.hook('after_request')
def set_security_headers():
    # Previne ataques de clickjacking
    response.headers['X-Frame-Options'] = 'DENY'
    # Previne MIME-type sniffing
    response.headers['X-Content-Type-Options'] = 'nosniff'
    # XSS Protection (para browsers legados)
    response.headers['X-XSS-Protection'] = '1; mode=block'
    # Controle de cache para dados sensíveis
    if request.path.startswith('/api/') and not response.get_header('Cache-Control'):
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
        response.headers['Pragma'] = 'no-cache'
    # Content Security Policy
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: blob: https:; "
        "connect-src 'self' https://*.supabase.co "
        f"{os.environ.get('SUPABASE_URL', '').rstrip('/')}; "
        "frame-ancestors 'none';"
    )
    # Referrer Policy
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    # Permissions Policy
    response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
    # HSTS (só em produção HTTPS)
    if not DEBUG:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'

@app.hook('before_request')
def before_request_hook():
    path = request.path
    if not path.startswith('/api/'):
        return
    origin = request.headers.get('Origin')
    response.headers['Vary'] = 'Origin'
    if origin:
        if origin != request.urlparts.scheme + '://' + request.urlparts.netloc and origin not in ALLOWED_ORIGINS:
            if request.method not in ('GET', 'HEAD'):
                halt_json('Origem não permitida.', 403)
        else:
            set_cors_headers(origin)
    if request.method == 'OPTIONS':
        raise HTTPResponse(status=204, headers=dict(response.headers))

    if path.startswith('/api/auth/') or path == '/api/log/error':
        return
    if request.method == 'POST' and path in ('/api/contato', '/api/site/contato'):
        return
    if request.method in ('GET', 'HEAD') and path in PUBLIC_READS:
        return

    user = session_user()
    if not user:
        halt_json('Entre para acessar este recurso.', 401)
    if user['tipo'] == 'admin':
        return
    if user['tipo'] == 'fotografo' and not path.startswith('/api/admin/'):
        with closing(get_connection()) as conn:
            if conn.execute("SELECT id FROM usuarios WHERE id=? AND tipo='fotografo' AND ativo=1", (user['id'],)).fetchone():
                return
        halt_json('Sessão expirada. Entre novamente.', 401)
    if user['tipo'] in ('cliente', 'galeria'):
        match = re.fullmatch(r'/api/galeria/(\d+)(/fotos(?:/\d+/(?:comentarios|prova))?)?|/api/entrega/(\d+)(?:/fotos/\d+/download|/zip)?', path)
        if match and request.method in ('GET', 'HEAD'):
            require_gallery(int(match[1] or match[3]))
            return
        match = re.fullmatch(r'/api/galeria/(\d+)/(?:fotos/\d+/(?:status|toggle|comentarios)|enviar-selecao)', path)
        if match and request.method in ('POST', 'PUT'):
            require_gallery(int(match[1]))
            return
        if re.fullmatch(r'/api/portal/[^/]+(?:/album/\d+(?:/select)?)?', path):
            return
    halt_json('Acesso negado.', 403)


PUBLIC_READS = {'/api/site/' + name for name in (
    'categorias', 'fotos', 'logo-info', 'logo', 'login-foto', 'marca-dagua', 'pacotes', 'textos'
)}
PUBLIC_READS.add('/api/categorias')


def set_cors_headers(origin):
    response.headers['Access-Control-Allow-Origin'] = origin
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
    response.headers['Access-Control-Allow-Credentials'] = 'true'


def halt_json(message, status):
    body = json_response({'error': message}, status)
    raise HTTPResponse(body, status=status, headers=dict(response.headers))


def session_user():
    if not SECRET_KEY:
        return None
    raw = request.get_cookie(SESSION_COOKIE, '')
    if isinstance(raw, str) and re.fullmatch(r'[a-zA-Z0-9_=-]+\.[a-f0-9]{64}', raw):
        payload, signature = raw.split('.', 1)
        if hmac.compare_digest(signature, session_signature(payload)):
            value = json.loads(base64.urlsafe_b64decode(payload))
            if value['exp'] > time.time():
                return value['user']
    return None


def session_signature(payload):
    return hmac.new(SECRET_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()


def cookie_options():
    return {'path': '/', 'httponly': True, 'samesite': 'Lax',
            'secure': bool(os.getenv('VERCEL')) or request.urlparts.scheme == 'https'}


def start_session(user, galerias=None, remember=False):
    if not SECRET_KEY:
        return json_response({'error': 'Autenticação indisponível.'}, 503)
    value = {'user': user, 'exp': int(time.time()) + SESSION_DURATION}
    payload = base64.urlsafe_b64encode(json.dumps(value).encode()).decode()
    options = cookie_options()
    if remember:
        options['max_age'] = SESSION_DURATION
    response.set_cookie(SESSION_COOKIE, f'{payload}.{session_signature(payload)}', **options)
    public = {key: value for key, value in user.items() if key != 'codigo_hash'}
    return json_response({'success': True, 'user': public, 'galerias': galerias or []})


def gallery_scope(conn, user, galeria_id=None):
    columns = ('g.id, g.nome, g.categoria, g.prazo_selecao, g.horario_prazo, '
               'g.status_galeria, g.selecao_bloqueada, g.permitir_download, '
               'g.download_liberado_em, g.prazo_download_dias')
    if user['tipo'] == 'galeria':
        if galeria_id is not None and galeria_id != user['galeria_id']:
            return []
        row = conn.execute(f"""
            SELECT {columns}, g.senha_galeria FROM galerias g
            LEFT JOIN projetos p ON p.id = g.projeto_id
            WHERE g.id = ? AND COALESCE(p.visibilidade, 'ativo') <> 'lixeira'
        """, (user['galeria_id'],)).fetchone()
        if not row or code_digest(row['senha_galeria'] or '') != user['codigo_hash']:
            return []
        return [gallery_summary(row)]
    if user['tipo'] != 'cliente':
        return []
    only_gallery = 'AND g.id = ?' if galeria_id is not None else ''
    params = (user['id'], galeria_id) if galeria_id is not None else (user['id'],)
    return [gallery_summary(row) for row in conn.execute(f'''
        SELECT DISTINCT {columns}
        FROM galerias g JOIN destinatarios d ON d.galeria_id = g.id
        JOIN usuarios u ON u.id = ? AND u.tipo = 'cliente' AND u.ativo = 1
        LEFT JOIN projetos p ON p.id = g.projeto_id
        WHERE (d.cliente_id = u.id OR (d.cliente_id IS NULL AND
              (LOWER(d.email) = LOWER(u.email) OR LOWER(d.email) = LOWER(u.login))))
              AND COALESCE(p.visibilidade, 'ativo') <> 'lixeira' {only_gallery}
        ORDER BY g.id DESC
    ''', params).fetchall()]


def gallery_summary(row):
    entrega = download_enabled(row)
    prazo = download_deadline(row) if entrega else selection_deadline(row)
    encerrada = bool(prazo and prazo <= datetime.now(STUDIO_TIMEZONE))
    estado = ('Liberada para download' if entrega and not encerrada else
              'Expirada' if entrega else
              'Aguardando edição' if row['selecao_bloqueada'] else
              'Expirada' if encerrada else 'Em seleção')
    return {**{key: row[key] for key in ('id', 'nome', 'categoria', 'prazo_selecao', 'horario_prazo',
                                        'status_galeria', 'selecao_bloqueada')},
            'estado_cliente': estado, 'prazo_iso': prazo.isoformat() if prazo else None}


def require_gallery(galeria_id):
    user = session_user()
    if user and user['tipo'] in ('admin', 'fotografo'):
        return
    if user:
        conn = get_connection()
        try:
            if gallery_scope(conn, user, galeria_id):
                return
        finally:
            conn.close()
    halt_json('Galeria não encontrada.', 404)


def code_digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


@app.post('/api/auth/logout')
def api_logout():
    response.delete_cookie(SESSION_COOKIE, **cookie_options())
    return json_response({'success': True})


@app.get('/api/auth/session')
@app.get('/api/auth/galerias')
def api_auth_session():
    user = session_user()
    if not user:
        return missing_session()
    galerias = []
    if user['tipo'] != 'admin':
        conn = get_connection()
        try:
            if user['tipo'] != 'galeria':
                row = conn.execute('SELECT nome FROM usuarios WHERE id = ? AND tipo = ? AND ativo = 1', (user['id'], user['tipo'])).fetchone()
                if not row:
                    return missing_session()
                user['nome'] = row['nome']
            galerias = gallery_scope(conn, user)
            if user['tipo'] == 'galeria' and not galerias:
                return missing_session()
        finally:
            conn.close()
    public = {key: value for key, value in user.items() if key != 'codigo_hash'}
    return json_response({'success': True, 'user': public, 'galerias': galerias})


def missing_session():
    if request.path.endswith('/session'):
        return json_response({'user': None, 'galerias': []})
    return json_response({'error': 'Sessão expirada. Entre novamente.'}, 401)

@app.post('/api/auth/login-admin')
@rate_limit(RATE_LIMIT_AUTH)
def api_login_admin():
    data = get_body()
    login = sanitize_str(data.get('login'), 150)
    senha = data.get('senha')
    if not login or not isinstance(senha, str) or not 0 < len(senha) <= 200:
        return json_response({'error': 'Login e senha são obrigatórios.'}, 400)

    admin_user = os.getenv('ADMIN_USER', '')
    admin_hash = os.getenv('ADMIN_PASS_HASH', '')
    admin_pass = os.getenv('ADMIN_PASS', '')
    if not admin_user or not (admin_hash or admin_pass):
        return json_response({'error': 'Acesso administrativo indisponível.'}, 503)
    senha_ok = verificar_senha(senha, admin_hash) if admin_hash else hmac.compare_digest(senha.encode(), admin_pass.encode())
    if senha_ok and hmac.compare_digest(login.encode(), admin_user.encode()):
        audit(get_client_ip(), request.path, 'POST', None, 'LOGIN_ADMIN_OK')
        return start_session({'id': None, 'nome': admin_user, 'login': admin_user, 'tipo': 'admin'},
                             remember=data.get('manter') is True)
    return invalid_login()


def invalid_login():
    audit(get_client_ip(), request.path, 'POST', None, 'LOGIN_FAIL', status=401)
    time.sleep(0.3)
    return json_response({'error': 'Login ou senha incorretos.'}, 401)


def normalized_phone(value):
    return re.sub(r'[^0-9]', '', value) if isinstance(value, str) else ''


@app.post('/api/auth/login-fotografo')
@app.post('/api/auth/login-cliente')
@rate_limit(RATE_LIMIT_AUTH)
def api_login_user():
    data = get_body()
    login = sanitize_str(data.get('login') or data.get('email'), 150).lower()
    senha = data.get('senha')
    if not login or not isinstance(senha, str) or not 0 < len(senha.encode()) <= 72:
        return json_response({'error': 'Login e senha são obrigatórios.'}, 400)

    tipo = 'cliente' if request.path.endswith('-cliente') else 'fotografo'
    telefone = normalized_phone(login) if re.fullmatch(r'[0-9()+ .-]+', login) else ''
    conn = get_connection()
    try:
        users = conn.execute("""
            SELECT id, nome, login, email, tipo, senha_hash FROM usuarios
            WHERE ativo = 1 AND tipo = ? AND (
                LOWER(login) = ? OR LOWER(email) = ? OR (telefone = ? AND telefone <> '')
            )
        """, (tipo, login, login, telefone)).fetchall()
        if len(users) == 1 and verificar_senha(senha, users[0]['senha_hash']):
            user = dict(users[0])
            user.pop('senha_hash')
            galerias = gallery_scope(conn, user)
            if tipo == 'cliente':
                user['galeria_id'] = galerias[0]['id'] if galerias else None
                conn.execute("""
                    UPDATE destinatarios SET ultimo_acesso = ?,
                        total_acessos = COALESCE(total_acessos, 0) + 1
                    WHERE cliente_id = ? OR (cliente_id IS NULL AND (LOWER(email) = ? OR LOWER(email) = ?))
                """, (datetime.now(STUDIO_TIMEZONE).isoformat(), user['id'], (user.get('email') or '').lower(), (user.get('login') or '').lower()))
            conn.execute('UPDATE usuarios SET ultimo_login = ?, tentativas_login = 0 WHERE id = ?',
                         (datetime.now(STUDIO_TIMEZONE).isoformat(), user['id']))
            conn.commit()
            audit(get_client_ip(), request.path, 'POST', user['id'], 'LOGIN_OK')
            return start_session(user, galerias, remember=data.get('manter') is True)
    finally:
        conn.close()
    return invalid_login()


@app.post('/api/auth/acesso')
@rate_limit(RATE_LIMIT_AUTH)
def api_login_gallery():
    data = get_body()
    codigo = sanitize_str(data.get('codigo'), 100)
    galeria_id = data.get('galeria_id')
    if not codigo:
        return json_response({'error': 'Informe o código da galeria.'}, 400)
    if codigo == 'casadafoto2026':
        return invalid_login()
    conn = get_connection()
    try:
        sql = 'SELECT id, nome FROM galerias WHERE senha_galeria = ?'
        params = [codigo]
        if galeria_id not in (None, ''):
            if not str(galeria_id).isdigit() or len(str(galeria_id)) > 18:
                return json_response({'error': 'Galeria inválida.'}, 400)
            sql += ' AND id = ?'
            params.append(int(galeria_id))
        rows = conn.execute(sql + ' LIMIT 2', params).fetchall()
        if len(rows) == 1:
            user = {'id': None, 'tipo': 'galeria', 'nome': rows[0]['nome'],
                    'galeria_id': rows[0]['id'], 'codigo_hash': code_digest(codigo)}
            galerias = gallery_scope(conn, user)
            if galerias:
                return start_session(user, galerias)
    finally:
        conn.close()
    return invalid_login()


CLIENT_FIELDS = 'id, nome, email, login, telefone, ativo'
CLIENT_GALLERY_LINK = """(d.cliente_id = u.id OR (d.cliente_id IS NULL AND
                  (LOWER(d.email)=LOWER(u.email) OR LOWER(d.email)=LOWER(u.login))))"""



@app.get('/api/clientes')
@rate_limit()
def api_get_clientes():
    conn = get_connection()
    try:
        rows = conn.execute(f"""
            SELECT {CLIENT_FIELDS}, (
                SELECT COUNT(DISTINCT d.galeria_id) FROM destinatarios d WHERE {CLIENT_GALLERY_LINK}
            ) AS total_galerias
            FROM usuarios u WHERE tipo='cliente' ORDER BY LOWER(nome), id
        """).fetchall()
        return json_response({'clientes': [dict(row) for row in rows]})
    finally:
        conn.close()


@app.get('/api/clientes/<cliente_id:int>/galerias')
@rate_limit()
def api_get_cliente_galerias(cliente_id):
    with closing(get_connection()) as conn:
        if not get_cliente(conn, cliente_id):
            return json_response({'error': 'Cliente não encontrado.'}, 404)
        rows = conn.execute(f"""
            SELECT DISTINCT g.id, g.nome, g.categoria, g.status_galeria
            FROM galerias g JOIN destinatarios d ON d.galeria_id=g.id
            JOIN usuarios u ON u.id=? WHERE {CLIENT_GALLERY_LINK}
            ORDER BY g.id DESC
        """, (cliente_id,)).fetchall()
        return json_response({'galerias': [dict(row) for row in rows]})


@app.post('/api/clientes')
@app.put('/api/clientes/<cliente_id:int>')
@rate_limit()
def api_save_cliente(cliente_id=None):
    conn = get_connection()
    try:
        data = get_body()
        existing = get_cliente(conn, cliente_id) if cliente_id is not None else None
        if cliente_id is not None and not existing:
            return json_response({'error': 'Cliente não encontrado.'}, 404)
        galeria_id = data.get('galeria_id')
        if galeria_id is not None:
            if type(galeria_id) is not int or not 0 < galeria_id < 2147483648:
                return json_response({'error': 'Galeria inválida.'}, 400)
            if not conn.execute('SELECT id FROM galerias WHERE id=?', (galeria_id,)).fetchone():
                return json_response({'error': 'Galeria não encontrada.'}, 404)
        cliente = save_cliente(conn, data, existing)
        if galeria_id is not None:
            linked = conn.execute(f"""
                SELECT d.id FROM destinatarios d JOIN usuarios u ON u.id=?
                WHERE d.galeria_id=? AND {CLIENT_GALLERY_LINK} LIMIT 1
            """, (cliente['id'], galeria_id)).fetchone()
            if not linked:
                link_cliente(conn, galeria_id, cliente)
        conn.commit()
        return json_response({'success': True, 'id': cliente['id'], 'cliente': cliente}, 200 if existing else 201)
    finally:
        conn.close()


@app.delete('/api/clientes/<cliente_id:int>')
@rate_limit()
def api_delete_cliente(cliente_id):
    conn = get_connection()
    try:
        cliente = get_cliente(conn, cliente_id)
        if not cliente:
            return json_response({'error': 'Cliente não encontrado.'}, 404)
        conn.execute("""
            DELETE FROM destinatarios WHERE cliente_id = ? OR
                (cliente_id IS NULL AND (LOWER(email) = ? OR LOWER(email) = ?))
        """, (cliente_id, (cliente['email'] or '').lower(), (cliente['login'] or '').lower()))
        conn.execute("DELETE FROM usuarios WHERE id = ? AND tipo = 'cliente'", (cliente_id,))
        conn.commit()
        return json_response({'success': True, 'deleted': cliente_id})
    finally:
        conn.close()


def get_cliente(conn, cliente_id):
    if not str(cliente_id).isdigit() or len(str(cliente_id)) > 18:
        return None
    return conn.execute(f"SELECT {CLIENT_FIELDS} FROM usuarios WHERE id = ? AND tipo = 'cliente'",
                        (int(cliente_id),)).fetchone()


def save_cliente(conn, data, existing=None):
    fields = dict(existing) if existing else {}
    fields.update({key: data[key] for key in ('nome', 'email', 'login', 'telefone') if key in data})
    nome = sanitize_str(fields.get('nome'), 120)
    email = sanitize_str(fields.get('email'), 150).lower()
    login = sanitize_str(fields.get('login'), 150).lower() or email
    telefone = normalized_phone(fields.get('telefone'))
    senha = data.get('senha', '')
    if not nome or not email or not is_valid_email(email) or len(telefone) > 18:
        halt_json('Informe o nome e um e-mail válido.', 400)
    if (senha or not existing) and (
        not isinstance(senha, str) or len(senha) < 8 or len(senha.encode()) > 72
    ):
        halt_json('A senha deve ter pelo menos 8 caracteres e até 72 bytes.', 400)
    existing_id = existing['id'] if existing else 0
    conflict = conn.execute("""
        SELECT id FROM usuarios WHERE id <> ? AND (
            LOWER(email) IN (?, ?) OR LOWER(login) IN (?, ?) OR (telefone <> '' AND telefone = ?)
        )
    """, (existing_id, email, login, email, login, telefone)).fetchone()
    if conflict:
        halt_json('E-mail, login ou telefone já cadastrado.', 409)
    if existing:
        conn.execute('UPDATE usuarios SET nome=?, email=?, login=?, telefone=? WHERE id=?',
                     (nome, email, login, telefone, existing_id))
        conn.execute("""
            UPDATE destinatarios SET nome=?, email=? WHERE cliente_id=? OR
                (cliente_id IS NULL AND (LOWER(email)=? OR LOWER(email)=?))
        """, (nome, email, existing_id, (existing['email'] or '').lower(), (existing['login'] or '').lower()))
        if senha:
            conn.execute('UPDATE usuarios SET senha_hash=? WHERE id=?', (hash_senha(senha), existing_id))
        cliente_id = existing_id
    else:
        cliente_id = conn.execute("""
            INSERT INTO usuarios (tipo, nome, email, login, telefone, senha_hash, avatar, ativo)
            VALUES ('cliente', ?, ?, ?, ?, ?, 'CL', 1)
        """, (nome, email, login, telefone, hash_senha(senha))).lastrowid
    return {'id': cliente_id, 'nome': nome, 'email': email, 'login': login, 'telefone': telefone, 'ativo': 1}


def link_cliente(conn, galeria_id, cliente, permissao='Pode selecionar fotos'):
    row = conn.execute("""
        SELECT id FROM destinatarios WHERE galeria_id=? AND
              (cliente_id=? OR (cliente_id IS NULL AND LOWER(email)=?)) ORDER BY id LIMIT 1
    """, (galeria_id, cliente['id'], cliente['email'].lower())).fetchone()
    if row:
        conn.execute('UPDATE destinatarios SET cliente_id=?, permissao=? WHERE id=?',
                     (cliente['id'], permissao, row['id']))
        return row['id']
    return conn.execute("""
        INSERT INTO destinatarios (galeria_id, cliente_id, nome, email, permissao, principal,
                                   status_convite, data_convite, ultimo_acesso, total_acessos)
        VALUES (?, ?, ?, ?, ?, 0, 'Convite preparado', ?, 'Aguardando acesso', 0)
    """, (galeria_id, cliente['id'], cliente['nome'], cliente['email'], permissao,
          datetime.now(STUDIO_TIMEZONE).isoformat())).lastrowid


@app.get('/api/projetos')
@rate_limit()
def api_get_projetos():
    try:
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute("""
            SELECT p.*, g.id as galeria_id, g.nome as nome_projeto, g.prazo_selecao as prazo_galeria,
                   COALESCE(g.status_galeria, 'Aguardando seleção') as status_galeria,
                   COALESCE(g.selecao_bloqueada, 0) as selecao_bloqueada,
                   COALESCE(g.link_drive, '') as link_drive,
                   COALESCE(g.mensagem_acesso, '') as mensagem_acesso,
                   COALESCE(g.foto_capa, p.avatar_img, 'assets/logo/logo.png') as foto_capa,
                   (SELECT COUNT(*) FROM fotos f WHERE f.galeria_id = g.id) as total_fotos,
                   (SELECT MAX(a.criado_em) FROM atividades a WHERE a.galeria_id = g.id
                    AND a.titulo = 'Seleção enviada ao fotógrafo') as envio_selecao_em
            FROM projetos p
            LEFT JOIN galerias g ON g.projeto_id = p.id
            ORDER BY p.id ASC
            """)
            rows = [dict(row) for row in cur.fetchall()]
            return json_response(resolve_assets(rows, 'foto_capa', 'avatar_img'))
        finally:
            conn.close()
    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        print(f"[API_PROJETOS_EX] {e}\n{tb}")
        return json_response({'error': 'Falha ao consultar projetos.'}, 500)

@app.route('/uploads/<filepath:path>')
def server_uploads(filepath):
    if os.path.basename(filepath) != filepath or '\\' in filepath:
        abort(404)
    galeria = re.match(r'^gal_(\d+)_', filepath)
    if galeria:
        galeria_id = int(galeria[1])
        require_gallery(galeria_id)
        if session_user()['tipo'] in ('cliente', 'galeria'):
            with closing(get_connection()) as conn:
                row = conn.execute('SELECT * FROM galerias WHERE id=?', (galeria_id,)).fetchone()
                foto = conn.execute('SELECT status FROM fotos WHERE galeria_id=? AND arquivo IN (?, ?)',
                                    (galeria_id, f'/uploads/{filepath}', f'uploads/{filepath}')).fetchone()
                if not row or not foto or not download_available(row) or not photo_download_allowed(row, foto):
                    halt_json('Arquivo indisponível.', 404)
    return static_file(filepath, root=UPLOAD_DIR, headers={'Cache-Control': 'private, no-store'} if galeria else None)

@app.post('/api/projetos')
@rate_limit()
def api_create_projeto():
    return create_gallery(get_body(), from_project=True)


def create_gallery(data, from_project=False):
    nome_cliente = sanitize_str(data.get('nome_cliente'), 120)
    nome = sanitize_str(data.get('nome'), 150)
    categoria = sanitize_str(data.get('tipo_ensaio') or data.get('categoria'), 100) or 'Ensaio Fotográfico'
    foto_capa = sanitize_str(data.get('foto_capa') or data.get('avatar_img'), 500) or 'assets/logo/logo.png'
    status = data.get('status', 'novos')
    if not is_valid_status_projeto(status):
        status = 'novos'
    try:
        limite = int(data.get('limite_pacote', 10))
        valor = decimal.Decimal(str(data.get('valor_foto_extra', 25)))
        sessoes = int(data.get('sessoes', 1))
        projeto_id = int(data['projeto_id']) if data.get('projeto_id') and not from_project else None
        if not 1 <= limite <= 10000 or not valor.is_finite() or not 0 <= valor <= 100000 or not 1 <= sessoes <= 50:
            raise ValueError
    except (ValueError, TypeError, OverflowError, decimal.InvalidOperation):
        return json_response({'error': 'Limite, valor ou número de sessões inválido.'}, 400)

    with closing(get_connection()) as conn:
        cliente = get_cliente(conn, data['cliente_id']) if data.get('cliente_id') else None
        if data.get('cliente_id') and not cliente:
            return json_response({'error': 'Cliente não encontrado.'}, 404)
        if cliente:
            nome_cliente = cliente['nome']
        if projeto_id:
            projeto = conn.execute('SELECT nome_cliente FROM projetos WHERE id=?', (projeto_id,)).fetchone()
            if not projeto:
                return json_response({'error': 'Projeto não encontrado.'}, 404)
            nome_cliente = nome_cliente or projeto['nome_cliente']
        nome_cliente = nome_cliente or (nome.removeprefix('Galeria - ').strip() if not from_project else '')
        if not nome_cliente:
            return json_response({'error': 'Informe o nome ou selecione um cliente.'}, 400)
        nome = nome or f'Galeria - {nome_cliente} ({categoria})'
        if not projeto_id:
            projeto_id = conn.execute("""
                INSERT INTO projetos (nome_cliente, tipo_ensaio, categoria_tag, status, sessoes, prazo, avatar_img)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (nome_cliente, categoria, sanitize_str(data.get('categoria_tag'), 50) or categoria,
                  status, sessoes, sanitize_str(data.get('prazo'), 50) or 'sem prazo', foto_capa)).lastrowid
        galeria_id = conn.execute("""
            INSERT INTO galerias (projeto_id, nome, categoria, foto_capa, limite_pacote, valor_foto_extra,
                  prazo_selecao, senha_galeria)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (projeto_id, nome, categoria, foto_capa, limite,
              float(valor.quantize(decimal.Decimal('0.01'), rounding=decimal.ROUND_HALF_UP)), '', secrets.token_urlsafe(18))).lastrowid
        if data.get('preset_id'):
            preset = get_preset(conn, data['preset_id'])
            fields = ', '.join(f'{field}=?' for field in preset)
            if fields:
                conn.execute(f'UPDATE galerias SET {fields} WHERE id=?', [*preset.values(), galeria_id])
            limite = preset.get('limite_pacote', limite)
        if cliente:
            link_cliente(conn, galeria_id, cliente)
        conn.commit()
        return json_response({'success': True, 'id': projeto_id if from_project else galeria_id,
                              'projeto_id': projeto_id, 'galeria_id': galeria_id,
                              'foto_capa': foto_capa, 'limite_pacote': limite}, 201)


@app.get('/api/galerias')
@rate_limit()
def api_get_galerias():
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
        SELECT g.*, 
               COALESCE(p.nome_cliente, REPLACE(g.nome, 'Galeria - ', '')) as nome_cliente,
               COALESCE(p.tipo_ensaio, g.categoria) as tipo_ensaio,
               COALESCE(p.status, 'novos') as status_projeto,
               COALESCE(g.foto_capa, p.avatar_img, 'assets/logo/logo.png') as capa_exibicao,
               (SELECT COUNT(*) FROM fotos f WHERE f.galeria_id = g.id) as total_fotos
        FROM galerias g
        LEFT JOIN projetos p ON p.id = g.projeto_id
        ORDER BY g.id DESC
        """)
        rows = [dict(r) for r in cur.fetchall()]
        return json_response(resolve_assets(rows, 'foto_capa', 'capa_exibicao'))
    finally:
        conn.close()

@app.post('/api/galerias')
@rate_limit()
def api_create_galeria():
    return create_gallery(get_body())


@app.delete('/api/galerias/<galeria_id:int>')
@rate_limit()
def api_delete_galeria(galeria_id):
    with closing(get_connection()) as conn:
        galeria = conn.execute('SELECT projeto_id FROM galerias WHERE id=?', (galeria_id,)).fetchone()
        if not galeria:
            return json_response({'error': 'Galeria não encontrada.'}, 404)
        conn.execute('DELETE FROM galerias WHERE id=?', (galeria_id,))
        if galeria['projeto_id']:
            conn.execute("""
                DELETE FROM projetos WHERE id=? AND NOT EXISTS (
                    SELECT 1 FROM galerias WHERE projeto_id=?
                )
            """, (galeria['projeto_id'], galeria['projeto_id']))
        conn.commit()
        return json_response({'success': True, 'deleted': galeria_id})


@app.put('/api/projetos/<proj_id:int>')
@app.put('/api/projetos/<proj_id:int>/status')
@rate_limit()
def api_update_projeto(proj_id):
    novo_status = sanitize_str(get_body().get('status'), 20)
    if not is_valid_status_projeto(novo_status):
        return json_response({'error': 'Status inválido'}, 400)
    update_project_batch([proj_id], 'status', novo_status)
    return json_response({'success': True, 'id': proj_id, 'status': novo_status})


@app.put('/api/projetos/lote')
@rate_limit()
def api_update_projetos_lote():
    data = get_body()
    ids = data.get('ids')
    if not isinstance(ids, list) or not ids or any(type(id_) is not int or not 0 < id_ < 2**31 for id_ in ids):
        return json_response({'error': 'Selecione projetos válidos.'}, 400)
    fields = data.keys() - {'ids'}
    if fields == {'status'} and is_valid_status_projeto(data['status']):
        field = 'status'
    elif fields == {'visibilidade'} and data['visibilidade'] in ('ativo', 'arquivado', 'lixeira'):
        field = 'visibilidade'
    else:
        return json_response({'error': 'Ação inválida para os projetos.'}, 400)
    update_project_batch(sorted(set(ids)), field, data[field])
    return json_response({'success': True})


def update_project_batch(ids, field, value):
    with closing(get_connection()) as conn:
        lock_galeria(conn)
        for start in range(0, len(ids), 400):
            batch = ids[start:start + 400]
            placeholders = ','.join('?' for _ in batch)
            found = conn.execute(f'SELECT id FROM projetos WHERE id IN ({placeholders}) ORDER BY id', batch).fetchall()
            if len(found) != len(batch):
                halt_json('Um dos projetos não está mais disponível.', 404)
            conn.execute(f'UPDATE projetos SET {field}=? WHERE id IN ({placeholders})', [value, *batch])
        conn.commit()

@app.delete('/api/projetos/limpar-todos')
@rate_limit()
def api_limpar_todos_projetos():
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM fotos")
        cur.execute("DELETE FROM destinatarios")
        cur.execute("DELETE FROM atividades")
        cur.execute("DELETE FROM galerias")
        cur.execute("DELETE FROM projetos")
        conn.commit()
        return json_response({'success': True, 'mensagem': 'Todos os projetos e galerias foram excluídos com sucesso.'})
    finally:
        conn.close()

@app.delete('/api/projetos/<proj_id:int>')
@rate_limit()
def api_delete_projeto(proj_id):
    with closing(get_connection()) as conn:
        if not conn.execute('SELECT id FROM projetos WHERE id=?', (proj_id,)).fetchone():
            return json_response({'error': 'Projeto não encontrado.'}, 404)
        conn.execute('DELETE FROM galerias WHERE projeto_id=?', (proj_id,))
        conn.execute('DELETE FROM projetos WHERE id=?', (proj_id,))
        conn.commit()
        return json_response({'success': True, 'deleted': proj_id})


@app.get('/api/galeria/<galeria_id:int>')
@rate_limit()
def api_get_galeria(galeria_id):
    with closing(get_connection()) as conn:
        row = conn.execute('SELECT * FROM galerias WHERE id=?', (galeria_id,)).fetchone()
        if not row:
            return json_response({'error': 'Galeria não encontrada.'}, 404)
        galeria = dict(row)
        galeria['prazo_expirado'] = prazo_expirado(galeria)
        galeria['pode_selecionar'] = selection_permission(conn, galeria_id)
        galeria.update(gallery_summary(row))
        galeria['download_disponivel'] = bool(download_available(row))
        galeria['entrega_liberada'] = bool(download_enabled(row))
        if session_user()['tipo'] in ('cliente', 'galeria'):
            galeria.pop('senha_galeria', None)
            galeria.pop('link_drive', None)
            galeria['foto_capa'] = proof_cover(conn, galeria_id, galeria['foto_capa'])
            if request.method == 'GET':
                record_gallery_activity(conn, galeria_id, 'Galeria acessada', 'Abriu a galeria de seleção.')
                conn.commit()
        else:
            resolve_assets([galeria], 'foto_capa')
        return json_response(galeria)


@app.put('/api/galeria/<galeria_id:int>')
@rate_limit()
def api_update_galeria(galeria_id):
    data = get_body()
    if 'preset_id' in data:
        with closing(get_connection()) as conn:
            data = get_preset(conn, data['preset_id'])
    allowed_fields = [
        'nome', 'categoria', 'data_trabalho', 'exibicao', 'idioma', 'mensagem_acesso',
        'permitir_comentarios', 'permitir_compartilhar', 'prazo_selecao', 'horario_prazo',
        'limite_pacote', 'valor_foto_extra', 'permitir_extras', 'confirmar_extras', 'tipo_acesso',
        'senha_galeria', 'marca_dagua', 'bloquear_clique', 'permitir_download', 'quando_disponibilizar',
        'fotos_liberadas', 'formato_download', 'perfil_cor', 'resolucao_download',
        'versao_redes', 'agrupar_zip', 'prazo_download_dias', 'avisar_expirar',
        'organizacao_fotos', 'espacamento', 'exibir_numero', 'mostrar_boas_vindas',
        'foto_capa', 'estilo_capa', 'enquadramento', 'tema_visual', 'tipografia',
        'link_drive', 'status_galeria', 'selecao_bloqueada', 'modo_selecao', 'minimo_pacote',
        'cor_destaque', 'proporcao_fotos'
    ]
    numbers = {'limite_pacote': (1, 10000), 'valor_foto_extra': (0, 100000), 'prazo_download_dias': (0, 3650),
               'minimo_pacote': (0, 10000)}
    flags = {'permitir_comentarios', 'permitir_compartilhar', 'permitir_extras', 'confirmar_extras',
             'marca_dagua', 'bloquear_clique', 'permitir_download', 'versao_redes', 'agrupar_zip',
             'avisar_expirar', 'exibir_numero', 'mostrar_boas_vindas', 'selecao_bloqueada'}
    set_clauses, values = [], []
    for field in allowed_fields:
        if field not in data:
            continue
        value = data[field]
        if field in flags:
            if value not in (0, 1):
                return json_response({'error': f'Valor inválido para {field}.'}, 400)
            value = int(value)
        elif field in numbers:
            minimum, maximum = numbers[field]
            try:
                value = float(value) if field == 'valor_foto_extra' else int(value)
                if not minimum <= value <= maximum:
                    raise ValueError
                if field == 'valor_foto_extra':
                    value = float(decimal.Decimal(str(value)).quantize(decimal.Decimal('0.01'), rounding=decimal.ROUND_HALF_UP))
            except (TypeError, ValueError, OverflowError):
                return json_response({'error': f'Valor inválido para {field}.'}, 400)
        elif isinstance(value, str):
            limit = {'link_drive': 1000, 'mensagem_acesso': 3000, 'senha_galeria': 100}.get(field, 500)
            value = sanitize_str(value, limit)
        if field == 'senha_galeria' and (not isinstance(value, str) or (value and len(value) < 8)):
            return json_response({'error': 'Use pelo menos 8 caracteres para o código.'}, 400)
        if field == 'prazo_selecao' and value and not parse_selection_date(value):
            return json_response({'error': 'Data do prazo inválida.'}, 400)
        if field == 'horario_prazo' and value and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', str(value)):
            return json_response({'error': 'Horário do prazo inválido.'}, 400)
        if field == 'link_drive' and value and not str(value).startswith('https://'):
            return json_response({'error': 'Informe um link HTTPS para a entrega.'}, 400)
        if (field == 'modo_selecao' and value not in ('livre', 'pacote') or
            field == 'cor_destaque' and not re.fullmatch(r'#[0-9a-fA-F]{6}', str(value)) or
            field == 'proporcao_fotos' and value not in ('4:3', '3:2', '1:1', '2:3')):
            return json_response({'error': f'Valor inválido para {field}.'}, 400)
        set_clauses.append(f'{field} = ?')
        values.append(value)

    with closing(get_connection()) as conn:
        lock_galeria(conn)
        current = conn.execute('SELECT * FROM galerias WHERE id=?', (galeria_id,)).fetchone()
        if not current:
            return json_response({'error': 'Galeria não encontrada.'}, 404)
        if set_clauses:
            changes = dict(zip((field.split()[0] for field in set_clauses), values))
            validate_rules_change(conn, galeria_id, current, changes)
            conn.execute(f"UPDATE galerias SET {', '.join(set_clauses)} WHERE id = ?", [*values, galeria_id])
            if data.keys() & {'permitir_download', 'quando_disponibilizar', 'status_galeria'}:
                sync_download_release(conn, galeria_id)
            conn.execute("""
                INSERT INTO atividades (galeria_id, data_hora, autor_tipo, titulo, descricao, dispositivo, tipo_badge)
                VALUES (?, ?, 'Fotógrafo', 'Preferências da galeria salvas', 'Configurações atualizadas.', 'Computador', 'Fotógrafo')
            """, (galeria_id, datetime.now(STUDIO_TIMEZONE).isoformat()))
            conn.commit()
    return json_response({'success': True, 'updated': len(set_clauses)})


PRESET_FIELDS = ('modo_selecao', 'minimo_pacote', 'limite_pacote', 'valor_foto_extra', 'permitir_extras',
                 'confirmar_extras', 'permitir_comentarios', 'marca_dagua', 'bloquear_clique',
                 'tema_visual', 'cor_destaque', 'proporcao_fotos', 'organizacao_fotos', 'espacamento',
                 'exibir_numero', 'fotos_liberadas', 'prazo_download_dias', 'mostrar_boas_vindas')


def get_preset(conn, preset_id):
    if type(preset_id) is not int or preset_id <= 0:
        halt_json('Preset inválido.', 400)
    row = conn.execute('SELECT configuracao FROM galeria_presets WHERE id=?', (preset_id,)).fetchone()
    if not row:
        halt_json('Preset não encontrado.', 404)
    values = json.loads(row['configuracao'])
    return {field: values[field] for field in PRESET_FIELDS if field in values}


@app.get('/api/galeria-presets')
@rate_limit()
def api_get_presets():
    with closing(get_connection()) as conn:
        return json_response({'presets': [dict(row) for row in conn.execute(
            'SELECT id, nome FROM galeria_presets ORDER BY nome, id').fetchall()]})


@app.post('/api/galeria-presets')
@rate_limit()
def api_add_preset():
    data = get_body()
    nome = sanitize_str(data.get('nome'), 80)
    galeria_id = data.get('galeria_id')
    if not nome or type(galeria_id) is not int or galeria_id <= 0:
        return json_response({'error': 'Informe o nome e a galeria de origem.'}, 400)
    with closing(get_connection()) as conn:
        source = conn.execute('SELECT * FROM galerias WHERE id=?', (galeria_id,)).fetchone()
        if not source:
            return json_response({'error': 'Galeria não encontrada.'}, 404)
        if conn.execute('SELECT id FROM galeria_presets WHERE LOWER(nome)=?', (nome.lower(),)).fetchone():
            return json_response({'error': 'Já existe um preset com esse nome.'}, 409)
        config = {field: source[field] for field in PRESET_FIELDS if source[field] is not None}
        preset_id = conn.execute('INSERT INTO galeria_presets (nome, configuracao) VALUES (?, ?)',
                                 (nome, json.dumps(config, cls=CustomJSONEncoder))).lastrowid
        conn.commit()
        return json_response({'id': preset_id, 'nome': nome}, 201)


@app.delete('/api/galeria-presets/<preset_id:int>')
@rate_limit()
def api_delete_preset(preset_id):
    with closing(get_connection()) as conn:
        conn.execute('DELETE FROM galeria_presets WHERE id=?', (preset_id,))
        conn.commit()
    return json_response({'success': True})


@app.put('/api/galeria/<galeria_id:int>/link-drive')
@rate_limit()
def api_update_link_drive(galeria_id):
    """Atualiza de forma direta e rápida o link do Google Drive e a mensagem personalizada de entrega das fotos."""
    data = get_body() or {}
    link = sanitize_str(data.get('link_drive', ''), 1000).strip()
    msg = sanitize_str(data.get('mensagem_acesso', ''), 3000).strip()
    if link and not link.startswith('https://'):
        return json_response({'error': 'Informe um link HTTPS para a entrega.'}, 400)
    conn = get_connection()
    try:
        real_id = galeria_id
        cur = conn.cursor()
        if not conn.execute('SELECT id FROM galerias WHERE id=?', (galeria_id,)).fetchone():
            return json_response({'error': 'Galeria não encontrada.'}, 404)
        if msg:
            cur.execute("UPDATE galerias SET link_drive = ?, mensagem_acesso = ? WHERE id = ?", (link, msg, real_id))
        else:
            cur.execute("UPDATE galerias SET link_drive = ? WHERE id = ?", (link, real_id))
        agora = datetime.now().strftime("%d OUT %Y %H:%M")
        cur.execute("""
        INSERT INTO atividades (galeria_id, data_hora, autor_tipo, titulo, descricao, dispositivo, tipo_badge)
        VALUES (?, ?, 'Fotógrafo', 'Link do Drive e Mensagem de Entrega atualizados', 'Link e mensagem de entrega das fotos atualizados.', 'Computador', 'Fotógrafo')
        """, (real_id, agora))
        conn.commit()
        return json_response({'success': True, 'link_drive': link, 'mensagem_acesso': msg})
    finally:
        conn.close()

@app.get('/api/entrega/lista')
@rate_limit()
def api_get_lista_entregas():
    """Retorna a lista de todas as entregas disponíveis para o seletor da página de entrega."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
        SELECT 
            g.id as galeria_id,
            p.id as projeto_id,
            p.nome_cliente,
            p.tipo_ensaio,
            p.status as status_projeto,
            COALESCE(g.status_galeria, 'Aguardando seleção') as status_galeria,
            COALESCE(g.link_drive, '') as link_drive,
            COALESCE(g.mensagem_acesso, '') as mensagem_acesso,
            COALESCE(g.data_trabalho, '') as data_trabalho
        FROM projetos p
        JOIN galerias g ON g.projeto_id = p.id
        ORDER BY 
            CASE WHEN COALESCE(g.link_drive, '') != '' THEN 0 ELSE 1 END,
            p.id ASC
        """)
        rows = [dict(r) for r in cur.fetchall()]
        return json_response({'success': True, 'entregas': rows})
    finally:
        conn.close()

@app.get('/api/entrega/<galeria_id:int>')
@rate_limit()
def api_get_entrega(galeria_id):
    with closing(get_connection()) as conn:
        row = conn.execute('SELECT * FROM galerias WHERE id=?', (galeria_id,)).fetchone()
        if not row:
            return json_response({'error': 'Entrega não encontrada.'}, 404)
        galeria = dict(row)
        galeria.pop('senha_galeria', None)
        projeto = conn.execute("""
            SELECT id, nome_cliente, tipo_ensaio, status, prazo, avatar_img FROM projetos WHERE id=?
        """, (galeria['projeto_id'],)).fetchone()
        projeto = dict(projeto) if projeto else None
        preview = session_user()['tipo'] in ('admin', 'fotografo')
        released = download_available(galeria)
        fotos = []
        aprovadas = 0
        if preview or released:
            fotos = [dict(foto) for foto in conn.execute("""
                SELECT id, numero, titulo, arquivo, status FROM fotos WHERE galeria_id=? ORDER BY ordem, id
            """, (galeria_id,)).fetchall()]
            aprovadas = sum(foto['status'] in ('pacote', 'extra') for foto in fotos)
            if not preview:
                fotos = [foto for foto in fotos if photo_download_allowed(galeria, foto)]
            for foto in fotos:
                if released and photo_download_allowed(galeria, foto):
                    foto['download_url'] = f"/api/entrega/{galeria_id}/fotos/{foto['id']}/download"
            resolve_assets(fotos, 'arquivo')
        else:
            galeria['link_drive'] = ''
        if not str(galeria.get('link_drive') or '').startswith('https://'):
            galeria['link_drive'] = ''
        if not preview:
            galeria['foto_capa'] = proof_cover(conn, galeria_id, galeria['foto_capa'])
        else:
            resolve_assets([galeria], 'foto_capa')
        if projeto and preview:
            resolve_assets([projeto], 'avatar_img')
        elif projeto:
            projeto['avatar_img'] = galeria['foto_capa']
        textos = get_site_textos()
        return json_response({
            'success': True, 'galeria': galeria, 'projeto': projeto,
            'nome_cliente': projeto['nome_cliente'] if projeto else galeria['nome'],
            'tipo_ensaio': projeto['tipo_ensaio'] if projeto else galeria['categoria'],
            'fotos': fotos, 'total_fotos': len(fotos), 'total_aprovadas': aprovadas,
            'link_drive': galeria['link_drive'], 'download_disponivel': bool(released),
            'mensagem_personalizada': galeria['mensagem_acesso'] or '',
            'contato': {'nome_estudio': textos.get('hero_titulo', 'Casa da Foto Studio'),
                        'slogan': textos.get('header_slogan', ''),
                        'whatsapp': textos.get('contato_whatsapp', ''),
                        'email': textos.get('contato_email', '')}
        })


def download_enabled(galeria):
    return galeria['permitir_download'] and (
        galeria['status_galeria'] in ('Pronta para entrega', 'Concluído', 'Entregue', 'Finalizada')
    )


def sync_download_release(conn, galeria_id):
    galeria = conn.execute('SELECT * FROM galerias WHERE id=?', (galeria_id,)).fetchone()
    released = galeria['download_liberado_em']
    if download_enabled(galeria):
        if not released:
            conn.execute('UPDATE galerias SET download_liberado_em=? WHERE id=?',
                         (datetime.now(STUDIO_TIMEZONE).isoformat(), galeria_id))
    elif released:
        conn.execute('UPDATE galerias SET download_liberado_em=NULL WHERE id=?', (galeria_id,))


def download_available(galeria):
    if not download_enabled(galeria):
        return False
    deadline = download_deadline(galeria)
    return not deadline or datetime.now(STUDIO_TIMEZONE) < deadline


def download_deadline(galeria):
    released = galeria['download_liberado_em']
    dias = galeria['prazo_download_dias']
    return datetime.fromisoformat(released) + timedelta(days=dias) if released and dias else None


def photo_download_allowed(galeria, foto):
    return galeria['fotos_liberadas'] == 'Todas as fotos' or foto['status'] in ('pacote', 'extra')


def filename_original(foto):
    if foto['nome_arquivo']:
        return foto['nome_arquivo']
    ext = os.path.splitext(str(foto['arquivo']).split('?', 1)[0])[1]
    return (foto['titulo'] or foto['numero']) + (ext if ext.lower() in PHOTO_EXTENSIONS else '')


@app.get('/api/entrega/<galeria_id:int>/zip')
@rate_limit(20)
def api_entrega_zip(galeria_id):
    with closing(get_connection()) as conn:
        galeria = conn.execute('SELECT * FROM galerias WHERE id=?', (galeria_id,)).fetchone()
        if not galeria or not download_available(galeria):
            return json_response({'error': 'O download desta galeria não está liberado.'}, 403)
        fotos = [dict(row) for row in conn.execute('SELECT * FROM fotos WHERE galeria_id=? ORDER BY ordem, id',
                                                  (galeria_id,)).fetchall() if photo_download_allowed(galeria, row)]
        nomes = [filename_original(foto) for foto in fotos]
        resolve_assets(fotos, 'arquivo')
        if not fotos or any(not foto['arquivo'] for foto in fotos):
            return json_response({'error': 'Nenhum ZIP disponível para estas fotos.'}, 409)
        record_gallery_activity(conn, galeria_id, 'Download em lote solicitado', f'Solicitou {len(fotos)} fotos.')
        conn.commit()
        return json_response({'arquivos': [{'nome': nome, 'url': foto['arquivo']} for nome, foto in zip(nomes, fotos)]})


@app.get('/api/entrega/<galeria_id:int>/fotos/<foto_id:int>/download')
@rate_limit()
def api_download_foto(galeria_id, foto_id):
    from bottle import redirect

    with closing(get_connection()) as conn:
        galeria = conn.execute('SELECT * FROM galerias WHERE id=?', (galeria_id,)).fetchone()
        foto = conn.execute('SELECT arquivo, titulo, numero, status, nome_arquivo FROM fotos WHERE id=? AND galeria_id=?',
                            (foto_id, galeria_id)).fetchone()
        if not galeria or not foto:
            return json_response({'error': 'Foto não encontrada.'}, 404)
        if not download_available(galeria) or not photo_download_allowed(galeria, foto):
            return json_response({'error': 'Download indisponível para esta foto.'}, 403)
        arquivo = foto['arquivo']
        if request.method == 'GET':
            record_gallery_activity(conn, galeria_id, 'Download solicitado', filename_original(foto))
            conn.commit()
        if arquivo.startswith(PRIVATE_MARKER):
            url = resolver_arquivo_supabase(arquivo, expires_in=300, download=filename_original(foto))
            if url:
                redirect(url)
        elif arquivo.startswith('https://'):
            redirect(arquivo)
        elif arquivo.startswith(('/uploads/', 'uploads/')):
            filename = arquivo.rsplit('/', 1)[-1]
            title = re.sub(r'[\x00-\x1f"\\/]', '_', filename_original(foto))
            ascii_title = title.encode('ascii', 'replace').decode().replace('?', '_')
            disposition = f"attachment; filename=\"{ascii_title}\"; filename*=UTF-8''{quote(title, safe='')}"
            return static_file(filename, root=UPLOAD_DIR, headers={'Content-Disposition': disposition})
        return json_response({'error': 'Arquivo indisponível.'}, 404)


@app.get('/api/categorias')
@rate_limit()
def api_get_categorias():
    with closing(get_connection()) as conn:
        return json_response([dict(row) for row in conn.execute('SELECT * FROM categorias ORDER BY nome').fetchall()])


@app.post('/api/categorias')
@rate_limit(30)
def api_add_categoria():
    nome = sanitize_str(get_body().get('nome'), 100)
    if not nome:
        return json_response({'error': 'Nome da categoria é obrigatório.'}, 400)
    with closing(get_connection()) as conn:
        row = conn.execute('SELECT id, nome FROM categorias WHERE LOWER(nome)=?', (nome.lower(),)).fetchone()
        if row:
            categoria = dict(row)
        else:
            categoria = {'nome': nome, 'id': conn.execute('INSERT INTO categorias (nome) VALUES (?)', (nome,)).lastrowid}
            conn.commit()
        return json_response({'success': True, 'categoria': categoria, **categoria})


@app.delete('/api/categorias/<cat_id:int>')
@rate_limit(30)
def api_delete_categoria(cat_id):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM categorias WHERE id = ?", (cat_id,))
        conn.commit()
        return json_response({'success': True, 'deleted': cat_id})
    finally:
        conn.close()

@app.get('/api/galeria/<galeria_id:int>/fotos')
@rate_limit()
def api_get_fotos(galeria_id):
    with closing(get_connection()) as conn:
        gal = conn.execute('SELECT * FROM galerias WHERE id=?', (galeria_id,)).fetchone()
        if not gal:
            return json_response({'error': 'Galeria não encontrada.'}, 404)
        rows = [dict(row) for row in conn.execute(
            'SELECT * FROM fotos WHERE galeria_id=? ORDER BY ordem, id', (galeria_id,)
        ).fetchall()]
        return json_response({'fotos': proof_assets(rows, galeria_id), 'totais': {
            'total': len(rows), 'pacote': sum(row['status'] == 'pacote' for row in rows),
            'extra': sum(row['status'] == 'extra' for row in rows),
            'nao_selecionada': sum(row['status'] == 'nao_selecionada' for row in rows),
            'limite_pacote': gal['limite_pacote']
        }})


@app.get('/api/galeria/<galeria_id:int>/fotos/<foto_id:int>/comentarios')
@app.post('/api/galeria/<galeria_id:int>/fotos/<foto_id:int>/comentarios')
@rate_limit()
def api_foto_comentarios(galeria_id, foto_id):
    with closing(get_connection()) as conn:
        if request.method == 'POST':
            galeria = editable_gallery(conn, galeria_id)
            if not galeria['permitir_comentarios']:
                return json_response({'error': 'Os comentários desta galeria estão desativados.'}, 403)
        foto = conn.execute('SELECT numero FROM fotos WHERE id=? AND galeria_id=?', (foto_id, galeria_id)).fetchone()
        if not foto:
            return json_response({'error': 'Foto não encontrada.'}, 404)
        if request.method in ('GET', 'HEAD'):
            rows = conn.execute('SELECT id, autor, texto, criado_em FROM foto_comentarios WHERE foto_id=? ORDER BY id',
                                (foto_id,)).fetchall()
            return json_response({'comentarios': [dict(row) for row in rows]})
        texto = sanitize_str(get_body().get('texto'), 1000)
        if not texto:
            return json_response({'error': 'Escreva uma observação.'}, 400)
        autor = session_user()['nome']
        criado = datetime.now(STUDIO_TIMEZONE).isoformat()
        comment_id = conn.execute('INSERT INTO foto_comentarios (foto_id, autor, texto, criado_em) VALUES (?, ?, ?, ?)',
                                  (foto_id, autor, texto, criado)).lastrowid
        conn.execute('UPDATE fotos SET comentarios_count=COALESCE(comentarios_count, 0)+1 WHERE id=?', (foto_id,))
        record_gallery_activity(conn, galeria_id, 'Comentário em foto', f"{foto['numero']} · {texto[:400]}")
        conn.commit()
        return json_response({'comentario': {'id': comment_id, 'autor': autor, 'texto': texto, 'criado_em': criado}}, 201)


@app.get('/api/galeria/<galeria_id:int>/fotos/integridade')
@rate_limit()
def api_check_fotos_integridade(galeria_id):
    """
    Endpoint de verificação de integridade: retorna a contagem real de fotos
    gravadas no banco para o álbum, permitindo ao admin comparar com o total enviado.
    Útil para detectar uploads parcialmente completos.
    """
    conn = get_connection()
    real_id = galeria_id
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM fotos WHERE galeria_id = ?", (real_id,))
    row = cur.fetchone()
    total_banco = (row[0] if row else 0)
    cur.execute(
        "SELECT id, numero, titulo, arquivo, status, ordem FROM fotos WHERE galeria_id = ? ORDER BY id DESC LIMIT 10",
        (real_id,)
    )
    ultimas = [dict(r) for r in cur.fetchall()]
    conn.close()
    return json_response({
        'galeria_id': real_id,
        'total_fotos_banco': total_banco,
        'ultimas_10_inseridas': resolve_assets(ultimas, 'arquivo'),
        'mensagem': f'{total_banco} foto(s) gravada(s) com sucesso no banco para esta galeria.'
    })

PHOTO_EXTENSIONS = {'.jpg', '.jpeg', '.jfif', '.png', '.webp', '.gif'}
MAX_PHOTO_BYTES = 20 * 1024 * 1024


def private_proof_source(value):
    return value and (value.startswith((PRIVATE_MARKER, 'data:image/', '/uploads/', 'uploads/')) or (
        is_supabase_configured() and value.startswith(f'{get_supabase_url()}/storage/v1/object/public/')))


def proof_assets(rows, galeria_id):
    if session_user()['tipo'] in ('cliente', 'galeria'):
        for row in rows:
            if private_proof_source(row['arquivo']):
                row['arquivo'] = f"/api/galeria/{galeria_id}/fotos/{row['id']}/prova"
        return rows
    return resolve_assets(rows, 'arquivo')


def proof_cover(conn, galeria_id, value):
    if not private_proof_source(value):
        return value
    row = conn.execute('SELECT id FROM fotos WHERE galeria_id=? AND arquivo=? ORDER BY id LIMIT 1',
                       (galeria_id, value)).fetchone()
    if row:
        return f"/api/galeria/{galeria_id}/fotos/{row['id']}/prova"
    return value if value.startswith(('/uploads/capa_', '/uploads/site_', 'uploads/capa_', 'uploads/site_')) else '/assets/logo/logo.png'


@app.get('/api/galeria/<galeria_id:int>/fotos/<foto_id:int>/prova')
@rate_limit(600)
def api_foto_prova(galeria_id, foto_id):
    with closing(get_connection()) as conn:
        row = conn.execute('''SELECT f.arquivo, g.marca_dagua FROM fotos f JOIN galerias g ON g.id=f.galeria_id
                              WHERE f.galeria_id=? AND f.id=?''', (galeria_id, foto_id)).fetchone()
    if not row or not private_proof_source(row['arquivo']):
        return json_response({'error': 'Prévia não encontrada.'}, 404)
    value = row['arquivo']
    etag = None
    if gallery_file_name(galeria_id, value):
        version = f"proof-v1:{value}:{row['marca_dagua']}"
        etag = '"' + hashlib.sha256(version.encode()).hexdigest() + '"'
        if request.headers.get('If-None-Match') == etag:
            response.status = 304
    if response.status_code != 304:
        preview = build_photo_preview(value, row['marca_dagua'])
        if preview is None:
            return json_response({'error': 'A prévia desta foto está indisponível.'}, 404)
        response.content_type = 'image/jpeg'
    else:
        preview = b''
    if etag:
        response.set_header('ETag', etag)
        response.set_header('Cache-Control', 'private, no-cache, must-revalidate')
        response.set_header('Vary', 'Origin, Cookie')
    return preview


def build_photo_preview(value, watermark):
    try:
        if value.startswith(('/uploads/', 'uploads/')):
            filename = value.rsplit('/', 1)[-1]
            with open(os.path.join(UPLOAD_DIR, filename), 'rb') as source:
                content = source.read(MAX_PHOTO_BYTES + 1)
        elif value.startswith('data:image/'):
            content = base64.b64decode(value.split(',', 1)[-1], validate=True)
        else:
            content = ler_imagem_supabase(value, MAX_PHOTO_BYTES)
        if not 0 < len(content) <= MAX_PHOTO_BYTES:
            raise ValueError
        with Image.open(BytesIO(content)) as original:
            img = ImageOps.exif_transpose(original)
            img.thumbnail((1440, 1440))
            img = img.convert('RGB')
        if watermark:
            draw = ImageDraw.Draw(img)
            font = ImageFont.load_default(size=max(10, min(img.size) // 17))
            draw.text((img.width // 2, img.height // 2), 'CASA DA FOTO', font=font, anchor='mm',
                      fill='#f5f1e9', stroke_width=2, stroke_fill='#302017')
        output = BytesIO()
        img.save(output, 'JPEG', quality=78, optimize=True)
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        return None
    return output.getvalue()


def photo_filename(filename):
    nome = re.split(r'[/\\]', filename)[-1] if isinstance(filename, str) else ''
    base, ext = os.path.splitext(nome)
    if not base or len(nome) > 255 or any(ord(char) < 32 for char in nome) or ext.lower() not in PHOTO_EXTENSIONS:
        halt_json('Use uma imagem JPG, PNG, WebP ou GIF.', 400)
    return nome, ext.lower()


def new_photo_key(galeria_id, ext):
    return f'gal_{galeria_id}_{uuid.uuid4().hex}{ext}'


def gallery_file_name(galeria_id, arquivo):
    if not arquivo or not arquivo.startswith((PRIVATE_MARKER, '/uploads/', 'uploads/')):
        return None
    name = arquivo.removeprefix(PRIVATE_MARKER).removeprefix('/uploads/').removeprefix('uploads/')
    stem, ext = os.path.splitext(name)
    if ext in PHOTO_EXTENSIONS and re.fullmatch(rf'gal_{galeria_id}_[0-9a-f]{{32}}', stem):
        return name


def photo_is_valid(content, ext):
    if not 0 < len(content) <= MAX_PHOTO_BYTES:
        return False
    if ext in ('.jpg', '.jpeg', '.jfif'):
        return content.startswith(bytes.fromhex('ffd8ff'))
    if ext == '.png':
        return content.startswith(bytes.fromhex('89504e470d0a1a0a'))
    if ext == '.gif':
        return content.startswith((b'GIF87a', b'GIF89a'))
    return content.startswith(b'RIFF') and content[8:12] == b'WEBP'


def store_photo_rows(galeria_id, files):
    with closing(get_connection()) as conn:
        lock_galeria(conn)
        gal = conn.execute('SELECT foto_capa FROM galerias WHERE id=?', (galeria_id,)).fetchone()
        if not gal:
            halt_json('Galeria não encontrada.', 404)
        ordem = conn.execute('SELECT COALESCE(MAX(ordem), 0) FROM fotos WHERE galeria_id=?',
                             (galeria_id,)).fetchone()[0]
        inseridas = []
        for nome_arquivo, arquivo in files:
            titulo = os.path.splitext(nome_arquivo)[0][:150]
            row = None
            if arquivo.startswith(PRIVATE_MARKER):
                row = conn.execute('SELECT id, numero, titulo, nome_arquivo, arquivo FROM fotos WHERE galeria_id=? AND arquivo=?',
                                   (galeria_id, arquivo)).fetchone()
            if row:
                inseridas.append(dict(row))
                continue
            ordem += 1
            numero = f'Foto {ordem:03d}'
            foto_id = conn.execute("""
                INSERT INTO fotos (galeria_id, numero, titulo, nome_arquivo, arquivo, status, ordem)
                VALUES (?, ?, ?, ?, ?, 'nao_selecionada', ?)
            """, (galeria_id, numero, titulo, nome_arquivo, arquivo, ordem)).lastrowid
            inseridas.append({'id': foto_id, 'numero': numero, 'titulo': titulo, 'nome_arquivo': nome_arquivo, 'arquivo': arquivo})
        if inseridas and gal['foto_capa'] in (None, '', 'assets/logo/logo.png', 'Foto 001'):
            conn.execute('UPDATE galerias SET foto_capa=? WHERE id=?', (inseridas[0]['arquivo'], galeria_id))
        conn.commit()
        return resolve_assets(inseridas, 'arquivo')


def check_gallery_exists(galeria_id):
    with closing(get_connection()) as conn:
        if not conn.execute('SELECT id FROM galerias WHERE id=?', (galeria_id,)).fetchone():
            halt_json('Galeria não encontrada.', 404)


@app.post('/api/galeria/<galeria_id:int>/upload-fotos/assinar')
@rate_limit(300)
def api_sign_photo_upload(galeria_id):
    check_gallery_exists(galeria_id)
    if not is_supabase_configured():
        return json_response({'direto': False})
    data = get_body()
    _, ext = photo_filename(data.get('filename'))
    tamanho = data.get('tamanho')
    if type(tamanho) is not int or not 0 < tamanho <= MAX_PHOTO_BYTES:
        return json_response({'error': 'O arquivo precisa ter até 20 MB.'}, 400)
    arquivo = new_photo_key(galeria_id, ext)
    return json_response({'direto': True, 'url': assinar_upload_supabase(arquivo), 'arquivo': arquivo})


@app.post('/api/galeria/<galeria_id:int>/upload-fotos/confirmar')
@rate_limit(300)
def api_confirm_photo_upload(galeria_id):
    data = get_body()
    titulo, ext = photo_filename(data.get('filename'))
    arquivo = data.get('arquivo')
    if (not is_supabase_configured() or not isinstance(arquivo, str) or
        not re.fullmatch(rf'gal_{galeria_id}_[0-9a-f]{{32}}{re.escape(ext)}', arquivo)):
        return json_response({'error': 'Arquivo inválido.'}, 400)
    if not arquivo_supabase_existe(arquivo):
        return json_response({'error': 'O Storage ainda não recebeu a foto.'}, 409)
    inseridas = store_photo_rows(galeria_id, [(titulo, PRIVATE_MARKER + arquivo)])
    return json_response({'success': True, 'count': 1, 'inseridas': inseridas, 'total_erros': 0}, 201)


@app.post('/api/galeria/<galeria_id:int>/fotos')
@app.post('/api/galeria/<galeria_id:int>/upload-fotos')
@rate_limit(300)
def api_gallery_upload(galeria_id):
    check_gallery_exists(galeria_id)
    arquivos = []
    erros = []
    if request.content_type.startswith('multipart/form-data'):
        if request.content_length > 40 * 1024 * 1024:
            return json_response({'error': 'Envie até 40 MB por lote.'}, 413)
        uploads = request.files.getall('fotos')
        for upload in uploads:
            nome = re.split(r'[/\\]', upload.raw_filename)[-1]
            ext = os.path.splitext(nome)[1].lower()
            arquivos.append((nome, ext, upload.file.read(MAX_PHOTO_BYTES + 1)))
    else:
        data = get_body()
        fotos = data.get('fotos', [data])
        if not isinstance(fotos, list) or any(not isinstance(foto, dict) for foto in fotos):
            return json_response({'error': 'Lista de fotos inválida.'}, 400)
        for foto in fotos:
            nome = sanitize_str(foto.get('filename') or foto.get('numero') or foto.get('titulo'), 150) or 'Foto.jpg'
            ext = os.path.splitext(nome)[1].lower() or '.jpg'
            image = foto.get('image')
            if not image and isinstance(foto.get('arquivo'), str) and foto['arquivo']:
                url = foto['arquivo']
                if url.startswith(('https://', '/uploads/', 'uploads/', 'assets/')):
                    arquivos.append((nome, ext, url))
                    continue
            try:
                content = base64.b64decode(image.split(',', 1)[-1], validate=True) if isinstance(image, str) else b''
            except ValueError:
                content = b''
            arquivos.append((nome, ext, content))
    if not arquivos:
        return json_response({'error': 'Envie pelo menos uma foto no campo fotos.'}, 400)

    salvas = []
    for nome, ext, content in arquivos:
        if isinstance(content, str):
            salvas.append((nome, content))
            continue
        if (ext not in PHOTO_EXTENSIONS or len(nome) > 255 or any(ord(char) < 32 for char in nome)
                or not photo_is_valid(content, ext)):
            erros.append({'arquivo': nome, 'motivo': 'Formato inválido ou arquivo acima de 20 MB.'})
            continue
        try:
            arquivo = salvar_imagem_upload(content, new_photo_key(galeria_id, ext), private=True)
        except (OSError, SupabaseError):
            erros.append({'arquivo': nome, 'motivo': 'Não foi possível gravar no Storage.'})
        else:
            salvas.append((nome, arquivo))
    inseridas = store_photo_rows(galeria_id, salvas) if salvas else []
    result = {'success': bool(inseridas), 'total_recebidos': len(arquivos), 'count': len(inseridas),
              'inseridas': inseridas, 'total_erros': len(erros), 'erros': erros,
              'erros_resumo': [f"{item['arquivo']}: {item['motivo']}" for item in erros]}
    if not inseridas:
        result['error'] = 'Nenhuma foto foi salva.'
    return json_response(result, 201 if inseridas else 422)


@app.delete('/api/galeria/<galeria_id:int>/fotos/<foto_id:int>')
@rate_limit()
def api_delete_foto_galeria(galeria_id, foto_id):
    with closing(get_connection()) as conn:
        lock_galeria(conn)
        row = conn.execute('SELECT arquivo FROM fotos WHERE id=? AND galeria_id=?', (foto_id, galeria_id)).fetchone()
        if not row:
            return json_response({'error': 'Foto não encontrada.'}, 404)
        arquivo = row['arquivo']
        conn.execute('DELETE FROM fotos WHERE id=? AND galeria_id=?', (foto_id, galeria_id))
        capa = conn.execute('SELECT arquivo FROM fotos WHERE galeria_id=? ORDER BY ordem, id LIMIT 1',
                            (galeria_id,)).fetchone()
        conn.execute('UPDATE galerias SET foto_capa=? WHERE id=? AND foto_capa=?',
                     (capa['arquivo'] if capa else 'assets/logo/logo.png', galeria_id, arquivo))
        conn.commit()
    remove_gallery_file(galeria_id, arquivo)
    return json_response({'success': True, 'deleted': foto_id})


def remove_gallery_file(galeria_id, arquivo):
    name = gallery_file_name(galeria_id, arquivo)
    if not name:
        return
    try:
        if arquivo.startswith(PRIVATE_MARKER):
            remover_arquivo_supabase(arquivo)
        else:
            os.unlink(os.path.join(UPLOAD_DIR, name))
    except (SupabaseError, OSError):
        log_error('backend', 'Falha ao remover imagem excluída', name, request.path)


@app.put('/api/galeria/<galeria_id:int>/fotos/<foto_id:int>/capa')
@app.post('/api/galeria/<galeria_id:int>/fotos/<foto_id:int>/capa')
@rate_limit()
def api_set_capa_foto(galeria_id, foto_id):
    """Define uma foto específica como a capa oficial da galeria"""
    conn = get_connection()
    real_gal_id = galeria_id
    cur = conn.cursor()
    cur.execute("SELECT arquivo, numero, titulo FROM fotos WHERE id = ? AND galeria_id = ?", (foto_id, real_gal_id))
    row = cur.fetchone()
    if not row:
        conn.close()
        return json_response({'error': 'Foto não encontrada'}, 404)
    arquivo = row['arquivo']
    conn.execute("UPDATE galerias SET foto_capa = ? WHERE id = ?", (arquivo, real_gal_id))
    conn.commit()
    conn.close()
    return json_response({'success': True, 'foto_capa': resolver_arquivo_supabase(arquivo), 'numero': row['numero']})

@app.get('/api/galeria/<galeria_id:int>/selecionadas')
@rate_limit()
def api_get_fotos_selecionadas(galeria_id):
    """Retorna fotos escolhidas pelo cliente e nomes formatados para busca no Windows 10 e 11"""
    conn = get_connection()
    real_gal_id = galeria_id
    cur = conn.cursor()
    cur.execute("""
    SELECT id, numero, titulo, nome_arquivo, arquivo, status, comentarios_count
    FROM fotos 
    WHERE galeria_id = ? AND status IN ('pacote', 'extra')
    ORDER BY ordem ASC, id ASC
    """, (real_gal_id,))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    
    nomes_exatos = [filename_original(row) for row in rows]
    nomes_simples = [os.path.splitext(nome)[0] for nome in nomes_exatos]
    texto_virgula = ", ".join(nomes_simples)
    texto_linhas  = "\n".join(nomes_simples)
    # Formato otimizado de busca no Windows 10 e Windows 11 Explorer: "Foto 001" OR "Foto 002"
    texto_windows = " OR ".join([f'"{n}"' for n in nomes_simples]) if nomes_simples else ""
    
    return json_response({
        'fotos': resolve_assets(rows, 'arquivo'),
        'total': len(rows),
        'pacote_count': sum(1 for r in rows if r['status'] == 'pacote'),
        'extra_count': sum(1 for r in rows if r['status'] == 'extra'),
        'nomes': nomes_simples,
        'nomes_exatos': nomes_exatos,
        'texto_lightroom': ', '.join(nomes_exatos),
        'texto_finder': ' '.join(f'"{nome}"' for nome in nomes_exatos),
        'texto_virgula': texto_virgula,
        'texto_linhas': texto_linhas,
        'texto_windows': texto_windows
    })

def parse_selection_date(prazo):
    for fmt in ('%Y-%m-%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(prazo, fmt).date()
        except (ValueError, TypeError):
            continue


def selection_deadline(galeria):
    dia = parse_selection_date(galeria['prazo_selecao'])
    if not dia:
        return None
    try:
        horario = clock_time.fromisoformat(galeria['horario_prazo'] or '23:59')
    except (ValueError, TypeError):
        horario = clock_time(23, 59)
    return datetime.combine(dia, horario, tzinfo=STUDIO_TIMEZONE)


def prazo_expirado(galeria):
    fim = selection_deadline(galeria)
    return bool(fim and datetime.now(STUDIO_TIMEZONE) >= fim)


def selection_permission(conn, galeria_id):
    user = session_user()
    if not user or user['tipo'] != 'cliente':
        return True
    row = conn.execute("""
        SELECT id FROM destinatarios WHERE galeria_id=? AND
            (cliente_id=? OR (cliente_id IS NULL AND (LOWER(email)=? OR LOWER(email)=?))) AND
            COALESCE(LOWER(permissao), '') NOT IN ('apenas visualizar', 'somente visualizar')
        LIMIT 1
    """, (galeria_id, user['id'], (user.get('email') or '').lower(), (user.get('login') or '').lower())).fetchone()
    return row is not None


def editable_gallery(conn, galeria_id):
    lock_galeria(conn)
    galeria = conn.execute('SELECT * FROM galerias WHERE id=?', (galeria_id,)).fetchone()
    if not galeria:
        halt_json('Galeria não encontrada.', 404)
    if galeria['selecao_bloqueada'] or download_enabled(galeria):
        halt_json('A seleção está bloqueada pelo estúdio.', 403)
    if prazo_expirado(galeria):
        halt_json('O prazo de seleção terminou.', 403)
    if not selection_permission(conn, galeria_id):
        halt_json('Esta galeria está disponível somente para visualização.', 403)
    return galeria


def selection_counts(conn, galeria_id):
    row = conn.execute("""
        SELECT COUNT(CASE WHEN status='pacote' THEN 1 END) AS pacote,
               COUNT(CASE WHEN status='extra' THEN 1 END) AS extra
        FROM fotos WHERE galeria_id=?
    """, (galeria_id,)).fetchone()
    return row['pacote'], row['extra']


def validate_selection(galeria, pacote, extra):
    if galeria['modo_selecao'] == 'livre':
        if extra:
            halt_json('A seleção livre não cobra fotos extras.', 409)
        return
    if pacote > galeria['limite_pacote']:
        halt_json(f"O pacote permite até {galeria['limite_pacote']} fotos.", 409)
    if extra and not galeria['permitir_extras']:
        halt_json('Esta galeria não permite fotos extras.', 409)


RULE_FIELDS = {'modo_selecao', 'minimo_pacote', 'limite_pacote', 'permitir_extras', 'valor_foto_extra', 'confirmar_extras'}


def validate_rules_change(conn, galeria_id, current, changes):
    changed = {key for key in RULE_FIELDS & changes.keys() if (
        float(current[key] or 0) != changes[key] if key == 'valor_foto_extra' else current[key] != changes[key]
    )}
    if not changed:
        return
    rules = {**dict(current), **changes}
    if rules['modo_selecao'] == 'pacote' and rules['minimo_pacote'] > rules['limite_pacote']:
        halt_json('O mínimo não pode superar as fotos incluídas no pacote.', 400)
    if current['selecao_bloqueada']:
        halt_json('Reabra a seleção antes de alterar suas regras.', 409)
    if changed & {'modo_selecao', 'limite_pacote', 'permitir_extras'}:
        rows = conn.execute('SELECT id, status FROM fotos WHERE galeria_id=? ORDER BY ordem, id', (galeria_id,)).fetchall()
        selected = {row['id'] for row in rows if row['status'] != 'nao_selecionada'}
        statuses = selection_statuses(rules, rows, selected)
        apply_photo_statuses(conn, galeria_id, rows, statuses)


def selection_statuses(galeria, rows, selected):
    ordered = sorted((row for row in rows if row['id'] in selected), key=lambda row: row['status'] != 'pacote')
    total = len(ordered)
    pacote = total if galeria['modo_selecao'] == 'livre' else min(total, galeria['limite_pacote'])
    validate_selection(galeria, pacote, total - pacote)
    return {row['id']: 'pacote' if i < pacote else 'extra' for i, row in enumerate(ordered)}


def apply_photo_statuses(conn, galeria_id, rows, statuses):
    for row in rows:
        status = statuses.get(row['id'], 'nao_selecionada')
        if status != row['status']:
            conn.execute('UPDATE fotos SET status=? WHERE id=? AND galeria_id=?', (status, row['id'], galeria_id))


def record_gallery_activity(conn, galeria_id, title, description):
    user = session_user()
    actor = 'Cliente' if user['tipo'] in ('cliente', 'galeria') else 'Fotógrafo'
    conn.execute("""
        INSERT INTO atividades (galeria_id, data_hora, autor_tipo, titulo, descricao, dispositivo, tipo_badge)
        VALUES (?, ?, ?, ?, ?, 'Web', ?)
    """, (galeria_id, datetime.now(STUDIO_TIMEZONE).isoformat(), actor, title,
          f"{user['nome']}: {description}", actor))


def sync_selection(conn, galeria_id, pacote, extra, status):
    conn.execute("""
        UPDATE destinatarios SET fotos_pacote_count=?, fotos_extras_count=?, status_convite=?
        WHERE galeria_id=?
    """, (pacote, extra, status, galeria_id))


@app.post('/api/galeria/<galeria_id:int>/fotos/<foto_id:int>/toggle')
@app.post('/api/galeria/<galeria_id:int>/fotos/<foto_id:int>/status')
@app.put('/api/galeria/<galeria_id:int>/fotos/<foto_id:int>/status')
@rate_limit()
def api_set_foto_status(galeria_id, foto_id):
    data = get_body()
    with closing(get_connection()) as conn:
        galeria = editable_gallery(conn, galeria_id)
        foto = conn.execute('SELECT status, favoritada FROM fotos WHERE id=? AND galeria_id=?',
                            (foto_id, galeria_id)).fetchone()
        if not foto:
            return json_response({'error': 'Foto não encontrada.'}, 404)
        if 'selecionada' in data or request.path.endswith('/toggle'):
            selected_value = data.get('selecionada', foto['status'] == 'nao_selecionada')
            if not isinstance(selected_value, bool):
                return json_response({'error': 'Estado da foto inválido.'}, 400)
            rows = conn.execute('SELECT id, status FROM fotos WHERE galeria_id=? ORDER BY ordem, id',
                                (galeria_id,)).fetchall()
            sent = {row['id'] for row in rows if row['status'] != 'nao_selecionada'}
            if selected_value:
                sent.add(foto_id)
            else:
                sent.discard(foto_id)
            statuses = selection_statuses(galeria, rows, sent)
            apply_photo_statuses(conn, galeria_id, rows, statuses)
            pacote = sum(value == 'pacote' for value in statuses.values())
            extra = len(statuses) - pacote
            sync_selection(conn, galeria_id, pacote, extra, 'Seleção em andamento')
            conn.execute("UPDATE galerias SET status_galeria='Seleção em andamento' WHERE id=?", (galeria_id,))
            record_gallery_activity(conn, galeria_id, 'Seleção atualizada',
                                    f'{pacote} incluídas e {extra} extras.')
            conn.commit()
            return json_response({'success': True, 'foto_id': foto_id, 'status': statuses.get(foto_id, 'nao_selecionada'),
                                  'statuses': statuses, 'pacote': pacote, 'extra': extra})
        status = data.get('status', foto['status'])
        favorita = data.get('favoritada', bool(foto['favoritada']))
        pacote, extra = selection_counts(conn, galeria_id)
        if not is_valid_status_foto(status) or not isinstance(favorita, bool):
            return json_response({'error': 'Estado da foto inválido.'}, 400)
        pacote += (status == 'pacote') - (foto['status'] == 'pacote')
        extra += (status == 'extra') - (foto['status'] == 'extra')
        if status != foto['status']:
            validate_selection(galeria, pacote, extra)
        conn.execute('UPDATE fotos SET status=?, favoritada=? WHERE id=? AND galeria_id=?',
                     (status, int(favorita), foto_id, galeria_id))
        if status != foto['status']:
            sync_selection(conn, galeria_id, pacote, extra, 'Seleção em andamento')
            conn.execute("UPDATE galerias SET status_galeria='Seleção em andamento' WHERE id=?", (galeria_id,))
            record_gallery_activity(conn, galeria_id, 'Seleção atualizada', f'{pacote} incluídas e {extra} extras.')
        conn.commit()
        return json_response({'success': True, 'foto_id': foto_id, 'status': status,
                              'favoritada': favorita, 'pacote': pacote, 'extra': extra})


def selection_ids(value):
    if not isinstance(value, list) or any(type(item) is not int or item <= 0 for item in value):
        halt_json('Lista de fotos inválida.', 400)
    return set(value)


def extra_total(galeria, extra):
    unit = decimal.Decimal(str(galeria['valor_foto_extra'] or 0)).quantize(decimal.Decimal('0.01'),
                                                                            rounding=decimal.ROUND_HALF_UP)
    return int(unit * 100) * extra


def finalize_selection(conn, galeria_id, galeria, pacote, extra, data):
    validate_selection(galeria, pacote, extra)
    if pacote + extra == 0:
        halt_json('Selecione pelo menos uma foto antes de enviar.', 400)
    if galeria['modo_selecao'] == 'pacote' and pacote < galeria['minimo_pacote']:
        halt_json(f"Selecione pelo menos {galeria['minimo_pacote']} fotos incluídas no pacote.", 409)
    total = extra_total(galeria, extra)
    if extra and galeria['confirmar_extras'] and (
        data.get('confirmar_extras') is not True or data.get('total_extras_centavos') != total
    ):
        halt_json('Revise o valor atualizado e confirme o pedido de fotos extras.', 409)
    obs = sanitize_str(data.get('observacoes'), 500)
    descricao = f'Seleção enviada com {pacote} fotos incluídas e {extra} extras.'
    if extra:
        descricao += f" Valor das extras: R$ {total / 100:.2f}."
    if obs:
        descricao += f' Observações: {obs}'
    record_gallery_activity(conn, galeria_id, 'Seleção enviada ao fotógrafo', descricao)
    sync_selection(conn, galeria_id, pacote, extra, 'Seleção enviada')
    conn.execute("UPDATE galerias SET status_galeria='Seleção enviada', selecao_bloqueada=1, pedido_extras_centavos=? WHERE id=?",
                 (total, galeria_id))
    sync_download_release(conn, galeria_id)
    return total


@app.post('/api/galeria/<galeria_id:int>/enviar-selecao')
@rate_limit(20)
def api_enviar_selecao(galeria_id):
    data = get_body()
    with closing(get_connection()) as conn:
        galeria = editable_gallery(conn, galeria_id)
        if 'pacote_ids' in data or 'extra_ids' in data:
            pacote_ids = selection_ids(data.get('pacote_ids', []))
            extra_ids = selection_ids(data.get('extra_ids', []))
            rows = conn.execute('SELECT id, status FROM fotos WHERE galeria_id=?', (galeria_id,)).fetchall()
            if pacote_ids & extra_ids or not (pacote_ids | extra_ids) <= {row['id'] for row in rows}:
                return json_response({'error': 'A seleção contém fotos inválidas.'}, 400)
            pacote, extra = len(pacote_ids), len(extra_ids)
            validate_selection(galeria, pacote, extra)
            for row in rows:
                status = 'pacote' if row['id'] in pacote_ids else 'extra' if row['id'] in extra_ids else 'nao_selecionada'
                if row['status'] != status:
                    conn.execute('UPDATE fotos SET status=? WHERE id=? AND galeria_id=?',
                                 (status, row['id'], galeria_id))
        else:
            pacote, extra = selection_counts(conn, galeria_id)
        total_extras = finalize_selection(conn, galeria_id, galeria, pacote, extra, data)
        conn.commit()
        return json_response({
            'success': True, 'mensagem': 'Seleção enviada com sucesso!',
            'pacote': pacote, 'extra': extra, 'selecao_bloqueada': 1, 'total_extras_centavos': total_extras
        })


@app.put('/api/galeria/<galeria_id:int>/status')
@rate_limit()
def api_update_galeria_status(galeria_id):
    conn = get_connection()
    try:
        lock_galeria(conn)
        if not conn.execute('SELECT id FROM galerias WHERE id=?', (galeria_id,)).fetchone():
            return json_response({'error': 'Galeria não encontrada.'}, 404)
        real_gal_id = galeria_id
        data = get_body() or {}
        novo_status = sanitize_str(data.get('status_galeria') or data.get('status', ''), 100).strip()
        bloqueado = data.get('selecao_bloqueada')

        if not novo_status and bloqueado is None:
            return json_response({'error': 'Status ou estado de bloqueio é obrigatório'}, 400)

        cur = conn.cursor()
        agora = datetime.now().strftime("%d OUT %Y %H:%M")

        # Se for liberada para ajustes, desmarca bloqueio
        if novo_status == 'Liberada para ajustes' or (bloqueado is not None and not bool(bloqueado)):
            bloqueado_val = 0
            if not novo_status:
                novo_status = 'Liberada para ajustes'
            cur.execute("UPDATE destinatarios SET status_convite = 'Liberada para ajustes' WHERE galeria_id = ?", (real_gal_id,))
            cur.execute("""
            INSERT INTO atividades (galeria_id, data_hora, autor_tipo, titulo, descricao, dispositivo, tipo_badge)
            VALUES (?, ?, 'Fotógrafo', 'Galeria liberada para ajustes', 'Fotógrafo liberou a galeria para o cliente fazer novos ajustes na seleção de fotos.', 'Painel', 'Admin')
            """, (real_gal_id, agora))
        elif novo_status in ('Seleção enviada', 'Seleção bloqueada', 'Em análise pelo fotógrafo') or (bloqueado is not None and bool(bloqueado)):
            bloqueado_val = 1
            if not novo_status:
                novo_status = 'Seleção enviada'
            cur.execute("UPDATE destinatarios SET status_convite = ? WHERE galeria_id = ?", (novo_status, real_gal_id))
            cur.execute("""
            INSERT INTO atividades (galeria_id, data_hora, autor_tipo, titulo, descricao, dispositivo, tipo_badge)
            VALUES (?, ?, 'Fotógrafo', 'Seleção bloqueada para análise', 'Fotógrafo bloqueou a seleção de fotos da galeria para análise interna.', 'Painel', 'Admin')
            """, (real_gal_id, agora))
        else:
            bloqueado_val = 0 if novo_status in ('Aguardando seleção', 'Seleção em andamento') else 1

        cur.execute("""
            UPDATE galerias 
            SET status_galeria = ?, selecao_bloqueada = ? 
            WHERE id = ?
        """, (novo_status, bloqueado_val, real_gal_id))

        sync_download_release(conn, real_gal_id)
        conn.commit()
        return json_response({
            'success': True,
            'galeria_id': real_gal_id,
            'status_galeria': novo_status,
            'selecao_bloqueada': bloqueado_val
        })
    finally:
        conn.close()

@app.post('/api/galeria/<galeria_id:int>/liberar-ajustes')
@rate_limit()
def api_liberar_ajustes_galeria(galeria_id):
    conn = get_connection()
    try:
        lock_galeria(conn)
        if not conn.execute('SELECT id FROM galerias WHERE id=?', (galeria_id,)).fetchone():
            return json_response({'error': 'Galeria não encontrada.'}, 404)
        real_gal_id = galeria_id
        cur = conn.cursor()
        cur.execute("""
            UPDATE galerias 
            SET status_galeria = 'Liberada para ajustes', selecao_bloqueada = 0 
            WHERE id = ?
        """, (real_gal_id,))
        cur.execute("UPDATE destinatarios SET status_convite = 'Liberada para ajustes' WHERE galeria_id = ?", (real_gal_id,))
        agora = datetime.now().strftime("%d OUT %Y %H:%M")
        cur.execute("""
        INSERT INTO atividades (galeria_id, data_hora, autor_tipo, titulo, descricao, dispositivo, tipo_badge)
        VALUES (?, ?, 'Fotógrafo', 'Galeria liberada para ajustes', 'Fotógrafo liberou a galeria para o cliente fazer novos ajustes na seleção.', 'Painel', 'Admin')
        """, (real_gal_id, agora))
        sync_download_release(conn, galeria_id)
        conn.commit()
        return json_response({'success': True, 'galeria_id': real_gal_id, 'status_galeria': 'Liberada para ajustes', 'selecao_bloqueada': 0})
    finally:
        conn.close()

@app.post('/api/galeria/<galeria_id:int>/bloquear-ajustes')
@rate_limit()
def api_bloquear_ajustes_galeria(galeria_id):
    conn = get_connection()
    try:
        lock_galeria(conn)
        if not conn.execute('SELECT id FROM galerias WHERE id=?', (galeria_id,)).fetchone():
            return json_response({'error': 'Galeria não encontrada.'}, 404)
        real_gal_id = galeria_id
        cur = conn.cursor()
        cur.execute("""
            UPDATE galerias 
            SET status_galeria = 'Seleção enviada', selecao_bloqueada = 1 
            WHERE id = ?
        """, (real_gal_id,))
        cur.execute("UPDATE destinatarios SET status_convite = 'Seleção enviada' WHERE galeria_id = ?", (real_gal_id,))
        agora = datetime.now().strftime("%d OUT %Y %H:%M")
        cur.execute("""
        INSERT INTO atividades (galeria_id, data_hora, autor_tipo, titulo, descricao, dispositivo, tipo_badge)
        VALUES (?, ?, 'Fotógrafo', 'Seleção bloqueada para análise', 'Fotógrafo bloqueou a seleção de fotos da galeria para análise.', 'Painel', 'Admin')
        """, (real_gal_id, agora))
        sync_download_release(conn, galeria_id)
        conn.commit()
        return json_response({'success': True, 'galeria_id': real_gal_id, 'status_galeria': 'Seleção enviada', 'selecao_bloqueada': 1})
    finally:
        conn.close()

# ==============================================================================
# 4. DESTINATÁRIOS
# ==============================================================================

@app.get('/api/galeria/<galeria_id:int>/destinatarios')
@rate_limit()
def api_get_destinatarios(galeria_id):
    with closing(get_connection()) as conn:
        pacote, extra = selection_counts(conn, galeria_id)
        rows = [dict(row) for row in conn.execute(
            'SELECT * FROM destinatarios WHERE galeria_id=? ORDER BY id', (galeria_id,)
        ).fetchall()]
        for row in rows:
            row.update(fotos_pacote_count=pacote, fotos_extras_count=extra)
        return json_response(rows)


@app.post('/api/galeria/<galeria_id:int>/destinatarios')
@rate_limit()
def api_add_destinatario(galeria_id):
    data = get_body()
    permissao = sanitize_str(data.get('permissao'), 100) or 'Pode selecionar fotos'
    conn = get_connection()
    try:
        if not conn.execute('SELECT id FROM galerias WHERE id = ?', (galeria_id,)).fetchone():
            return json_response({'error': 'Galeria não encontrada.'}, 404)
        if data.get('cliente_id'):
            cliente = get_cliente(conn, data['cliente_id'])
            if not cliente:
                return json_response({'error': 'Cliente não encontrado.'}, 404)
        else:
            email = sanitize_str(data.get('email'), 150).lower()
            cliente = conn.execute(f"SELECT {CLIENT_FIELDS} FROM usuarios WHERE tipo='cliente' AND LOWER(email)=?",
                                   (email,)).fetchone()
            if not cliente:
                cliente = save_cliente(conn, data)
        destino = link_cliente(conn, galeria_id, cliente, permissao)
        conn.commit()
        return json_response({'success': True, 'id': destino, 'cliente_id': cliente['id'],
                              'nome': cliente['nome'], 'email': cliente['email']}, 201)
    finally:
        conn.close()


@app.delete('/api/galeria/<galeria_id:int>/destinatarios/<dest_id:int>')
@rate_limit()
def api_delete_destinatario(galeria_id, dest_id):
    conn = get_connection()
    real_gal_id = galeria_id
    conn.execute("DELETE FROM destinatarios WHERE id = ? AND galeria_id = ?", (dest_id, real_gal_id))
    conn.commit()
    conn.close()
    return json_response({'success': True, 'deleted': dest_id})

# ==============================================================================
# 5. HISTÓRICO DE ATIVIDADES
# ==============================================================================

@app.get('/api/galeria/<galeria_id:int>/atividades')
@rate_limit()
def api_get_atividades(galeria_id):
    conn = get_connection()
    real_gal_id = galeria_id
    cur = conn.cursor()
    cur.execute("SELECT * FROM atividades WHERE galeria_id = ? ORDER BY id DESC LIMIT 50", (real_gal_id,))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return json_response(rows)

@app.post('/api/galeria/<galeria_id:int>/atividades')
@rate_limit()
def api_add_atividade(galeria_id):
    data = get_body()
    titulo = sanitize_str(data.get('titulo') or data.get('acao') or 'Nova Atividade', 150)
    descricao = sanitize_str(data.get('descricao') or data.get('detalhes') or '', 500)
    autor_tipo = sanitize_str(data.get('autor_tipo') or data.get('usuario') or 'Fotógrafo', 50)
    agora = datetime.now().strftime("%d %b %Y %H:%M")
    conn = get_connection()
    try:
        real_gal_id = galeria_id
        cur = conn.cursor()
        cur.execute("""
        INSERT INTO atividades (galeria_id, data_hora, autor_tipo, titulo, descricao, dispositivo, tipo_badge)
        VALUES (?, ?, ?, ?, ?, 'Computador', ?)
        """, (real_gal_id, agora, autor_tipo, titulo, descricao, autor_tipo))
        conn.commit()
    except Exception as e:
        return json_response({'success': False, 'error': str(e)}, 400)
    finally:
        conn.close()
    return json_response({'success': True})

# ==============================================================================
# 6. CONTATO DO SITE
# ==============================================================================

@app.post('/api/contato')
@app.post('/api/site/contato')
@rate_limit(15)
def api_enviar_contato():
    ip = get_client_ip()
    data = get_body()
    nome     = sanitize_str(data.get('nome', ''), 100)
    email    = sanitize_str(data.get('email', ''), 150)
    telefone = sanitize_str(data.get('telefone', ''), 20)
    mensagem = sanitize_str(data.get('mensagem', ''), 2000)

    if not nome or not mensagem:
        return json_response({'error': 'Nome e mensagem são obrigatórios'}, 400)
    if len(nome) < 2:
        return json_response({'error': 'Nome muito curto'}, 400)
    if email and not is_valid_email(email):
        return json_response({'error': 'E-mail inválido'}, 400)

    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
    INSERT INTO contatos (nome, email, telefone, mensagem)
    VALUES (?, ?, ?, ?)
    """, (nome, email, telefone, mensagem))
    msg_id = cur.lastrowid
    conn.commit()
    conn.close()

    audit(ip, '/api/contato', 'POST', None, 'CONTATO_RECEBIDO', nome, 200)
    return json_response({'success': True, 'id': msg_id,
                          'mensagem': 'Mensagem recebida! Em breve entraremos em contato.'})

@app.get('/api/contatos')
@rate_limit()
def api_get_contatos():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM contatos ORDER BY id DESC LIMIT 100")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return json_response(rows)

@app.delete('/api/contatos/<contato_id:int>')
@rate_limit()
def api_delete_contato(contato_id):
    conn = get_connection()
    conn.execute("DELETE FROM contatos WHERE id = ?", (contato_id,))
    conn.commit()
    conn.close()
    return json_response({'success': True, 'deleted': contato_id})

# ==============================================================================
# 7. GESTÃO DO SITE PÚBLICO (PAINEL ADMINISTRATIVO)
# ==============================================================================

@app.get('/api/site/categorias')
@rate_limit()
def api_get_site_categorias():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM site_categorias ORDER BY id ASC")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return json_response(rows)

@app.post('/api/site/categorias')
@rate_limit(20)
def api_add_site_categoria():
    data = get_body()
    nome = sanitize_str(data.get('nome', ''), 80)
    if not nome or len(nome) < 2:
        return json_response({'error': 'Nome da categoria é obrigatório (mín. 2 caracteres)'}, 400)

    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("INSERT INTO site_categorias (nome) VALUES (?)", (nome,))
        novo_id = cur.lastrowid
        conn.commit()
        conn.close()
        return json_response({'success': True, 'id': novo_id, 'nome': nome})
    except sqlite3.IntegrityError:
        conn.close()
        return json_response({'error': 'Categoria já existe'}, 409)

@app.delete('/api/site/categorias/<cat_id:int>')
@rate_limit()
def api_delete_site_categoria(cat_id):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT nome FROM site_categorias WHERE id = ?", (cat_id,))
        row = cur.fetchone()
        if row:
            cat_nome = row['nome']
            # Reatribui fotos da categoria para 'Geral' evitando fotos órfãs no carrossel
            conn.execute("UPDATE site_fotos SET categoria_nome = 'Geral' WHERE categoria_nome = ?", (cat_nome,))
        conn.execute("DELETE FROM site_categorias WHERE id = ?", (cat_id,))
        conn.commit()
    finally:
        conn.close()
    return json_response({'success': True, 'deleted': cat_id})

@app.get('/api/site/fotos')
@rate_limit()
def api_get_site_fotos():
    cat = sanitize_str(request.query.get('categoria', ''), 80)
    conn = get_connection()
    cur = conn.cursor()
    if cat and cat not in ('Todos', 'Todas', ''):
        cur.execute("SELECT * FROM site_fotos WHERE categoria_nome = ? ORDER BY id DESC", (cat,))
    else:
        cur.execute("SELECT * FROM site_fotos ORDER BY id DESC")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return json_response(rows)

@app.post('/api/upload')
@rate_limit(120)
def api_upload_file():
    if request.content_type.startswith('multipart/form-data'):
        upload = request.files.get('file') or request.files.get('arquivo')
        if not upload:
            return json_response({'error': 'Nenhuma imagem enviada.'}, 400)
        content = upload.file.read(MAX_PHOTO_BYTES + 1)
        orig_name = upload.filename
    else:
        data = get_body()
        content = decode_image(data.get('image') or data.get('arquivo'))
        orig_name = sanitize_str(data.get('filename'), 150) or 'foto'
    url = store_site_image(content, 'site')
    return json_response({'success': True, 'url': url, 'filename': url.rsplit('/', 1)[-1],
                          'original_name': orig_name, 'tamanho': len(content)}, 201)


def decode_image(value):
    if not isinstance(value, str) or len(value) > (MAX_PHOTO_BYTES * 4 // 3) + 100:
        halt_json('Envie uma imagem válida de até 20 MB.', 400)
    try:
        return base64.b64decode(value.split(',', 1)[-1], validate=True)
    except ValueError:
        halt_json('Imagem inválida.', 400)


def store_site_image(content, prefix):
    ext = next((ext for ext in ('.png', '.jpg', '.webp', '.gif') if photo_is_valid(content, ext)), None)
    if not ext:
        halt_json('Use uma imagem JPG, PNG, WebP ou GIF de até 20 MB.', 400)
    return salvar_imagem_upload(content, f'{prefix}_{uuid.uuid4().hex}{ext}')


def is_public_asset(value):
    return value.startswith(('https://', 'assets/', '/assets/', '/uploads/', 'uploads/')) and '..' not in value


@app.post('/api/site/fotos')
@rate_limit(40)
def api_add_site_foto():
    data = get_body()
    titulo         = sanitize_str(data.get('titulo', 'Nova Foto'), 150)
    categoria_nome = sanitize_str(data.get('categoria_nome', 'Geral'), 80)
    arquivo        = sanitize_str(data.get('arquivo', ''), 300)
    descricao      = sanitize_str(data.get('descricao', ''), 500)

    if data.get('image'):
        arquivo = store_site_image(decode_image(data['image']), 'portfolio')
    if not is_public_asset(arquivo):
        return json_response({'error': 'Selecione uma imagem válida para o portfólio.'}, 400)

    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
    INSERT INTO site_fotos (titulo, categoria_nome, arquivo, descricao)
    VALUES (?, ?, ?, ?)
    """, (titulo, categoria_nome, arquivo, descricao))
    novo_id = cur.lastrowid
    conn.commit()
    conn.close()
    return json_response({'success': True, 'id': novo_id, 'titulo': titulo,
                          'categoria_nome': categoria_nome, 'arquivo': arquivo})

@app.delete('/api/site/fotos/<foto_id:int>')
@rate_limit()
def api_delete_site_foto(foto_id):
    conn = get_connection()
    conn.execute("DELETE FROM site_fotos WHERE id = ?", (foto_id,))
    conn.commit()
    conn.close()
    return json_response({'success': True, 'deleted': foto_id})

@app.put('/api/site/fotos/<foto_id:int>')
@rate_limit(40)
def api_update_site_foto(foto_id):
    """Altera dados ou foto de um registro do carrossel"""
    data = get_body()
    titulo = sanitize_str(data.get('titulo', ''), 150)
    categoria_nome = sanitize_str(data.get('categoria_nome', ''), 80)
    arquivo = sanitize_str(data.get('arquivo', ''), 300)
    
    if data.get('image'):
        arquivo = store_site_image(decode_image(data['image']), 'portfolio')
    if arquivo and not is_public_asset(arquivo):
        return json_response({'error': 'Selecione uma imagem válida para o portfólio.'}, 400)

    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
    UPDATE site_fotos 
    SET titulo = COALESCE(NULLIF(?, ''), titulo),
        categoria_nome = COALESCE(NULLIF(?, ''), categoria_nome),
        arquivo = COALESCE(NULLIF(?, ''), arquivo)
    WHERE id = ?
    """, (titulo, categoria_nome, arquivo, foto_id))
    conn.commit()
    conn.close()
    return json_response({'success': True, 'id': foto_id, 'arquivo': arquivo})

@app.post('/api/site/logo')
@rate_limit(20)
def api_update_site_logo():
    return save_site_image('logo_url', 'logo')


def save_site_image(field, prefix):
    url = store_site_image(decode_image(get_body().get('image')), prefix)
    update_site_textos({field: url})
    return json_response({'success': True, 'url': url})


@app.get('/api/site/logo-info')
@rate_limit()
def api_get_site_logo_info():
    return json_response({'url': get_site_textos().get('logo_url') or '/assets/logo/logo.png'})


@app.get('/api/site/logo')
def api_get_site_logo():
    from bottle import redirect

    url = get_site_textos().get('logo_url') or '/assets/logo/logo.png'
    redirect(url if is_public_asset(url) else '/assets/logo/logo.png')


@app.post('/api/site/login-foto')
@rate_limit(20)
def api_update_site_login_foto():
    return save_site_image('foto_login', 'login')


@app.get('/api/site/login-foto')
@rate_limit()
def api_get_site_login_foto():
    return json_response({'url': get_site_textos().get('foto_login') or ''})


@app.get('/api/site/marca-dagua')
@rate_limit()
def api_get_site_marca_dagua():
    """Retorna as configurações atuais de posição, tamanho e opacidade da marca d'água."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT chave, valor FROM site_textos WHERE chave IN ('marca_posicao', 'marca_tamanho', 'marca_opacidade')")
        rows = {row['chave']: row['valor'] for row in cur.fetchall()}
    except Exception:
        rows = {}
    finally:
        conn.close()
    
    pos = rows.get('marca_posicao') or 'center'
    try:
        tam = int(rows.get('marca_tamanho') or 55)
    except Exception:
        tam = 55
    try:
        opac = int(rows.get('marca_opacidade') or 35)
    except Exception:
        opac = 35

    pos_map = {
        'center': 'center center',
        'bottom-right': 'calc(100% - 18px) calc(100% - 18px)',
        'bottom-left': '18px calc(100% - 18px)',
        'top-right': 'calc(100% - 18px) 18px',
        'top-left': '18px 18px',
        'repeat': 'center center'
    }
    repeat_val = 'repeat' if pos == 'repeat' else 'no-repeat'
    pos_css = pos_map.get(pos, 'center center')
    size_css = f"{tam}% auto" if pos != 'repeat' else "28% auto"
    size_large_css = f"{int(tam * 0.8)}% auto" if pos != 'repeat' else "22% auto"
    opac_css = str(round(opac / 100.0, 2))

    return json_response({
        'posicao': pos,
        'tamanho': tam,
        'opacidade': opac,
        'posicao_css': pos_css,
        'tamanho_css': size_css,
        'tamanho_large_css': size_large_css,
        'opacidade_css': opac_css,
        'repeat': repeat_val
    })

@app.post('/api/site/marca-dagua')
@rate_limit(30)
def api_update_site_marca_dagua():
    """Salva a posição, tamanho e opacidade da marca d'água no banco."""
    try:
        data = get_body()
        pos = sanitize_str(data.get('posicao', 'center'), 50)
        try:
            tam = max(15, min(95, int(data.get('tamanho', 55))))
        except Exception:
            tam = 55
        try:
            opac = max(5, min(95, int(data.get('opacidade', 35))))
        except Exception:
            opac = 35

        if pos not in ['center', 'bottom-right', 'bottom-left', 'top-right', 'top-left', 'repeat']:
            pos = 'center'

        update_site_textos({
            'marca_posicao': pos,
            'marca_tamanho': str(tam),
            'marca_opacidade': str(opac)
        })

        pos_map = {
            'center': 'center center',
            'bottom-right': 'calc(100% - 18px) calc(100% - 18px)',
            'bottom-left': '18px calc(100% - 18px)',
            'top-right': 'calc(100% - 18px) 18px',
            'top-left': '18px 18px',
            'repeat': 'center center'
        }
        repeat_val = 'repeat' if pos == 'repeat' else 'no-repeat'
        pos_css = pos_map.get(pos, 'center center')
        size_css = f"{tam}% auto" if pos != 'repeat' else "28% auto"
        size_large_css = f"{int(tam * 0.8)}% auto" if pos != 'repeat' else "22% auto"
        opac_css = str(round(opac / 100.0, 2))

        return json_response({
            'success': True,
            'posicao': pos,
            'tamanho': tam,
            'opacidade': opac,
            'posicao_css': pos_css,
            'tamanho_css': size_css,
            'tamanho_large_css': size_large_css,
            'opacidade_css': opac_css,
            'repeat': repeat_val
        })
    except Exception as e:
        import traceback
        log_error('backend', f"Erro ao atualizar marca d'água: {str(e)}", detalhe=traceback.format_exc(), rota='/api/site/marca-dagua')
        return json_response({'error': f"Erro ao salvar configurações da marca d'água: {str(e)}"}, 500)


@app.get('/api/site/pacotes')
@rate_limit()
def api_get_site_pacotes():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM site_pacotes ORDER BY id ASC")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return json_response(rows)

@app.post('/api/site/pacotes')
@rate_limit(20)
def api_add_site_pacote():
    data = get_body()
    titulo    = sanitize_str(data.get('titulo', ''), 150)
    descricao = sanitize_str(data.get('descricao', ''), 500)
    imagem = sanitize_str(data.get('imagem'), 500)
    valor = sanitize_str(data.get('valor') or data.get('preco'), 100) or 'Consultar valores'
    if not titulo:
        return json_response({'error': 'Título do pacote é obrigatório.'}, 400)
    img_b64 = data.get('image')
    if not img_b64 and imagem.startswith('data:image/'):
        img_b64 = data['imagem']
    if img_b64:
        imagem = store_site_image(decode_image(img_b64), 'pacote')
    if not imagem:
        imagem = '/assets/logo/logo.png'
    if not is_public_asset(imagem):
        return json_response({'error': 'Imagem do pacote inválida.'}, 400)

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("INSERT INTO site_pacotes (titulo, descricao, imagem, valor) VALUES (?, ?, ?, ?)",
                    (titulo, descricao, imagem, valor))
        novo_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    return json_response({'success': True, 'id': novo_id, 'imagem': imagem})

@app.delete('/api/site/pacotes/<pacote_id:int>')
@rate_limit()
def api_delete_site_pacote(pacote_id):
    conn = get_connection()
    conn.execute("DELETE FROM site_pacotes WHERE id = ?", (pacote_id,))
    conn.commit()
    conn.close()
    return json_response({'success': True, 'deleted': pacote_id})

# ── Textos Customizáveis da Página Inicial ──

@app.get('/api/site/textos')
@rate_limit()
def api_get_site_textos():
    return json_response(get_site_textos())

@app.post('/api/site/textos')
@app.put('/api/site/textos')
@rate_limit(30)
def api_update_site_textos():
    ip = get_client_ip()
    data = get_body()
    if not isinstance(data, dict):
        return json_response({'error': 'Dados inválidos'}, 400)

    # Sanitiza cada chave e valor
    sanitizado = {}
    for k, v in data.items():
        if isinstance(k, str) and isinstance(v, str):
            sanitizado[sanitize_str(k, 50)] = sanitize_str(v, 3000)

    try:
        update_site_textos(sanitizado)
        audit(ip, '/api/site/textos', 'POST', None, 'TEXTOS_SITE_UPDATE', f"{len(sanitizado)} campos atualizados", 200)
        return json_response({'success': True, 'mensagem': 'Textos da página inicial atualizados com sucesso!', 'textos': get_site_textos()})
    except Exception as e:
        import traceback
        log_error('backend', f"Erro ao atualizar textos do site: {str(e)}", detalhe=traceback.format_exc(), rota='/api/site/textos')
        return json_response({'error': f"Erro ao atualizar textos do site: {str(e)}"}, 500)


# ==============================================================================
# 8. ADMIN: LOG DE AUDITORIA & GESTÃO DE FOTÓGRAFOS
# ==============================================================================

@app.get('/api/admin/fotografos')
@rate_limit()
def api_get_admin_fotografos():
    """Lista todos os fotógrafos cadastrados no sistema."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
        SELECT id, nome, email, login, ativo, criado_em, ultimo_login
        FROM usuarios
        WHERE tipo = 'fotografo'
        ORDER BY id DESC
        """)
        rows = [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()
    return json_response(rows)

@app.post('/api/admin/fotografos')
@rate_limit(30)
def api_add_admin_fotografo():
    """Cadastra um novo fotógrafo com login, e-mail e senha segura."""
    ip = get_client_ip()
    data = get_body()
    nome = sanitize_str(data.get('nome', ''), 120)
    email = sanitize_str(data.get('email', ''), 150).strip().lower()
    senha = str(data.get('senha', '')).strip()

    if not nome or len(nome) < 2:
        return json_response({'error': 'Nome do fotógrafo é obrigatório (mínimo 2 caracteres).'}, 400)
    if not email or '@' not in email:
        return json_response({'error': 'E-mail válido é obrigatório.'}, 400)
    if not senha or len(senha) < 4:
        return json_response({'error': 'A senha deve ter no mínimo 4 caracteres.'}, 400)

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id FROM usuarios WHERE email = ? OR login = ?", (email, email))
        if cur.fetchone():
            return json_response({'error': 'Já existe um usuário com este e-mail/login cadastrado.'}, 400)

        senha_h = hash_senha(senha)
        avatar = (nome[:2] if len(nome) >= 2 else 'CF').upper()

        cur.execute("""
        INSERT INTO usuarios (tipo, nome, email, login, senha_hash, avatar, ativo)
        VALUES ('fotografo', ?, ?, ?, ?, ?, 1)
        """, (nome, email, email, senha_h, avatar))
        novo_id = cur.lastrowid
        conn.commit()
        audit(ip, '/api/admin/fotografos', 'POST', None, 'ADD_FOTOGRAFO', f'Fotógrafo {nome} ({email}) criado', 200)
        return json_response({
            'success': True,
            'id': novo_id,
            'nome': nome,
            'email': email,
            'avatar': avatar,
            'mensagem': f'Fotógrafo "{nome}" cadastrado com sucesso!'
        }, 201)
    finally:
        conn.close()

@app.delete('/api/admin/fotografos/<foto_id:int>')
@rate_limit(30)
def api_delete_admin_fotografo(foto_id):
    """Remove o login de um fotógrafo."""
    ip = get_client_ip()
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT nome, email FROM usuarios WHERE id = ? AND tipo = 'fotografo'", (foto_id,))
        row = cur.fetchone()
        if not row:
            return json_response({'error': 'Fotógrafo não encontrado.'}, 404)

        nome = row['nome']
        cur.execute("DELETE FROM usuarios WHERE id = ? AND tipo = 'fotografo'", (foto_id,))
        conn.commit()
        audit(ip, f'/api/admin/fotografos/{foto_id}', 'DELETE', None, 'DEL_FOTOGRAFO', f'Fotógrafo {nome} excluído', 200)
        return json_response({'success': True, 'deleted': foto_id, 'mensagem': f'Fotógrafo "{nome}" removido com sucesso.'})
    finally:
        conn.close()

@app.get('/api/admin/audit-log')
@rate_limit()
def api_get_audit_log():
    limite = min(int(request.query.get('limit', 50)), 200)
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limite,))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return json_response(rows)

@app.post('/api/log/error')
@rate_limit(60)
def api_report_client_error():
    """Recebe erros do frontend (window.onerror / unhandledrejection) e grava no error_log"""
    data = get_body()
    mensagem = sanitize_str(data.get('mensagem', 'Erro desconhecido'), 500)
    detalhe = sanitize_str(data.get('detalhe', ''), 2000)
    rota = sanitize_str(data.get('rota', request.environ.get('HTTP_REFERER', '')), 250)
    log_error('frontend', mensagem, detalhe, rota)
    return json_response({'success': True})

@app.get('/api/admin/error-log')
@rate_limit()
def api_get_error_log():
    """Lista erros capturados do sistema (frontend e backend)."""
    limite = min(int(request.query.get('limit', 50)), 200)
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM error_log ORDER BY id DESC LIMIT ?", (limite,))
        rows = [dict(r) for r in cur.fetchall()]
        return json_response(rows)
    finally:
        conn.close()

@app.delete('/api/admin/error-log')
@rate_limit()
def api_clear_error_log():
    """Limpa a tabela de logs de erro."""
    conn = get_connection()
    try:
        conn.execute("DELETE FROM error_log")
        conn.commit()
        return json_response({'success': True, 'mensagem': 'Log de erros limpo com sucesso.'})
    finally:
        conn.close()

@app.post('/api/admin/error-log/test')
@rate_limit()
def api_test_error_log():
    """Endpoint de teste para validar se o sistema de log de erros está ativo."""
    log_error('backend', 'Teste de verificação do sistema de diagnóstico', detalhe='Validação de integridade do error_log executada com sucesso.', rota='/api/admin/error-log/test')
    return json_response({'success': True, 'mensagem': 'Erro de teste registrado no error_log com sucesso.'})

# ==============================================================================
# 8.5 MÓDULO 2: PORTAL MULTI-GALERIA (VERCEL / SUPABASE / SQLITE)
# ==============================================================================

def portal_albums(conn, user):
    scope = gallery_scope(conn, user)
    if not scope and user['tipo'] not in ('admin', 'fotografo'):
        return []
    where = ''
    params = []
    if scope:
        where = 'WHERE g.id IN (' + ','.join('?' for _ in scope) + ')'
        params = [galeria['id'] for galeria in scope]
    albums = [dict(row) for row in conn.execute(f"""
        SELECT g.id, g.nome AS title, g.foto_capa AS cover_image_url, g.data_trabalho AS event_date,
               CASE WHEN g.modo_selecao = 'livre' THEN 0 ELSE g.limite_pacote END AS max_photos_included,
               g.modo_selecao, g.minimo_pacote, g.permitir_extras, g.confirmar_extras, g.valor_foto_extra,
               g.bloquear_clique, g.permitir_download, g.status_galeria,
               CASE WHEN g.selecao_bloqueada = 1 THEN 'concluido' ELSE 'em_selecao' END AS status,
               (SELECT COUNT(*) FROM fotos f WHERE f.galeria_id=g.id) AS total_photos,
               (SELECT COUNT(*) FROM fotos f WHERE f.galeria_id=g.id
                AND f.status IN ('pacote', 'extra')) AS selected_photos
        FROM galerias g {where} ORDER BY g.id DESC
    """, params).fetchall()]
    for album in albums:
        album['protecao_captura'] = bool(album.pop('bloquear_clique')) and not download_enabled(album)
        del album['permitir_download'], album['status_galeria']
        if scope:
            album['cover_image_url'] = proof_cover(conn, album['id'], album['cover_image_url'])
    return albums if scope else resolve_assets(albums, 'cover_image_url')


@app.get('/api/portal/<token>')
@rate_limit()
def api_get_portal_client(token):
    user = session_user()
    with closing(get_connection()) as conn:
        return json_response({'client': {'id': user['id'], 'name': user['nome'], 'access_token': token},
                              'albums': portal_albums(conn, user)})


@app.get('/api/portal/<token>/album/<album_id:int>')
@rate_limit()
def api_get_portal_album_photos(token, album_id):
    require_gallery(album_id)
    user = session_user()
    with closing(get_connection()) as conn:
        albums = portal_albums(conn, user)
        album = next((row for row in albums if row['id'] == album_id), None)
        if not album:
            return json_response({'error': 'Ensaio não encontrado.'}, 404)
        rows = proof_assets([dict(row) for row in conn.execute("""
            SELECT id, galeria_id, numero, titulo, arquivo, status, ordem FROM fotos
            WHERE galeria_id=? ORDER BY ordem, id
        """, (album_id,)).fetchall()], album_id)
        photos = [{
            'id': row['id'], 'album_id': album_id, 'original_name': row['titulo'] or row['numero'],
            'thumb_url': row['arquivo'], 'preview_url': row['arquivo'],
            'is_selected': row['status'] in ('pacote', 'extra'), 'display_order': row['ordem']
        } for row in rows]
        return json_response({'client': {'id': user['id'], 'name': user['nome']}, 'album': album,
                              'other_albums': [row for row in albums if row['id'] != album_id], 'photos': photos})


@app.post('/api/portal/<token>/album/<album_id:int>/select')
@rate_limit()
def api_post_portal_select(token, album_id):
    require_gallery(album_id)
    data = get_body()
    if 'photo_id' in data:
        if type(data['photo_id']) is not int or not isinstance(data.get('is_selected'), bool):
            return json_response({'error': 'Foto inválida.'}, 400)
    with closing(get_connection()) as conn:
        galeria = editable_gallery(conn, album_id)
        rows = conn.execute('SELECT id, status FROM fotos WHERE galeria_id=? ORDER BY ordem, id', (album_id,)).fetchall()
        ids = {row['id'] for row in rows}
        selected = {row['id'] for row in rows if row['status'] != 'nao_selecionada'}
        if 'selected_ids' in data:
            selected = selection_ids(data['selected_ids'])
            if not selected <= ids:
                return json_response({'error': 'A seleção contém fotos inválidas.'}, 400)
        elif 'photo_id' in data:
            if data['photo_id'] not in ids:
                return json_response({'error': 'Foto não encontrada.'}, 404)
            if data['is_selected']:
                selected.add(data['photo_id'])
            else:
                selected.discard(data['photo_id'])
        statuses = selection_statuses(galeria, rows, selected)
        pacote = sum(status == 'pacote' for status in statuses.values())
        extra = len(statuses) - pacote
        apply_photo_statuses(conn, album_id, rows, statuses)
        if data.get('finalize'):
            finalize_selection(conn, album_id, galeria, pacote, extra, data)
        else:
            sync_selection(conn, album_id, pacote, extra, 'Seleção em andamento')
            record_gallery_activity(conn, album_id, 'Seleção atualizada', f'{pacote} incluídas e {extra} extras.')
        conn.commit()
        return json_response({'success': True, 'selected_photos': pacote + extra})


@app.route('/portal/<token>')
@app.route('/portal/<token>/')
def serve_portal_entry(token):
    return static_file('portal.html', root=BASE_DIR)

@app.route('/portal/<token>/album/<album_id:int>')
def serve_portal_album(token, album_id):
    return static_file('portal-album.html', root=BASE_DIR)

@app.route('/public/<filepath:path>')
def serve_public_assets(filepath):
    return static_file(filepath, root=BASE_DIR)

# ==============================================================================
# 9. ARQUIVOS ESTÁTICOS (com proteções de segurança)
# ==============================================================================

# Extensões permitidas para arquivos estáticos
ALLOWED_EXTENSIONS = {
    '.html', '.css', '.js', '.png', '.jpg', '.jpeg', '.gif', '.webp',
    '.svg', '.ico', '.woff', '.woff2', '.ttf', '.eot', '.json', '.txt'
}

# Diretórios bloqueados (nunca servir)
BLOCKED_PATHS = {'banco.db', '.env', '.gitignore', 'requirements.txt',
                 'db.py', 'server.py', '__pycache__'}

@app.route('/')
@app.route('/index')
@app.route('/index.html')
@app.route('/inicio')
@app.route('/home')
def serve_index():
    return static_file('index.html', root=BASE_DIR)

@app.route('/favicon.ico')
def serve_favicon():
    ico_path = os.path.join(BASE_DIR, 'favicon.ico')
    if os.path.exists(ico_path):
        return static_file('favicon.ico', root=BASE_DIR, mimetype='image/x-icon')
    return static_file('logo.png', root=os.path.join(BASE_DIR, 'assets', 'logo'), mimetype='image/png')

@app.route('/<filepath:re:(?!api(?:/|$)).+>')
def serve_static(filepath):
    # Se a requisição for para /api/ e chegou aqui, a rota da API não existe -> 404
    if filepath.startswith('api/'):
        abort(404, 'API não encontrada')

    # Previne Path Traversal
    if '..' in filepath or filepath.startswith('/') or filepath.startswith('\\'):
        abort(403, 'Acesso negado')

    # Bloqueia acesso a arquivos sensíveis
    first_segment = filepath.split('/')[0].split('\\')[0]
    if first_segment in BLOCKED_PATHS or filepath in BLOCKED_PATHS:
        abort(403, 'Acesso negado')

    # Se não tiver extensão, verifica se existe arquivo .html correspondente (rotas amigáveis)
    _, ext = os.path.splitext(filepath)
    if not ext:
        html_candidate = filepath + '.html'
        if os.path.exists(os.path.join(BASE_DIR, html_candidate)):
            return static_file(html_candidate, root=BASE_DIR)
        abort(404, 'Página não encontrada')

    # Verifica extensão
    if ext.lower() not in ALLOWED_EXTENSIONS:
        abort(403, 'Tipo de arquivo não permitido')

    if filepath.startswith('uploads/'):
        fname = filepath[len('uploads/'):]
        if os.path.exists(os.path.join(UPLOAD_DIR, fname)):
            return static_file(fname, root=UPLOAD_DIR)
        # Fallback gracioso para containers efêmeros da Vercel: serve o logo do estúdio evitando ícone quebrado
        logo_path = os.path.join(BASE_DIR, 'assets', 'logo', 'logo.png')
        if os.path.exists(logo_path):
            return static_file('logo.png', root=os.path.join(BASE_DIR, 'assets', 'logo'))

    return static_file(filepath, root=BASE_DIR)

@app.error(403)
@app.error(404)
@app.error(405)
def client_http_error(err):
    messages = {403: 'Acesso negado.', 404: 'Recurso não encontrado.', 405: 'Método não permitido.'}
    return json_response({'error': messages[err.status_code]}, err.status_code)


@app.error(500)
def error_handler_500(err):
    error = err.exception
    if getattr(error, 'code', None) in ('40001', '23505') or getattr(error, 'pgcode', None) in ('40001', '23505'):
        return json_response({'error': 'Os dados foram alterados. Atualize a página e tente novamente.'}, 409)
    if isinstance(error, sqlite3.IntegrityError):
        return json_response({'error': 'Os dados conflitam com um registro existente.'}, 409)
    if isinstance(error, (DatabaseUnavailable, SupabaseError)):
        return json_response({'error': 'Banco de dados indisponível. Tente novamente mais tarde.'}, 503)
    log_error('backend', str(error or 'Erro interno'), str(err.traceback or ''), request.path)
    return json_response({'error': 'Ocorreu um erro interno no servidor.'}, 500)


if __name__ == '__main__':
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIServer

    class LocalServer(ThreadingMixIn, WSGIServer):
        daemon_threads = True

    port = int(os.environ.get('PORT', 8082))
    host = os.environ.get('HOST', '127.0.0.1')  # Só localhost por padrão (mais seguro)

    print("=" * 65)
    print(" CASA DA FOTO STUDIO - Servidor com Seguranca Completa")
    print("=" * 65)
    print(f"  URL:          http://{host}:{port}/")
    print(f"  Rate Limit:   {RATE_LIMIT_GERAL} req/min (auth: {RATE_LIMIT_AUTH}/min)")
    print(f"  Debug:        {'ATIVADO [ATENCAO]' if DEBUG else 'Desativado [OK]'}")
    print(f"  Bcrypt:       Ativado [OK]")
    print(f"  Sec Headers:  Ativados [OK]")
    print(f"  CORS:         {', '.join(ALLOWED_ORIGINS)}")
    print("=" * 65)


    run(app, host=host, port=port, debug=DEBUG, quiet=not DEBUG, server_class=LocalServer)
