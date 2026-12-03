import base64
from contextlib import closing
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from test_suite import ADMIN, PNG, studio


def test_novas_funcionalidades():
    with studio() as client:
        admin, owner, guest, visitor = client(), client(), client(), client()
        admin.request('/api/auth/login-admin', 'POST', ADMIN)
        pessoa = {'nome': 'Cliente de teste', 'email': 'cliente@example.test', 'login': 'cliente-teste',
                  'telefone': '(65) 99999-2222', 'senha': 'senha-cliente-teste'}
        conta = admin.request('/api/clientes', 'POST', pessoa, status=201)
        cid = conta['id']
        admin.request('/api/clientes', 'POST', pessoa, status=409)
        assert owner.request('/api/auth/login-cliente', 'POST', pessoa)['galerias'] == []
        first = admin.request('/api/projetos', 'POST',
                              {'cliente_id': cid, 'tipo_ensaio': 'Família', 'limite_pacote': 1}, status=201)
        second = admin.request('/api/galerias', 'POST',
                               {'nome': 'Formatura', 'cliente_id': cid}, status=201)
        other = admin.request('/api/projetos', 'POST',
                              {'nome_cliente': pessoa['nome'], 'tipo_ensaio': 'Outro cliente'}, status=201)
        a, b, c = (item['galeria_id'] for item in (first, second, other))
        assert len({a, b, c}) == 3
        first_project, second_project = first['projeto_id'], second['projeto_id']
        batch = '/api/projetos/lote'
        assert all(row['visibilidade'] == 'ativo' for row in admin.request('/api/projetos'))
        admin.request(batch, 'PUT', {'ids': [first_project, second_project], 'status': 'revisao'})
        admin.request(batch, 'PUT', {'ids': [first_project, second_project], 'visibilidade': 'arquivado'})
        projects = {row['id']: row for row in admin.request('/api/projetos')}
        assert all((projects[id_]['status'], projects[id_]['visibilidade']) == ('revisao', 'arquivado')
                   for id_ in (first_project, second_project))
        admin.request(batch, 'PUT', {'ids': [first_project, 999999], 'visibilidade': 'lixeira'}, status=404)
        assert next(row for row in admin.request('/api/projetos') if row['id'] == first_project)['visibilidade'] == 'arquivado'
        admin.request(batch, 'PUT', {'ids': [first_project], 'visibilidade': 'lixeira'})
        admin.request(batch, 'PUT', {'ids': [first_project, second_project], 'visibilidade': 'ativo'})
        assert len(admin.request('/api/galerias')) == 3

        route = lambda gid: f'/api/galeria/{gid}'
        vínculo = admin.request(route(a) + '/destinatarios', 'POST', {'cliente_id': cid}, status=201)
        assert admin.request(route(a) + '/destinatarios')[0]['id'] == vínculo['id']
        assert len(admin.request(route(a) + '/destinatarios')) == 1
        assert admin.request('/api/clientes')['clientes'][0]['telefone'] == '65999992222'

        login = owner.request('/api/auth/login-cliente', 'POST',
                              {'login': '65 99999-2222', 'senha': pessoa['senha']})
        assert {g['id'] for g in login['galerias']} == {a, b}
        assert login['user']['galeria_id'] in (a, b)
        assert {g['id'] for g in owner.request('/api/auth/galerias')['galerias']} == {a, b}
        owner.request(batch, 'PUT', {'ids': [first_project], 'visibilidade': 'lixeira'}, status=403)
        assert owner.request(route(a))['pode_selecionar']
        portal_album = f'/api/portal/conta/album/{a}'
        assert owner.request(portal_album)['album']['protecao_captura']
        admin.request(route(a), 'PUT', {'bloquear_clique': 0})
        assert not owner.request(portal_album)['album']['protecao_captura']
        admin.request(route(a), 'PUT', {'bloquear_clique': 1})
        owner.request(route(c), status=404)
        owner.request(f'/api/portal/conta/album/{c}', status=404)
        owner.request('/api/galerias', status=403)

        codigo = admin.request(route(a))['senha_galeria']
        acesso = guest.request('/api/auth/acesso', 'POST', {'codigo': codigo})
        assert [g['id'] for g in acesso['galerias']] == [a]
        assert 'senha_galeria' not in guest.request(route(a))
        admin.request(batch, 'PUT', {'ids': [first_project], 'visibilidade': 'lixeira'})
        assert {g['id'] for g in owner.request('/api/auth/galerias')['galerias']} == {b}
        guest.request(route(a), status=404)
        visitor.request('/api/auth/acesso', 'POST', {'codigo': codigo}, status=401)
        admin.request(batch, 'PUT', {'ids': [first_project], 'visibilidade': 'ativo'})
        assert guest.request(route(a))['id'] == a
        guest.request(route(b), status=404)
        visitor.request('/api/auth/acesso', 'POST', {'codigo': str(a)}, status=401)
        assert admin.request(route(a) + '/upload-fotos/assinar', 'POST', {})['direto'] is False

        boundary = 'teste-multipart-studio'
        partes = []
        jpeg = BytesIO()
        Image.new('RGB', (24, 16), '#734e36').save(jpeg, 'JPEG')
        for nome, dados in (('ensaio-01.png', PNG), ('ensaio-02.jfif', jpeg.getvalue()), ('arquivo.txt', b'invalido')):
            partes.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="fotos"; filename="{nome}"\r\n\r\n'.encode()
                + dados + b'\r\n'
            )
        payload = b''.join(partes) + f'--{boundary}--\r\n'.encode()
        upload = admin.request(route(a) + '/upload-fotos', 'POST', payload, status=201,
                               content_type=f'multipart/form-data; boundary={boundary}')
        assert upload['count'] == 2 and upload['total_erros'] == 1
        um, dois = upload['inseridas']
        assert dois['nome_arquivo'] == 'ensaio-02.jfif'
        assert guest.request(um['arquivo'], status=404)['ok'] is False
        assert visitor.request(um['arquivo'], status=404)['ok'] is False
        prova = owner.request(route(a) + '/fotos')
        assert prova['totais']['total'] == 2
        preview = prova['fotos'][0]['arquivo']
        assert guest.request(preview).startswith(b'\xff\xd8\xff')
        etag = guest.headers['Etag']
        assert 'private' in guest.headers['Cache-Control'] and 'no-cache' in guest.headers['Cache-Control']
        conditional = {'HTTP_IF_NONE_MATCH': etag}
        with patch('server.build_photo_preview', side_effect=AssertionError('A prévia já está no cache')):
            assert guest.request(preview, status=304, headers=conditional) == b''
            visitor.request(preview, status=401, headers=conditional)
        admin.request(route(a), 'PUT', {'marca_dagua': 0})
        guest.request(preview, headers=conditional)
        assert guest.headers['Etag'] != etag
        visitor.request(preview, status=401)
        assert owner.request(route(b) + '/fotos')['fotos'] == []

        status_um = route(a) + f"/fotos/{um['id']}/status"
        status_dois = route(a) + f"/fotos/{dois['id']}/status"
        assert owner.request(status_um, 'PUT', {'status': 'pacote', 'favoritada': True})['favoritada']
        owner.request(status_dois, 'POST', {'status': 'pacote'}, status=409)
        assert owner.request(status_dois, 'POST', {'status': 'extra'})['extra'] == 1
        assert owner.request(route(a) + '/fotos')['fotos'][0]['favoritada']
        owner.request(route(a) + '/enviar-selecao', 'POST',
                      {'pacote_ids': [um['id'], dois['id']]}, status=409)
        owner.request(route(a) + '/enviar-selecao', 'POST', {}, status=409)
        assert owner.request(route(a) + '/enviar-selecao', 'POST',
                             {'confirmar_extras': True, 'total_extras_centavos': 2500})['selecao_bloqueada']
        owner.request(status_um, 'PUT', {'favoritada': False}, status=403)
        assert not owner.request(route(b))['selecao_bloqueada']
        assert admin.request(route(a) + '/selecionadas')['texto_windows'] == '"ensaio-01" OR "ensaio-02"'

        admin.request(route(a) + '/liberar-ajustes', 'POST')
        admin.request(route(a), 'PUT', {'prazo_selecao': '2000-01-01', 'horario_prazo': '23:59'})
        assert owner.request(route(a))['prazo_expirado']
        owner.request(status_um, 'PUT', {'favoritada': False}, status=403)
        admin.request(route(a) + '/atividades', 'POST', {'titulo': 'Entrega preparada'})
        assert admin.request(route(a) + '/atividades')

        link = 'https://drive.google.com/drive/folders/teste'
        admin.request(route(a) + '/link-drive', 'PUT', {'link_drive': link})
        owner.request(f'/api/entrega/{a}/zip', status=403)
        assert owner.request(f'/api/entrega/{a}')['link_drive'] == ''
        admin.request(route(a), 'PUT', {'permitir_download': 1, 'status_galeria': 'Pronta para entrega'})
        assert not owner.request(portal_album)['album']['protecao_captura']
        entrega = owner.request(f'/api/entrega/{a}')
        assert entrega['link_drive'] == link and entrega['download_disponivel']
        download = entrega['fotos'][0]['download_url']
        assert owner.request(download) == PNG and 'attachment' in owner.headers['Content-Disposition']
        lote = owner.request(f'/api/entrega/{a}/zip')['arquivos']
        assert [foto['nome'] for foto in lote] == ['ensaio-01.png', 'ensaio-02.jfif']
        assert owner.request(lote[0]['url']) == PNG
        assert owner.request(lote[1]['url']) == jpeg.getvalue()
        from db import get_connection

        with closing(get_connection()) as conn:
            conn.execute('UPDATE galerias SET download_liberado_em=? WHERE id=?', ('2000-01-01T00:00:00-04:00', a))
            conn.commit()
        assert not owner.request(f'/api/entrega/{a}')['download_disponivel']
        view = owner.request(route(a))
        assert view['entrega_liberada'] and not view['download_disponivel']
        owner.request(download, status=403)
        owner.request(f'/api/entrega/{a}/zip', status=403)
        owner.request(f'/api/entrega/{c}', status=404)
        admin.request(f'/api/entrega/{c + 10}', status=404)

        pacote = admin.request('/api/site/pacotes', 'POST',
                               {'titulo': 'Ensaio', 'preco': 'R$ 500', 'image': base64.b64encode(PNG).decode()})
        assert visitor.request('/api/site/pacotes')[0]['valor'] == 'R$ 500'
        admin.request(f"/api/site/pacotes/{pacote['id']}", 'DELETE')
        contato = visitor.request('/api/site/contato', 'POST', {
            'nome': 'Contato de teste', 'email': 'contato@example.test',
            'telefone': '65999999999', 'mensagem': 'Gostaria de agendar um ensaio.'
        })
        admin.request(f"/api/contatos/{contato['id']}", 'DELETE')
        assert admin.request('/api/contatos') == []

        admin.request(route(a), 'PUT', {'senha_galeria': ''})
        guest.request(preview, status=404, headers=conditional)
        admin.request(route(a) + f"/fotos/{dois['id']}", 'DELETE')
        admin.request(dois['arquivo'], status=404)
        admin.request(f'/api/clientes/{cid}', 'PUT', {'email': 'atualizado@example.test'})
        assert {g['id'] for g in owner.request('/api/auth/galerias')['galerias']} == {a, b}
        admin.request(f"/api/projetos/{other['projeto_id']}", 'DELETE')
        assert len(admin.request('/api/galerias')) == 2
        admin.request(f'/api/clientes/{cid}', 'DELETE')
        assert owner.request('/api/auth/session')['user'] is None
        assert len(admin.request('/api/galerias')) == 2


