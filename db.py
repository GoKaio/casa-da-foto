import math
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from threading import Lock

import bcrypt

from supabase_client import is_supabase_configured, supabase_db

DEFAULT_DB = Path(__file__).with_name('banco.db')
DB_WRITE_LOCK = 435611023
_initialized_paths = set()
_fallback_paths = {}
_init_lock = Lock()
_INSERT = re.compile(r'^INSERT\s+INTO\s+(\w+)\s*\(([^)]+)\)\s*VALUES\s*\(', re.I)


class DatabaseUnavailable(RuntimeError):
    pass


def is_serverless_env():
    return any(os.environ.get(name) for name in (
        'VERCEL', 'VERCEL_ENV', 'AWS_LAMBDA_FUNCTION_NAME', 'LAMBDA_TASK_ROOT',
    ))


def get_db_file():
    return os.environ.get('DB_FILE') or str(DEFAULT_DB)


def database_url():
    return os.environ.get('DATABASE_URL') or os.environ.get('SUPABASE_DB_URL')


def is_postgres():
    return bool(database_url() or is_supabase_configured())


def hash_senha(senha_plain: str) -> str:
    return bcrypt.hashpw(senha_plain.encode(), bcrypt.gensalt(rounds=12)).decode()


def verificar_senha(senha_plain: str, senha_hash: str) -> bool:
    try:
        return bcrypt.checkpw(senha_plain.encode(), senha_hash.encode())
    except (AttributeError, ValueError):
        return False


