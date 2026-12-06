document.addEventListener('DOMContentLoaded', async () => {
  const {user} = await window.studioSession;
  if (!['admin','fotografo'].includes(user?.tipo)) return;
  const root = document.getElementById('vf-admin');
  const get = sel => root.querySelector(sel);
  const id = Number(new URLSearchParams(location.search).get('id'));
  const path = '/api/galeria/' + id + '/vitrine';
  const offsets = {fotos:0,pedidos:0};
  const money = centavos => (centavos / 100).toLocaleString('pt-BR',{style:'currency', currency:'BRL'});
  let state;
  let busy = false;
  if (!id) { get('[data-message]').textContent = 'Abra a loja nas configurações de uma galeria.'; return; }
  get('[data-upload]').href = '/galeria-config.html?id=' + id + '#fotos';
  get('[data-shop]').href = '/eventos.html?evento=' + id;

  async function load() {
    state = await studioRequest(path + '?' + new URLSearchParams(offsets));
    get('h1').textContent = state.nome;
    get('[data-panel]').hidden = false;
    get('[data-state]').textContent = (state.publicado ? 'Loja publicada.' : 'Loja privada.') +
      (state.processar ? ' Processamento na fila ou em andamento.' : ' Sem processamento na fila.');
    get('[data-publish]').textContent = state.publicado ? 'Retirar do site' : 'Publicar evento no site';
    get('[data-shop]').hidden = !state.publicado;
    get('[data-products]').innerHTML = state.opcoes.map(o => `<form data-product="${o.id}">
      <label>Produto<input name="nome" value="${escapeHtml(o.nome)}" required maxlength="100"></label>
      <label>Preço em reais<input name="preco" value="${(o.centavos/100).toFixed(2)}" type="number" min=".01" max="100000" step=".01" required></label>
      <button>Salvar</button><button type="button" data-delete="${o.id}">Remover</button></form>`).join('') || '<p>Nenhuma opção cadastrada.</p>';
    get('[data-people]').innerHTML = state.pessoas.map(p => `<form data-person-form="${p.id}">
      <label>Grupo<input name="nome" value="${escapeHtml(p.nome)}" required maxlength="100"></label><button>Renomear</button></form>`).join('') || '<p>Ainda não há grupos neste evento.</p>';
    get('[data-photos]').innerHTML = state.fotos.map(f => `<article class="vf-card"><div class="vf-card-info"><strong>${escapeHtml(f.nome_arquivo || f.numero)}</strong></div>
      ${f.estado === 'pronta' ? `<img loading="lazy" alt="${escapeHtml(f.numero)}" src="${path}/previa/${f.id}"><details><summary>Alterar pessoas</summary><form data-assign="${f.id}">
      <fieldset><legend>Pessoas nesta foto</legend>${state.pessoas.map(p => `<label><input type="checkbox" name="pessoa" value="${p.id}"
      ${state.vinculos.some(v => v.foto_id===f.id && v.pessoa_id===p.id) ? 'checked' : ''}>${escapeHtml(p.nome)}</label>`).join('') || 'Crie um grupo para vincular a foto.'}</fieldset><button>Salvar grupos</button></form></details>`
      : `<p>${f.estado === 'erro' ? 'Confira o original privado e processe novamente.' : 'Aguardando processamento.'}</p>`}</article>`).join('') || '<p>Envie as primeiras fotos do evento.</p>';
    get('[data-orders]').innerHTML = state.pedidos.map(o => `<details><summary>${escapeHtml(o.nome)} · ${money(o.total)} · ${new Date(o.criado*1000).toLocaleDateString('pt-BR')}</summary>
      <p>${escapeHtml(o.email)} · Pedido ${escapeHtml(o.id)}</p><ul>${o.itens.map(i => `<li>${escapeHtml(i.arquivo_nome)} · ${escapeHtml(i.produto)} · ${money(i.centavos)}</li>`).join('')}</ul></details>`).join('') || '<p>Nenhum pedido recebido.</p>';
    root.querySelectorAll('[data-page]').forEach(b => {
      b.disabled = Number(b.dataset.step)<0 ? !offsets[b.dataset.page] : !state['mais_' + b.dataset.page];
    });
  }
  async function update(data) {
    if (busy) return;
    busy = true;
    root.setAttribute('aria-busy','true');
    try {
      if (data) await studioRequest(path,studioJson('POST',data));
      await load();
      get('[data-message]').textContent = data ? 'Alterações salvas.' : '';
      return true;
    } catch (err) { get('[data-message]').textContent = err.message; }
    finally { busy = false; root.removeAttribute('aria-busy'); }
  }
  root.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b || busy) return;
    if (b.hasAttribute('data-process')) update({acao:'processar'});
    if (b.hasAttribute('data-reload')) update();
    if (b.hasAttribute('data-publish')) update({acao:state.publicado ? 'ocultar' : 'publicar'});
    if (b.hasAttribute('data-delete')) update({acao:'remover_opcao', id:Number(b.dataset.delete)});
    if (b.hasAttribute('data-page')) { offsets[b.dataset.page] += Number(b.dataset.step); update(); }
  });
  root.addEventListener('submit', async e => {
    e.preventDefault();
    const form = e.target;
    const fields = new FormData(form);
    let data;
    if (form.hasAttribute('data-product')) data = {acao:'opcao',id:Number(form.dataset.product)||null,
      nome:fields.get('nome'),centavos:Math.round(Number(fields.get('preco'))*100)};
    if (form.hasAttribute('data-person-form')) data = {acao:'pessoa',id:Number(form.dataset.personForm)||null,nome:fields.get('nome')};
    if (form.hasAttribute('data-assign')) data = {acao:'mover',foto:Number(form.dataset.assign),pessoas:fields.getAll('pessoa').map(Number)};
    if (await update(data)) form.reset();
  });
  await update();
});