def test_upload_assinado():
    with studio() as client:
        admin = client()
        admin.request('/api/auth/login-admin', 'POST', ADMIN)
        gid = admin.request('/api/galerias', 'POST', {'nome': 'Upload assinado'}, status=201)['id']
        path = f'/api/galeria/{gid}/upload-fotos'
        metadata = {'filename': 'ensaio.png', 'tamanho': len(PNG)}
        with patch('server.is_supabase_configured', return_value=True), \
             patch('server.assinar_upload_supabase', return_value='https://storage.example/teste') as sign, \
             patch('server.arquivo_supabase_existe', side_effect=(False, True, True)), \
             patch('server.resolver_arquivos_supabase', side_effect=lambda values: {
                 value: 'https://storage.example/arquivo' for value in values if value
             }):
            signed = admin.request(path + '/assinar', 'POST', metadata)
            assert signed['direto'] and signed['url'].startswith('https://')
            sign.assert_called_once_with(signed['arquivo'])
            confirmation = {'arquivo': signed['arquivo'], **metadata}
            admin.request(path + '/confirmar', 'POST', confirmation, status=409)
            first = admin.request(path + '/confirmar', 'POST', confirmation, status=201)
            retried = admin.request(path + '/confirmar', 'POST', confirmation, status=201)
            assert first['inseridas'] == retried['inseridas']
            assert admin.request(f'/api/galeria/{gid}/fotos')['totais']['total'] == 1


