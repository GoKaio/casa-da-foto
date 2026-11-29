'use strict';

document.addEventListener('DOMContentLoaded', async () => {
  const {user} = await window.studioSession;
  if (!['admin', 'fotografo'].includes(user?.tipo)) return;

  const search = document.getElementById('buscarCliente');
  const status = document.getElementById('estadoClientes');
  const table = document.getElementById('tabelaClientes');
  const body = document.getElementById('linhasClientes');
  const retry = document.getElementById('recarregarClientes');
  const add = document.getElementById('adicionarCliente');
  const exportButton = document.getElementById('exportarClientes');
  const contactDialog = document.getElementById('dialogoCliente');
  const galleriesDialog = document.getElementById('dialogoGaleriasCliente');
  const form = document.getElementById('formCliente');
  const feedback = document.getElementById('estadoFormCliente');
  const save = document.getElementById('salvarCliente');
  let clients = [];
  let editingId = null;

  function normalize(value) {
    return String(value ?? '').normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase();
  }

  function action(label, callback) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'studio-btn';
    button.textContent = label;
    button.addEventListener('click', callback);
    return button;
  }

  function render() {
    const query = normalize(search.value).trim();
    const numerals = query.replace(/\D/g, '');
    const shown = clients.filter(client =>
      [client.nome, client.email, client.login, client.telefone].some(field => normalize(field).includes(query)) ||
      (numerals && /^[0-9 +().-]+$/.test(query) && (client.telefone || '').includes(numerals)));
    body.replaceChildren();
    table.hidden = !shown.length;
    status.textContent = !clients.length ? 'Nenhum cliente cadastrado.' : !shown.length ? 'Nenhum cliente corresponde à busca.' :
      `${shown.length} de ${clients.length} cliente(s)`;
    for (const client of shown) {
      const row = body.insertRow();
      const identity = row.insertCell();
      const name = document.createElement('strong');
      name.className = 'block';
      name.textContent = client.nome;
      identity.append(name, document.createTextNode(client.login || client.email || '—'));
      const contact = row.insertCell();
      for (const field of [client.email, client.telefone].filter(Boolean)) {
        const line = document.createElement('span');
        line.className = 'block';
        line.textContent = field;
        contact.append(line);
      }
      if (!contact.hasChildNodes()) contact.textContent = '—';
      const galleries = row.insertCell();
      galleries.textContent = `${client.total_galerias} ${client.total_galerias === 1 ? 'galeria' : 'galerias'}`;
      const actions = row.insertCell();
      actions.append(action('Ver galerias', () => showGalleries(client)), action('Editar', () => editClient(client)),
        action('Excluir', () => deleteClient(client)));
    }
  }

  async function loadClients() {
    retry.hidden = true;
    try {
      ({clientes: clients} = await studioRequest('/api/clientes'));
      exportButton.disabled = !clients.length;
      render();
      return true;
    } catch (error) {
      status.textContent = error.message;
      retry.hidden = false;
      return false;
    }
  }

  async function editClient(client) {
    editingId = client?.id ?? null;
    form.reset();
    const picker = form.elements.galeria_id;
    picker.replaceChildren(new Option('Vincular depois', ''));
    picker.disabled = true;
    if (client) {
      for (const name of ['nome', 'email', 'telefone', 'login']) {
        form.elements[name].value = client[name] || '';
      }
    }
    const title = document.getElementById('tituloEditarCliente');
    title.textContent = client ? 'Editar cliente' : 'Adicionar cliente';
    document.getElementById('dicaSenhaCliente').textContent = client
      ? 'Preencha a senha somente para definir uma nova.'
      : 'Use pelo menos oito caracteres e informe a senha diretamente ao cliente.';
    form.elements.senha.required = !client;
    save.textContent = client ? 'Salvar alterações' : 'Cadastrar cliente';
    feedback.textContent = '';
    contactDialog.showModal();
    form.elements.nome.focus();
    try {
      const galleries = await studioRequest('/api/galerias');
      if (!contactDialog.open || editingId !== (client?.id ?? null)) return;
      for (const gallery of galleries) picker.add(new Option(gallery.nome, gallery.id));
      picker.disabled = !galleries.length;
    } catch (error) {
      if (contactDialog.open) feedback.textContent = 'Não foi possível carregar a lista de galerias.';
    }
  }

  async function showGalleries(client) {
    const list = document.getElementById('listaGaleriasCliente');
    const state = document.getElementById('estadoGaleriasCliente');
    document.getElementById('tituloGaleriasCliente').textContent = `Galerias de ${client.nome}`;
    list.replaceChildren();
    state.textContent = 'Carregando galerias…';
    document.getElementById('vincularClienteDialogo').onclick = () => {
      galleriesDialog.close();
      editClient(client);
    };
    galleriesDialog.showModal();
    try {
      const {galerias} = await studioRequest(`/api/clientes/${client.id}/galerias`);
      state.textContent = galerias.length ? '' : 'Este cliente ainda não tem galerias vinculadas.';
      for (const gallery of galerias) {
        const item = document.createElement('li');
        const link = document.createElement('a');
        link.href = `/galeria-config.html?id=${encodeURIComponent(gallery.id)}`;
        link.textContent = gallery.nome;
        item.append(link, document.createTextNode(` · ${gallery.status_galeria || 'Aguardando seleção'}`));
        list.append(item);
      }
    } catch (error) {
      state.textContent = error.message;
    }
  }

  async function deleteClient(client) {
    if (!confirm(`Excluir o cadastro de ${client.nome} e remover o acesso dele às galerias?`)) return;
    try {
      await studioRequest(`/api/clientes/${client.id}`, {method: 'DELETE'});
      if (await loadClients()) showToast('Cliente excluído.');
    } catch (error) {
      showToast(error.message, 'error');
    }
  }

  for (const dialog of [contactDialog, galleriesDialog]) {
    dialog.querySelector('[data-client-close]').onclick = () => dialog.close();
  }
  search.addEventListener('input', render);
  retry.onclick = loadClients;
  add.onclick = () => editClient();
  add.disabled = false;
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (save.disabled) return;
    save.disabled = true;
    const data = Object.fromEntries(new FormData(form));
    if (!data.senha) delete data.senha;
    if (data.galeria_id) data.galeria_id = Number(data.galeria_id);
    else delete data.galeria_id;
    try {
      const path = editingId ? `/api/clientes/${editingId}` : '/api/clientes';
      await studioRequest(path, studioJson(editingId ? 'PUT' : 'POST', data));
      contactDialog.close();
      if (await loadClients()) showToast(editingId ? 'Cadastro atualizado.' : 'Cliente cadastrado.');
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      save.disabled = false;
    }
  });

  exportButton.onclick = () => {
    const quoteCSV = value => {
      let text = String(value ?? '');
      if (/^[\s]*[=+\-@]|^[\t\r\n]/.test(text)) text = "'" + text;
      return '"' + text.replace(/"/g, '""') + '"';
    };
    const csv = [['Nome','E-mail','Telefone','Login','Galerias'],
      ...clients.map(c => [c.nome,c.email,c.telefone,c.login,c.total_galerias])]
      .map(row => row.map(quoteCSV).join(';')).join('\r\n');
    const href = URL.createObjectURL(new Blob(['\ufeff', csv], {type:'text/csv;charset=utf-8'}));
    const link = document.createElement('a');
    link.href = href;
    link.download = 'clientes-casa-da-foto.csv';
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(href), 1000);
  };
  await loadClients();
});