class Row(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


class PostgresCursor:
    def __init__(self, raw):
        self.raw = raw
        self.lastrowid = None

    def execute(self, sql, params=()):
        sql = sql.strip().rstrip(';')
        insert = _INSERT.match(sql)
        self.lastrowid = None
        if insert and insert[1] != 'site_textos' and not re.search(r'\bRETURNING\b', sql, re.I):
            self.raw.execute(sql.replace('?', '%s') + ' RETURNING id', params)
            row = self.raw.fetchone()
            self.lastrowid = row['id'] if row else None
        else:
            self.raw.execute(sql.replace('?', '%s'), params)
        return self

    @property
    def rowcount(self):
        return self.raw.rowcount

    def fetchone(self):
        row = self.raw.fetchone()
        return _pg_row(row) if row is not None else None

    def fetchall(self):
        return [_pg_row(row) for row in self.raw.fetchall()]


def _pg_row(values):
    return Row({
        key: value.isoformat() if isinstance(value, (date, datetime)) else
        float(value) if isinstance(value, Decimal) else value
        for key, value in values.items()
    })


class PostgresConnection:
    def __init__(self, raw):
        self.raw = raw

    def cursor(self):
        from psycopg2.extras import RealDictCursor

        return PostgresCursor(self.raw.cursor(cursor_factory=RealDictCursor))

    def execute(self, sql, params=()):
        return self.cursor().execute(sql, params)

    def commit(self):
        self.raw.commit()

    def rollback(self):
        self.raw.rollback()

    def close(self):
        self.raw.close()


def _quote_sql(value):
    if value is None:
        return 'NULL'
    if isinstance(value, bool):
        return 'TRUE' if value else 'FALSE'
    if isinstance(value, int) or (isinstance(value, float) and math.isfinite(value)):
        return str(value)
    if isinstance(value, (date, datetime)):
        value = value.isoformat()
    if not isinstance(value, str) or '\0' in value:
        raise ValueError('Parâmetro SQL inválido')
    escaped = value.replace('\\', '\\\\').replace("'", "''")
    return f"E'{escaped}'"


class SupabaseCursor:
    def __init__(self, connection):
        self.connection = connection
        self.operation = None
        self.rows = iter(())

    def execute(self, sql, params=()):
        sql = sql.strip().rstrip(';')
        literals = tuple(_quote_sql(value) for value in params)
        parts = sql.split('?')
        if len(parts) != len(literals) + 1:
            raise ValueError('Número incorreto de parâmetros SQL')
        sql = ''.join(part + literal for part, literal in zip(parts, (*literals, '')))
        statement = sql.split(None, 1)[0].upper()
        self.operation = {
            'sql': sql,
            'read': statement == 'SELECT' or any(re.search(r'\bRETURNING\b', part, re.I) for part in parts),
        }
        self.rows = iter(())
        if self.operation['read']:
            result = self.connection.read(self.operation, statement == 'SELECT')
            self.rows = iter(Row(row) for row in result['rows'])
        else:
            self.connection.operations.append(self.operation)
            self.connection.pending = True
        return self

    @property
    def lastrowid(self):
        return self.connection.reserve_id(self.operation)

    @property
    def rowcount(self):
        return self.connection.result(self.operation)['count']

    def fetchone(self):
        return next(self.rows, None)

    def fetchall(self):
        return list(self.rows)


class SupabaseConnection:
    def __init__(self):
        self.operations = []
        self.pending = False

    def cursor(self):
        return SupabaseCursor(self)

    def execute(self, sql, params=()):
        return self.cursor().execute(sql, params)

    def reserve_id(self, operation):
        if 'id' in operation:
            return operation['id']
        sql = operation['sql']
        insert = _INSERT.match(sql)
        if not insert or insert[1] == 'site_textos' or 'id' in [col.strip() for col in insert[2].split(',')]:
            return None
        table = insert[1]
        query = f"SELECT nextval(pg_get_serial_sequence('public.{table}', 'id')) AS id"
        result = supabase_db([{'sql': query, 'read': True}])
        row_id = result[0]['rows'][0]['id']
        operation['id'] = row_id
        operation['sql'] = sql[:insert.start(2)] + 'id, ' + sql[insert.start(2):insert.end()] + f'{row_id}, ' + sql[insert.end():]
        return row_id

    def read(self, operation, select):
        if not self.pending and select:
            result = supabase_db([operation])[0]
        else:
            result = self.preview(operation)[-1]
            if not select:
                self.pending = True
        operation['fingerprint'] = result['fingerprint']
        operation['count'] = result['count']
        self.operations.append(operation)
        return result

    def preview(self, extra=None):
        # Preserve allocated IDs when the RPC previews pending writes and rolls them back.
        operations = self.operations + ([extra] if extra is not None else [])
        for operation in operations:
            self.reserve_id(operation)
        return supabase_db(operations, preview=True)

    def result(self, operation):
        if 'count' in operation:
            return operation
        index = next(i for i, item in enumerate(self.operations) if item is operation)
        result = self.preview()[index]
        operation['count'] = result['count']
        return result

    def commit(self):
        if self.pending:
            supabase_db(self.operations)
        self.rollback()

    def rollback(self):
        self.operations.clear()
        self.pending = False

    close = rollback


def lock_galeria(conn):
    if isinstance(conn, sqlite3.Connection):
        conn.execute('BEGIN IMMEDIATE')
    elif isinstance(conn, PostgresConnection):
        conn.execute(f'SELECT pg_advisory_xact_lock({DB_WRITE_LOCK})')


def _sqlite_connection(path):
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    return conn


def _sqlite_with_schema(path, skip_init):
    conn = _sqlite_connection(path)
    try:
        if not skip_init and path not in _initialized_paths:
            init_db(conn)
            _initialized_paths.add(path)
        return conn
    except Exception:
        conn.close()
        raise


def _temporary_db(source):
    path = Path(tempfile.mkdtemp(prefix='casa-da-foto-')) / 'banco.db'
    if Path(source).is_file():
        source_uri = f'{Path(source).resolve().as_uri()}?mode=ro'
        with closing(_sqlite_connection(path)) as target, closing(sqlite3.connect(source_uri, uri=True)) as original:
            original.backup(target)
    return str(path)


def get_connection(skip_init: bool = False):
    url = database_url()
    if url:
        import psycopg2

        try:
            return PostgresConnection(psycopg2.connect(url, connect_timeout=10))
        except (psycopg2.OperationalError, psycopg2.ProgrammingError):
            raise DatabaseUnavailable('Falha ao conectar por DATABASE_URL ou SUPABASE_DB_URL.') from None
    if is_supabase_configured():
        return SupabaseConnection()
    if os.getenv('VERCEL_ENV') in ('production', 'preview'):
        raise DatabaseUnavailable('Nenhum banco persistente configurado na Vercel.')

    source = get_db_file()
    with _init_lock:
        if source not in _fallback_paths and not (is_serverless_env() and not os.environ.get('DB_FILE')):
            try:
                return _sqlite_with_schema(source, skip_init)
            except sqlite3.OperationalError as error:
                if (getattr(error, 'sqlite_errorcode', 0) & 0xff) not in (
                    sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_PERM,
                ):
                    raise
        if source not in _fallback_paths:
            _fallback_paths[source] = _temporary_db(source)
        return _sqlite_with_schema(_fallback_paths[source], skip_init)


def init_db(conn=None):
    if conn is None:
        if not is_postgres():
            get_connection().close()
        return

    cur = conn.cursor()
    cur.execute('BEGIN IMMEDIATE')

    cur.execute("""
    CREATE TABLE IF NOT EXISTS usuarios (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        tipo        TEXT NOT NULL CHECK(tipo IN ('admin','fotografo','cliente')),
        nome        TEXT NOT NULL,
        email       TEXT UNIQUE,
        login       TEXT UNIQUE,
        telefone    TEXT,
        senha_hash  TEXT NOT NULL,
        avatar      TEXT,
        ativo       INTEGER DEFAULT 1,
        tentativas_login INTEGER DEFAULT 0,
        bloqueado_ate    TEXT,
        criado_em   DATETIME DEFAULT CURRENT_TIMESTAMP,
        ultimo_login DATETIME
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS projetos (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        nome_cliente    TEXT NOT NULL,
        tipo_ensaio     TEXT NOT NULL,
        categoria_tag   TEXT NOT NULL,
        status          TEXT NOT NULL DEFAULT 'novos'
                        CHECK(status IN ('novos','andamento','revisao','entrega','finalizados','prova')),
        sessoes         INTEGER DEFAULT 1,
        prazo           TEXT,
        avatar_img      TEXT,
        criado_em       DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS galerias (
        id                    INTEGER PRIMARY KEY AUTOINCREMENT,
        projeto_id            INTEGER,
        nome                  TEXT NOT NULL,
        categoria             TEXT DEFAULT '',
        data_trabalho         TEXT DEFAULT '',
        exibicao              TEXT DEFAULT 'Ultra HD - 4K (3840 pixels)',
        idioma                TEXT DEFAULT 'Português (Brasil)',
        mensagem_acesso       TEXT,
        permitir_comentarios  INTEGER DEFAULT 1,
        permitir_compartilhar INTEGER DEFAULT 0,
        prazo_selecao         TEXT DEFAULT '',
        horario_prazo         TEXT DEFAULT '23:59',
        limite_pacote         INTEGER DEFAULT 10,
        valor_foto_extra      REAL DEFAULT 25.00,
        permitir_extras       INTEGER DEFAULT 1,
        confirmar_extras      INTEGER DEFAULT 1,
        tipo_acesso           TEXT DEFAULT 'convite',
        senha_galeria         TEXT DEFAULT '',
        marca_dagua           INTEGER DEFAULT 1,
        bloquear_clique       INTEGER DEFAULT 1,
        permitir_download     INTEGER DEFAULT 0,
        quando_disponibilizar TEXT DEFAULT 'Após revisão e aprovação do fotógrafo',
        fotos_liberadas       TEXT DEFAULT 'Somente seleção aprovada',
        formato_download      TEXT DEFAULT 'JPEG - qualidade máxima',
        perfil_cor            TEXT DEFAULT 'sRGB',
        resolucao_download    TEXT DEFAULT 'Alta resolução - tamanho original',
        versao_redes          INTEGER DEFAULT 1,
        agrupar_zip           INTEGER DEFAULT 1,
        prazo_download_dias   INTEGER DEFAULT 30,

        modo_selecao          TEXT NOT NULL DEFAULT 'pacote',
        minimo_pacote         INTEGER NOT NULL DEFAULT 0,
        cor_destaque          TEXT NOT NULL DEFAULT '#74442f',
        proporcao_fotos       TEXT NOT NULL DEFAULT '4:3',
        pedido_extras_centavos INTEGER,
        download_liberado_em  TEXT,
        avisar_expirar        INTEGER DEFAULT 1,
        organizacao_fotos     TEXT DEFAULT 'Grade regular',
        espacamento           TEXT DEFAULT 'Confortável',
        exibir_numero         INTEGER DEFAULT 1,
        mostrar_boas_vindas   INTEGER DEFAULT 1,
        foto_capa             TEXT DEFAULT 'assets/logo/logo.png',
        estilo_capa           TEXT DEFAULT 'Foto e título lado a lado',
        enquadramento         TEXT DEFAULT 'Preservar imagem original',
        tema_visual           TEXT DEFAULT 'Casa da Foto - creme e bronze',
        tipografia            TEXT DEFAULT 'Inter - clara e acolhedora',
        link_drive            TEXT DEFAULT '',
        status_galeria        TEXT DEFAULT 'Aguardando seleção',
        selecao_bloqueada     INTEGER DEFAULT 0,
        criado_em             DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (projeto_id) REFERENCES projetos(id) ON DELETE SET NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS fotos (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        galeria_id         INTEGER NOT NULL,
        numero             TEXT NOT NULL,
        titulo             TEXT,
        nome_arquivo TEXT,
        arquivo            TEXT NOT NULL,
        status             TEXT NOT NULL DEFAULT 'nao_selecionada'
                           CHECK(status IN ('pacote','extra','nao_selecionada')),
        ordem              INTEGER DEFAULT 0,
        comentarios_count  INTEGER DEFAULT 0,
        favoritada        INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (galeria_id) REFERENCES galerias(id) ON DELETE CASCADE
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS destinatarios (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        galeria_id          INTEGER NOT NULL,
        nome                TEXT NOT NULL,
        email               TEXT NOT NULL,
        cliente_id          INTEGER REFERENCES usuarios(id) ON DELETE CASCADE,
        permissao           TEXT DEFAULT 'Apenas visualizar',
        principal           INTEGER DEFAULT 0,
        status_convite      TEXT DEFAULT 'Convite preparado',
        data_convite        TEXT,
        ultimo_acesso       TEXT DEFAULT 'Aguardando acesso',
        total_acessos       INTEGER DEFAULT 0,
        fotos_pacote_count  INTEGER DEFAULT 0,
        fotos_extras_count  INTEGER DEFAULT 0,
        FOREIGN KEY (galeria_id) REFERENCES galerias(id) ON DELETE CASCADE
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS atividades (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        galeria_id  INTEGER NOT NULL,
        data_hora   TEXT NOT NULL,
        autor_tipo  TEXT NOT NULL,
        titulo      TEXT NOT NULL,
        descricao   TEXT,
        dispositivo TEXT DEFAULT 'Computador',
        tipo_badge  TEXT DEFAULT 'Fotógrafo',
        criado_em   DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (galeria_id) REFERENCES galerias(id) ON DELETE CASCADE
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS contatos (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        nome         TEXT NOT NULL,
        email        TEXT,
        telefone     TEXT,
        tipo_ensaio  TEXT,
        mensagem     TEXT NOT NULL,
        lido         INTEGER DEFAULT 0,
        data_envio   DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS site_categorias (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        nome      TEXT NOT NULL UNIQUE COLLATE NOCASE,
        criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS site_fotos (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        titulo         TEXT NOT NULL,
        categoria_nome TEXT NOT NULL,
        arquivo        TEXT NOT NULL,
        descricao      TEXT,
        criado_em      DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS site_pacotes (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        titulo    TEXT NOT NULL,
        descricao TEXT,
        imagem    TEXT,
        valor     TEXT DEFAULT 'Consultar valores',
        criado_em DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS audit_log (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        ip         TEXT,
        rota       TEXT,
        metodo     TEXT,
        usuario_id INTEGER,
        acao       TEXT,
        detalhe    TEXT,
        status     INTEGER,
        criado_em  DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS site_textos (
        chave      TEXT PRIMARY KEY,
        valor      TEXT NOT NULL,
        descricao  TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS categorias (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        nome       TEXT UNIQUE NOT NULL,
        criado_em  DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS error_log (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        origem     TEXT DEFAULT 'frontend',
        mensagem   TEXT NOT NULL,
        detalhe    TEXT,
        rota       TEXT,
        ip         TEXT,
        user_agent TEXT,
        criado_em  DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)


    cur.execute("""
    CREATE TABLE IF NOT EXISTS foto_comentarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        foto_id INTEGER NOT NULL REFERENCES fotos(id) ON DELETE CASCADE,
        autor TEXT NOT NULL,
        texto TEXT NOT NULL,
        criado_em TEXT NOT NULL
    )
    """)
    cur.execute('CREATE INDEX IF NOT EXISTS idx_foto_comentarios_foto ON foto_comentarios(foto_id, id)')
    cur.execute("""
    CREATE TABLE IF NOT EXISTS galeria_presets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT UNIQUE NOT NULL,
        configuracao TEXT NOT NULL
    )
    """)

    additions = {
        'usuarios': {'telefone': 'TEXT'},
        'galerias': {
            'valor_foto_extra': 'REAL DEFAULT 25.00',
            'link_drive': "TEXT DEFAULT ''",
            'status_galeria': "TEXT DEFAULT 'Aguardando seleção'",
            'selecao_bloqueada': 'INTEGER DEFAULT 0',
            'mensagem_acesso': "TEXT DEFAULT ''",
            'foto_capa': "TEXT DEFAULT 'assets/logo/logo.png'",
            'limite_pacote': 'INTEGER DEFAULT 10',
            'download_liberado_em': 'TEXT',
            'modo_selecao': "TEXT NOT NULL DEFAULT 'pacote'",
            'minimo_pacote': 'INTEGER NOT NULL DEFAULT 0',
            'cor_destaque': "TEXT NOT NULL DEFAULT '#74442f'",
            'proporcao_fotos': "TEXT NOT NULL DEFAULT '4:3'",
            'pedido_extras_centavos': 'INTEGER',
        },
        'projetos': {
            'visibilidade': "TEXT NOT NULL DEFAULT 'ativo' CHECK (visibilidade IN ('ativo','arquivado','lixeira'))",
            'avatar_img': "TEXT DEFAULT 'assets/logo/logo.png'",
            'categoria_tag': "TEXT DEFAULT ''",
            'sessoes': 'INTEGER DEFAULT 1',
            'prazo': "TEXT DEFAULT 'sem prazo'",
        },
        'fotos': {'favoritada': 'INTEGER NOT NULL DEFAULT 0', 'nome_arquivo': 'TEXT'},
        'destinatarios': {'cliente_id': 'INTEGER REFERENCES usuarios(id) ON DELETE CASCADE'},
    }
    for table, columns in additions.items():
        existing = {row['name'] for row in cur.execute(f'PRAGMA table_info({table})')}
        for column, definition in columns.items():
            if column not in existing:
                cur.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')

    cur.execute("""
        WITH candidatos AS (
            SELECT d.id, u.id AS cliente_id,
                   ROW_NUMBER() OVER (PARTITION BY d.galeria_id, u.id ORDER BY d.id) AS posicao,
                   COUNT(*) OVER (PARTITION BY d.id) AS total_clientes
            FROM destinatarios d
            JOIN usuarios u ON u.tipo = 'cliente'
                AND (LOWER(u.email) = LOWER(d.email) OR LOWER(u.login) = LOWER(d.email))
            WHERE d.cliente_id IS NULL
                AND NOT EXISTS (
                    SELECT 1 FROM destinatarios x WHERE x.galeria_id = d.galeria_id AND x.cliente_id = u.id
                )
        )
        UPDATE destinatarios
        SET cliente_id = (SELECT cliente_id FROM candidatos c WHERE c.id = destinatarios.id AND c.posicao = 1 AND c.total_clientes = 1)
        WHERE id IN (SELECT id FROM candidatos WHERE posicao = 1 AND total_clientes = 1)
    """)

    cur.execute("CREATE INDEX IF NOT EXISTS idx_usuarios_login ON usuarios(login)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_usuarios_email ON usuarios(email)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_fotos_galeria ON fotos(galeria_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_atividades_galeria ON atividades(galeria_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_site_fotos_cat ON site_fotos(categoria_nome)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_galerias_projeto ON galerias(projeto_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_audit_ip ON audit_log(ip)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_error_log_criado ON error_log(criado_em)")

    cur.execute("CREATE INDEX IF NOT EXISTS idx_destinatarios_galeria ON destinatarios(galeria_id)")
    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_destinatarios_cliente_galeria ON destinatarios(cliente_id, galeria_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_usuarios_telefone ON usuarios(telefone)")
    schema = Path(__file__).with_name('supabase_facial_gallery.sql').read_text(encoding='utf-8')
    tables = schema.split('-- schema:begin', 1)[1].split('-- schema:end', 1)[0]
    for statement in tables.replace('SERIAL PRIMARY KEY', 'INTEGER PRIMARY KEY AUTOINCREMENT').split(';'):
        if statement.strip():
            cur.execute(statement)
    conn.commit()

def get_site_textos() -> dict:
    """Retorna todos os textos configuráveis do site como um dicionário chave -> valor."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT chave, valor FROM site_textos")
        rows = cur.fetchall()
        return {r['chave']: r['valor'] for r in rows}
    finally:
        conn.close()

def update_site_textos(novos_textos: dict) -> bool:
    """Atualiza ou insere textos no banco de dados com segurança."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        for chave, valor in novos_textos.items():
            if isinstance(chave, str) and isinstance(valor, str):
                cur.execute("""
                INSERT INTO site_textos (chave, valor)
                VALUES (?, ?)
                ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor
                """, (chave.strip(), valor.strip()))
        conn.commit()
        return True
    finally:
        conn.close()

if __name__ == "__main__":
    init_db()