def test_prova_profissional():
    with studio() as client:
        admin, owner, outsider = client(), client(), client()
        admin.request('/api/auth/login-admin', 'POST', ADMIN)
        conta = {'nome': 'Pessoa', 'email': 'pessoa@example.test', 'senha': 'cliente-teste-2026'}
        uid = admin.request('/api/clientes', 'POST', conta, status=201)['id']
        def galeria(nome, **fields):
            gid = admin.request('/api/galerias', 'POST', {'nome': nome, **fields}, status=201)['id']
            return f'/api/galeria/{gid}', gid

        path, gid = galeria('Por pacote', cliente_id=uid)
        admin.request(path, 'PUT', {'minimo_pacote': 4, 'limite_pacote': 2}, status=400)
        admin.request(path, 'PUT', {'minimo_pacote': 2, 'limite_pacote': 2, 'valor_foto_extra': 12.99,
                                    'tema_visual': 'escuro', 'cor_destaque': '#192837', 'proporcao_fotos': '2:3'})
        preset = admin.request('/api/galeria-presets', 'POST', {'nome': 'Retratos', 'galeria_id': gid}, status=201)
        isolated, iid = galeria('Outro ensaio', preset_id=preset['id'])
        configured = admin.request(isolated)
        assert (configured['tema_visual'], configured['minimo_pacote'], configured['proporcao_fotos']) == ('escuro', 2, '2:3')
        assert configured['senha_galeria'] != admin.request(path)['senha_galeria']
        admin.request('/api/galeria-presets', 'POST', {'nome': 'retratos', 'galeria_id': gid}, status=409)
        admin.request(f"/api/galeria-presets/{preset['id']}", 'DELETE')
        assert admin.request('/api/galeria-presets')['presets'] == []

        picture = base64.b64encode(PNG).decode()
        batch = {'fotos': [{'image': picture, 'filename': nome} for nome in ['João #1.PNG', 'A.2.png', 'file 3.png']]}
        fotos = admin.request(path + '/fotos', 'POST', batch, status=201)['inseridas']
        owner.request('/api/auth/login-cliente', 'POST', {'login': conta['email'], 'senha': conta['senha']})
        code = admin.request(isolated)['senha_galeria']
        outsider.request('/api/auth/acesso', 'POST', {'codigo': code})
        def action(foto):
            return f"{path}/fotos/{foto['id']}/status"

        owner.request(action(fotos[0]), 'PUT', {'selecionada': True})
        owner.request(path + '/enviar-selecao', 'POST', {}, status=409)
        for foto in fotos[1:]:
            choice = owner.request(action(foto), 'PUT', {'selecionada': True})
        assert choice['extra'] == 1 and choice['status'] == 'extra'
        promoted = owner.request(action(fotos[0]), 'PUT', {'selecionada': False})
        assert promoted['statuses'][str(fotos[2]['id'])] == 'pacote' and promoted['extra'] == 0
        owner.request(action(fotos[0]), 'PUT', {'selecionada': True})
        comment = f"{path}/fotos/{fotos[0]['id']}/comentarios"
        assert owner.request(comment, 'POST', {'texto': 'Ajustar o enquadramento'}, status=201)['comentario']['autor'] == 'Pessoa'
        assert admin.request(comment)['comentarios'][0]['texto'] == 'Ajustar o enquadramento'
        outsider.request(comment, status=404)
        owner.request(path + '/enviar-selecao', 'POST', {'confirmar_extras': True, 'total_extras_centavos': 1298}, status=409)
        enviado = owner.request(path + '/enviar-selecao', 'POST', {'confirmar_extras': True, 'total_extras_centavos': 1299})
        assert enviado['total_extras_centavos'] == 1299
        assert owner.request(path)['estado_cliente'] == 'Aguardando edição'
        owner.request(comment, 'POST', {'texto': 'Após o bloqueio'}, status=403)
        export = admin.request(path + '/selecionadas')
        assert export['nomes_exatos'] == ['João #1.PNG', 'A.2.png', 'file 3.png']
        assert {item['titulo'] for item in admin.request(path + '/atividades')} >= {'Comentário em foto', 'Seleção atualizada'}

        livre, lid = galeria('Livre', cliente_id=uid)
        admin.request(livre, 'PUT', {'modo_selecao': 'livre', 'limite_pacote': 1, 'permitir_extras': 0})
        for foto in admin.request(livre + '/fotos', 'POST', batch, status=201)['inseridas']:
            updated = owner.request(f"{livre}/fotos/{foto['id']}/status", 'PUT', {'selecionada': True})
        assert (updated['pacote'], updated['extra']) == (3, 0)
        assert owner.request(livre + '/enviar-selecao', 'POST', {})['pacote'] == 3
        assert owner.request(f'/api/entrega/{lid}/zip', status=403)['ok'] is False


