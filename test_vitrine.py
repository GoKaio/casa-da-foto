from contextlib import closing
from io import BytesIO
from pathlib import Path
from uuid import uuid4
import os

from test_suite import ADMIN, studio
from PIL import Image


def test_vitrine():
    with studio() as client:
        from db import get_connection
        from scripts.facial_worker import process, proof
        blank = Image.new('RGB', (800, 600), 'gray')
        with Image.open(BytesIO(proof(blank))) as marked:
            for x in (0,400):
                for y in (0,300):
                    assert len(marked.crop((x,y,x+400,y+300)).getcolors(400*300)) > 10
        staff, visitor = client(), client()
        staff.request('/api/auth/login-admin', 'POST', ADMIN)
        event = staff.request('/api/galerias', 'POST', {'nome':'Evento de teste'},status=201)['galeria_id']
        other = staff.request('/api/galerias', 'POST', {'nome':'Outro evento'},status=201)['galeria_id']
        admin = f'/api/galeria/{event}/vitrine'
        public = f'/api/vitrine?evento={event}'
        visitor.request(admin,status=401)
        visitor.request(admin,'POST',{'acao':'publicar'},status=401)
        visitor.request(public,status=404)
        staff.request(admin,'POST',{'acao':'publicar'},status=409)
        with closing(get_connection()) as conn:
            uploads = Path(os.environ['UPLOAD_DIR'])
            ids = []
            for i in range(3):
                filename = f'gal_{event}_{uuid4().hex}.jpg'
                (uploads/filename).write_bytes(Path('assets/images/capa-estudio.jpg').read_bytes())
                ids.append(conn.execute("INSERT INTO fotos (galeria_id,numero,arquivo,nome_arquivo) VALUES (?,?,?,?)",
                                        (event,f'Foto {i+1}','/uploads/'+filename,f'ensaio-{i}.jpg')).lastrowid)
            conn.commit()
        staff.request(admin,'POST',{'acao':'processar'})
        vectors = iter([[[1,0],[0,1]], [[1,0]], []])
        process(event, lambda img: next(vectors), uploads)
        state = staff.request(admin)
        assert [p['nome'] for p in state['pessoas']] == ['Pessoa 1','Pessoa 2']
        assert len(state['vinculos']) == 3
        staff.request(admin,'POST',{'acao':'pessoa','id':state['pessoas'][0]['id'],'nome':'Turma A'})
        staff.request(admin,'POST',{'acao':'mover','foto':ids[1],'pessoas':[state['pessoas'][1]['id']]})
        staff.request(admin,'POST',{'acao':'processar'})
        process(event,lambda _: (_ for _ in ()).throw(AssertionError('Reprocessamento')),uploads)
        staff.request(admin,'POST',{'acao':'opcao','nome':'Digital','centavos':1250})
        staff.request(admin,'POST',{'acao':'opcao','nome':'Impressão','centavos':1599})
        visitor.request(f'/api/vitrine-previa/{event}/{ids[0]}',status=404)
        staff.request(admin,'POST',{'acao':'publicar'})
        assert visitor.request('/api/vitrine')['eventos'][0]['id'] == event
        catalog = visitor.request(public)
        assert len(catalog['fotos']) == 3 and 'embedding' not in str(catalog)
        first, second = catalog['opcoes']
        filtered = visitor.request(public + '&pessoa=' + str(state['pessoas'][1]['id']))
        assert [f['id'] for f in filtered['fotos']] == ids[:2]
        preview = visitor.request(catalog['fotos'][0]['previa'])
        assert preview == (uploads/f'vitrine/{event}/{ids[0]}.jpg').read_bytes()
        assert preview.startswith(b'\xff\xd8') and preview != (uploads/filename).read_bytes()
        visitor.request('/uploads/'+filename,status=404)
        order = dict(evento=event,chave=str(uuid4()),nome="D'Ávila",email='loja@example.test',
                     itens=[dict(foto=ids[0],opcao=first['id'],centavos=1250),dict(foto=ids[1],opcao=second['id'],centavos=1599)])
        visitor.request('/api/vitrine','POST',{**order,'itens':order['itens'][:1]*2},status=400)
        visitor.request('/api/vitrine','POST',{**order,'evento':other},status=404)
        visitor.request('/api/vitrine','POST',{**order,'itens':[dict(foto=ids[0],opcao=first['id'],centavos=1)]},status=409)
        receipt = visitor.request('/api/vitrine','POST',order)
        assert receipt['total'] == 2849 and receipt == visitor.request('/api/vitrine','POST',order)
        visitor.request('/api/vitrine','POST',{**order,'nome':'Outra pessoa'},status=409)
        orders = staff.request(admin)['pedidos']
        assert len(orders) == 1 and [i['arquivo_nome'] for i in orders[0]['itens']] == ['ensaio-0.jpg','ensaio-1.jpg']
        staff.request(admin,'POST',{'acao':'ocultar'})
        assert not visitor.request('/api/vitrine')['eventos']
        visitor.request(public,status=404)
        visitor.request(catalog['fotos'][0]['previa'],status=404)


if __name__ == '__main__':
    test_vitrine()
    print('test_vitrine: OK')
