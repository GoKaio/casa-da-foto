import json
import os
import subprocess
from contextlib import closing
from pathlib import Path

from bottle import request, static_file, redirect

from db import database_url, get_connection, is_serverless_env, lock_galeria
from supabase_client import PRIVATE_MARKER, is_supabase_configured, resolver_arquivo_supabase


def preview_key(event, photo):
    return f'vitrine/{event}/{photo}.jpg'


def register(studio):
    app = studio.app
    answer = studio.json_response
    stop = studio.halt_json

    @app.route('/api/vitrine', method=['GET', 'POST'])
    @studio.rate_limit(180)
    def local_shop():
        if is_serverless_env():
            stop('Rota da loja não configurada.', 503)
        if request.method == 'POST' and (request.content_type != 'application/json' or request.content_length > 65536):
            stop('Envie um pedido JSON de até 64 KiB.', 400)
        env = {**os.environ, 'SECRET_KEY': studio.SECRET_KEY}
        if not is_supabase_configured():
            if database_url():
                stop('Configure o Supabase para abrir a loja com PostgreSQL.', 503)
            with closing(get_connection()) as conn:
                env['DB_FILE'] = conn.execute('PRAGMA database_list').fetchone()[2]
        payload = dict(method=request.method, search=request.query_string, body=studio.get_body() if request.method == 'POST' else None,
                       ip=studio.get_client_ip())
        try:
            result = subprocess.run(['node', str(Path(studio.BASE_DIR, 'api', 'vitrine.js')), '--local'],
                                    input=json.dumps(payload), capture_output=True, encoding='utf-8',
                                    timeout=45, check=True, env=env)
            status, data = json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            stop('Confira a instalação do Node.js e a conexão da loja.', 503)
        return answer(data, status)

    @app.get('/api/vitrine-previa/<event:int>/<photo:int>')
    @app.get('/api/galeria/<event:int>/vitrine/previa/<photo:int>')
    def preview(event, photo):
        staff = request.path.startswith('/api/galeria/')
        with closing(get_connection()) as conn:
            sql = """SELECT v.id FROM venda_previas v JOIN venda_eventos e ON e.id=v.evento_id
                JOIN galerias g ON g.id=e.id LEFT JOIN projetos p ON p.id=g.projeto_id
                WHERE v.evento_id=? AND v.id=? AND v.estado='pronta'"""
            if not staff:
                sql += " AND e.publicado=1 AND COALESCE(p.visibilidade,'ativo')='ativo'"
            if not conn.execute(sql, (event, photo)).fetchone():
                stop('Prévia indisponível.', 404)
        key = preview_key(event, photo)
        if is_supabase_configured():
            return redirect(resolver_arquivo_supabase(PRIVATE_MARKER + key, 300), 302)
        return static_file(key, root=studio.UPLOAD_DIR, mimetype='image/jpeg', headers={'Cache-Control':'private, no-store'})

    @app.get('/api/galeria/<event:int>/vitrine')
    @studio.rate_limit()
    def settings(event):
        def offset(name):
            value = request.query.get(name, '0')
            if not value.isascii() or not value.isdecimal() or len(value) > 7:
                stop('Página inválida.', 400)
            return int(value)

        with closing(get_connection()) as conn:
            def rows(sql, *args):
                return [dict(r) for r in conn.execute(sql, args).fetchall()]

            gallery = conn.execute('SELECT nome FROM galerias WHERE id=?', (event,)).fetchone()
            if not gallery:
                stop('Galeria não encontrada.', 404)
            state = conn.execute('SELECT publicado,processar FROM venda_eventos WHERE id=?', (event,)).fetchone()
            photos = rows("""SELECT f.id,f.numero,f.nome_arquivo, COALESCE(v.estado,'pendente') AS estado
                FROM fotos f LEFT JOIN venda_previas v ON v.id=f.id WHERE f.galeria_id=? ORDER BY f.id LIMIT 31 OFFSET ?""",
                          event, offset('fotos'))
            groups = rows('SELECT id,nome FROM venda_pessoas WHERE evento_id=? ORDER BY id', event)
            assignments = []
            if photos:
                assignments = rows('SELECT foto_id,pessoa_id FROM venda_grupos WHERE evento_id=? AND foto_id BETWEEN ? AND ? ORDER BY foto_id,pessoa_id',
                                   event, photos[0]['id'], photos[-1]['id'])
            orders = rows('SELECT id,nome,email,total,criado FROM venda_pedidos WHERE evento_id=? ORDER BY criado DESC,id LIMIT 21 OFFSET ?',
                          event, offset('pedidos'))
            if orders:
                ids = [o['id'] for o in orders[:20]]
                items = rows('SELECT pedido_id,foto_id,arquivo_nome,produto,centavos FROM venda_itens WHERE pedido_id IN (' +
                             ','.join('?' for _ in ids) + ') ORDER BY id', *ids)
                for order in orders[:20]:
                    order['itens'] = [i for i in items if i['pedido_id'] == order['id']]
            return answer(dict(nome=gallery['nome'], publicado=bool(state and state['publicado']),
                               processar=bool(state and state['processar']), pessoas=groups, vinculos=assignments,
                               fotos=photos[:30], mais_fotos=len(photos)>30, pedidos=orders[:20], mais_pedidos=len(orders)>20,
                               opcoes=rows('SELECT id,nome,centavos FROM venda_opcoes WHERE evento_id=? ORDER BY id', event)))

    @app.post('/api/galeria/<event:int>/vitrine')
    @studio.rate_limit()
    def save(event):
        data = studio.get_body()
        action = data.get('acao')
        name = studio.sanitize_str(data.get('nome'), 100)
        with closing(get_connection()) as conn:
            lock_galeria(conn)
            if not conn.execute('SELECT id FROM galerias WHERE id=?', (event,)).fetchone():
                stop('Galeria não encontrada.', 404)
            conn.execute('INSERT INTO venda_eventos (id) VALUES (?) ON CONFLICT(id) DO NOTHING', (event,))
            if action == 'processar':
                conn.execute("DELETE FROM venda_previas WHERE evento_id=? AND estado='erro'", (event,))
                conn.execute('UPDATE venda_eventos SET processar=1 WHERE id=?', (event,))
            elif action in ('publicar', 'ocultar'):
                if action == 'publicar':
                    ready = conn.execute("""SELECT id FROM venda_previas WHERE evento_id=? AND estado='pronta'
                        AND EXISTS(SELECT 1 FROM venda_opcoes WHERE evento_id=?) LIMIT 1""", (event, event)).fetchone()
                    if not ready:
                        stop('Prepare pelo menos uma foto e cadastre uma opção de compra.', 409)
                conn.execute('UPDATE venda_eventos SET publicado=? WHERE id=?', (int(action == 'publicar'), event))
            elif action in ('opcao', 'pessoa'):
                table = 'venda_opcoes' if action == 'opcao' else 'venda_pessoas'
                ident = data.get('id')
                if ident is not None and (type(ident) is not int or not conn.execute(
                        f'SELECT id FROM {table} WHERE id=? AND evento_id=?', (ident,event)).fetchone()):
                    stop('Registro não encontrado.', 404)
                if not name:
                    stop('Informe um nome.', 400)
                fields, values = ['nome'], [name]
                if action == 'opcao':
                    price = data.get('centavos')
                    if type(price) is not int or not 1 <= price <= 10000000:
                        stop('Informe um preço entre R$ 0,01 e R$ 100.000,00.', 400)
                    fields.append('centavos')
                    values.append(price)
                if ident is None:
                    conn.execute(f"INSERT INTO {table} (evento_id,{','.join(fields)}) VALUES (?," +
                                 ','.join('?' for _ in fields) + ')', [event,*values])
                else:
                    conn.execute(f"UPDATE {table} SET " + ','.join(f+'=?' for f in fields) +
                                 ' WHERE evento_id=? AND id=?', [*values,event,ident])
            elif action == 'remover_opcao':
                if type(data.get('id')) is not int:
                    stop('Opção inválida.', 400)
                conn.execute('DELETE FROM venda_opcoes WHERE id=? AND evento_id=?', (data['id'],event))
                conn.execute('UPDATE venda_eventos SET publicado=0 WHERE id=? AND NOT EXISTS (SELECT id FROM venda_opcoes WHERE evento_id=?)',
                             (event,event))
            elif action == 'mover':
                photo = data.get('foto')
                people = data.get('pessoas')
                if type(photo) is not int or not isinstance(people,list) or len(people)>200 or any(type(i) is not int for i in people):
                    stop('Foto ou grupos inválidos.', 400)
                if not conn.execute("SELECT id FROM venda_previas WHERE evento_id=? AND id=? AND estado='pronta'", (event,photo)).fetchone():
                    stop('Foto indisponível.', 404)
                valid = {r[0] for r in conn.execute('SELECT id FROM venda_pessoas WHERE evento_id=?',(event,)).fetchall()}
                if not set(people) <= valid:
                    stop('Escolha grupos deste evento.', 400)
                conn.execute('DELETE FROM venda_grupos WHERE evento_id=? AND foto_id=?', (event,photo))
                for person in sorted(set(people)):
                    conn.execute('INSERT INTO venda_grupos (evento_id,foto_id,pessoa_id) VALUES (?,?,?)', (event,photo,person))
            else:
                stop('Ação desconhecida.', 400)
            conn.commit()
        return answer({'ok':True})