def test_cadastro_cliente_vinculado():
    with studio() as client:
        admin, owner, visitor = client(), client(), client()
        admin.request('/api/auth/login-admin', 'POST', ADMIN)
        gid = admin.request('/api/galerias', 'POST', {'nome': 'Retratos'}, status=201)['galeria_id']
        another = admin.request('/api/galerias', 'POST', {'nome': 'Externo'}, status=201)['galeria_id']
        credentials = {'nome': 'Cliente novo', 'email': 'novo@example.test', 'telefone': '(65) 99999-1234', 'senha': 'cliente-teste-2026'}
        admin.request('/api/clientes', 'POST', {**credentials, 'galeria_id': gid + 100}, status=404)
        assert admin.request('/api/clientes')['clientes'] == []
        cid = admin.request('/api/clientes', 'POST', {**credentials, 'galeria_id': gid}, status=201)['id']
        assert admin.request('/api/clientes')['clientes'][0]['total_galerias'] == 1
        visit = owner.request('/api/auth/login-cliente', 'POST', {'login': credentials['email'].upper(), 'senha': credentials['senha']})
        assert [item['id'] for item in visit['galerias']] == [gid]
        assert owner.request(f'/api/galeria/{gid}/fotos')['fotos'] == []
        owner.request(f'/api/galeria/{another}/fotos', status=404)
        owner.request(f'/api/clientes/{cid}/galerias', status=403)
        visitor.request('/api/clientes', status=401)
        admin.request(f'/api/clientes/{cid}', 'PUT', {'galeria_id': gid})
        assert len(admin.request(f'/api/galeria/{gid}/destinatarios')) == 1
        assert [item['id'] for item in admin.request(f'/api/clientes/{cid}/galerias')['galerias']] == [gid]


if __name__ == '__main__':
    test_novas_funcionalidades()
    test_upload_assinado()
    test_prova_profissional()
    test_cadastro_cliente_vinculado()
    print('test_novas_funcoes: OK')
