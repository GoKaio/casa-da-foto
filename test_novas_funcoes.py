import base64
from contextlib import closing
from unittest.mock import patch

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
        assert owner.request(route(a))['pode_selecionar']
        owner.request(route(c), status=404)
        owner.request(f'/api/portal/conta/album/{c}', status=404)
        owner.request('/api/galerias', status=403)

        codigo = admin.request(route(a))['senha_galeria']
        acesso = guest.request('/api/auth/acesso', 'POST', {'codigo': codigo})
        assert [g['id'] for g in acesso['galerias']] == [a]
        assert 'senha_galeria' not in guest.request(route(a))
        guest.request(route(b), status=404)
        visitor.request('/api/auth/acesso', 'POST', {'codigo': str(a)}, status=401)
        assert admin.request(route(a) + '/upload-fotos/assinar', 'POST', {})['direto'] is False

        boundary = 'teste-multipart-studio'
        partes = []
        for nome, dados in (('ensaio-01.png', PNG), ('ensaio-02.png', PNG), ('arquivo.txt', b'invalido')):
            partes.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="fotos"; filename="{nome}"\r\n\r\n'.encode()
                + dados + b'\r\n'
            )
        payload = b''.join(partes) + f'--{boundary}--\r\n'.encode()
        upload = admin.request(route(a) + '/upload-fotos', 'POST', payload, status=201,
                               content_type=f'multipart/form-data; boundary={boundary}')
        assert upload['count'] == 2 and upload['total_erros'] == 1
        um, dois = upload['inseridas']
        assert guest.request(um['arquivo']) == PNG
        assert visitor.request(um['arquivo'], status=404)['ok'] is False
        assert owner.request(route(a) + '/fotos')['totais']['total'] == 2
        assert owner.request(route(b) + '/fotos')['fotos'] == []

        status_um = route(a) + f"/fotos/{um['id']}/status"
        status_dois = route(a) + f"/fotos/{dois['id']}/status"
        assert owner.request(status_um, 'PUT', {'status': 'pacote', 'favoritada': True})['favoritada']
        owner.request(status_dois, 'POST', {'status': 'pacote'}, status=409)
        assert owner.request(status_dois, 'POST', {'status': 'extra'})['extra'] == 1
        assert owner.request(route(a) + '/fotos')['fotos'][0]['favoritada']
        owner.request(route(a) + '/enviar-selecao', 'POST',
                      {'pacote_ids': [um['id'], dois['id']]}, status=409)
        assert owner.request(route(a) + '/enviar-selecao', 'POST', {})['selecao_bloqueada']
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
        assert owner.request(f'/api/entrega/{a}')['link_drive'] == ''
        admin.request(route(a), 'PUT', {'permitir_download': 1, 'status_galeria': 'Pronta para entrega'})
        entrega = owner.request(f'/api/entrega/{a}')
        assert entrega['link_drive'] == link and entrega['download_disponivel']
        download = entrega['fotos'][0]['download_url']
        assert owner.request(download) == PNG and 'attachment' in owner.headers['Content-Disposition']
        from db import get_connection

        with closing(get_connection()) as conn:
            conn.execute('UPDATE galerias SET download_liberado_em=? WHERE id=?', ('2000-01-01T00:00:00-04:00', a))
            conn.commit()
        assert not owner.request(f'/api/entrega/{a}')['download_disponivel']
        owner.request(download, status=403)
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
        guest.request(route(a), status=404)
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
    test_cadastro_cliente_vinculado()
    print('test_novas_funcoes: OK')
