'use strict';

document.addEventListener('DOMContentLoaded', async () => {
  const { user } = await window.studioSession;
  if (!['admin', 'fotografo'].includes(user?.tipo)) return;

  const byId = id => document.getElementById(id);
  const stages = {
    novos: 'Em preparação',
    andamento: 'Em andamento',
    revisao: 'Em revisão',
    entrega: 'Entrega',
    finalizados: 'Finalizados'
  };
  const board = byId('projectBoard');
  const filters = byId('projectFilters');
  const status = byId('kanbanResults');
  const dialog = byId('projectActions');
  const stageFilter = byId('filtroEtapa');
  const batchStage = byId('projectBatchStage');
  const batchArchive = byId('projectBatchArchive');
  const batchTrash = byId('projectBatchTrash');
  const checked = new Set();
  let projects = [];
  let visible = [];
  let scope = 'ativo';
  let view = localStorage.getItem('studio-project-view') || (matchMedia('(max-width: 650px)').matches ? 'lista' : 'quadro');
  let loaded = false;
  let busy = false;
  let dragged = null;
  let requestCount = 0;

  const normalized = value => String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
  const stage = project => project.status === 'prova' ? 'entrega' : (stages[project.status] ? project.status : 'novos');
  const title = project => project.nome_projeto?.replace(/^Galeria - /, '') || project.tipo_ensaio || project.nome_cliente;
  const category = project => project.categoria_tag || project.tipo_ensaio;
  const formatDay = new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/Cuiaba', dateStyle: 'short' });
  const dateKey = value => {
    const text = String(value || '').trim();
    const short = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(text);
    if (short) return `${short[3]}-${short[2]}-${short[1]}`;
    if (!/^\d{4}-\d{2}-\d{2}/.test(text)) return '';
    const timestamp = Date.parse(text);
    if (!Number.isFinite(timestamp)) return '';
    return /(?:Z|[+-]\d{2}:\d{2})$/.test(text) ? formatDay.format(timestamp) : text.slice(0, 10);
  };
  const deadline = project => dateKey(project.prazo_galeria) || dateKey(project.prazo);
  const dateLabel = date => date ? date.split('-').reverse().join('/') : 'Sem prazo';
  const options = (selected, prompt) => `<option value="">${prompt}</option>` +
    Object.entries(stages).map(([key, label]) => `<option value="${key}" ${selected === key ? 'selected' : ''}>${label}</option>`).join('');

  function refreshOptions() {
    for (const [id, getter, first] of [
      ['filtroCliente', project => project.nome_cliente, 'Todos'],
      ['filtroCategoria', category, 'Todas']
    ]) {
      const select = byId(id);
      const current = select.value;
      const values = [...new Set(projects.filter(p => p.visibilidade === scope).map(getter).filter(Boolean))];
      values.sort((a, b) => a.localeCompare(b, 'pt-BR', { sensitivity: 'base' }));
      select.replaceChildren(new Option(first, ''), ...values.map(value => new Option(value, value)));
      if (values.includes(current)) select.value = current;
    }
  }

  function visibleProjects() {
    const query = normalized(byId('kanbanSearchInput').value);
    const client = byId('filtroCliente').value;
    const selectedCategory = byId('filtroCategoria').value;
    const period = byId('filtroPeriodo').value;
    let from = '';
    let through = '';
    if (period === 'personalizado') {
      from = byId('projectStart').value;
      through = byId('projectEnd').value;
    } else if (period) {
      through = formatDay.format(new Date());
      const date = new Date(`${through}T12:00:00-04:00`);
      const days = { hoje: 0, semana: 6, mes: 29 }[period];
      date.setUTCDate(date.getUTCDate() - days);
      from = formatDay.format(date);
    }

    const matches = projects.filter(project => {
      const created = dateKey(project.criado_em);
      return project.visibilidade === scope &&
        (!client || project.nome_cliente === client) &&
        (!selectedCategory || category(project) === selectedCategory) &&
        (!stageFilter.value || stage(project) === stageFilter.value) &&
        (!from || (created && created >= from)) &&
        (!through || (created && created <= through)) &&
        normalized([title(project), project.nome_cliente, category(project), ...project.galleries.map(g => g.nome_projeto)].join(' ')).includes(query);
    });

    const getNameOrder = (a, b) => title(a).localeCompare(title(b), 'pt-BR', { sensitivity: 'base' });
    const sorters = {
      recente: (a, b) => b.id - a.id,
      antigo: (a, b) => a.id - b.id,
      nome_asc: getNameOrder,
      nome_desc: (a, b) => getNameOrder(b, a),
      prazo: (a, b) => (deadline(a) || '9999').localeCompare(deadline(b) || '9999'),
      envio: (a, b) => b.lastSubmission - a.lastSubmission
    };
    return matches.sort(sorters[byId('filtroOrdenacao').value]);
  }

  function projectLink(project) {
    return `/galeria-config.html?id=${project.galeria_id}&projeto_id=${project.id}`;
  }

  function projectIdentity(project, includeClient) {
    const name = escapeHtml(title(project));
    const heading = project.galeria_id && project.visibilidade !== 'lixeira'
      ? `<a href="${projectLink(project)}">${name}</a>` : `<span>${name}</span>`;
    return `<div class="project-identity">
      <img src="${escapeHtml(project.foto_capa || '/assets/logo/logo.png')}" alt="" loading="lazy" width="44" height="44">
      <div><strong>${heading}</strong>
      <span class="${includeClient ? '' : 'project-list-mobile-meta'}">${escapeHtml(project.nome_cliente)}${includeClient ? '' : ` · ${dateLabel(deadline(project))}`}</span></div>
    </div>`;
  }

  function projectControls(project) {
    return `<button type="button" class="project-more" data-action="open" aria-label="Ações de ${escapeHtml(title(project))}" aria-haspopup="dialog">⋯</button>`;
  }

  const checkbox = project =>
    `<input type="checkbox" data-action="select" aria-label="Selecionar ${escapeHtml(title(project))}">`;

  function renderCard(project) {
    const count = project.galleries.length > 1 ? `${project.galleries.length} galerias` :
      `${project.total_fotos} ${project.total_fotos === 1 ? 'foto' : 'fotos'}`;
    return `<article class="kanban-item-card project-card" data-project-id="${project.id}" draggable="${scope === 'ativo'}">
      <div class="project-card-tools">${checkbox(project)}${projectControls(project)}</div>
      ${projectIdentity(project, true)}
      <div class="project-card-meta"><span>${escapeHtml(category(project))}</span><span>${count}</span></div>
      <div class="project-card-foot"><span>${dateLabel(deadline(project))}</span>
      <span class="project-proof-status" title="${escapeHtml(project.status_galeria)}">${escapeHtml(project.status_galeria)}</span></div>
    </article>`;
  }

  function renderList() {
    return `<div class="project-table-wrap"><table class="project-table">
      <thead><tr><th><input type="checkbox" data-action="select-all" aria-label="Selecionar todos os projetos visíveis"></th>
        <th>Projeto</th><th>Cliente</th><th>Prazo</th><th>Etapa</th><th>Ações</th></tr></thead>
      <tbody>${visible.map(project => `<tr data-project-id="${project.id}">
        <td>${checkbox(project)}</td><td>${projectIdentity(project, false)}</td>
        <td>${escapeHtml(project.nome_cliente)}</td><td>${dateLabel(deadline(project))}</td>
        <td><span class="project-stage-label" data-stage="${stage(project)}">${stages[stage(project)]}</span></td>
        <td>${projectControls(project)}</td>
      </tr>`).join('')}</tbody></table></div>`;
  }

  function updateSelection() {
    byId('projectBatch').hidden = !checked.size;
    byId('projectSelectedCount').textContent = `${checked.size} ${checked.size === 1 ? 'projeto selecionado' : 'projetos selecionados'}`;
    batchStage.hidden = scope !== 'ativo';
    batchArchive.textContent = scope === 'ativo' ? 'Arquivar' : 'Restaurar';
    batchTrash.hidden = scope === 'lixeira';
    for (const input of board.querySelectorAll('[data-action="select"]')) {
      const id = Number(input.closest('[data-project-id]').dataset.projectId);
      input.checked = checked.has(id);
      input.closest('[data-project-id]').classList.toggle('project-selected', input.checked);
    }
    for (const control of board.querySelectorAll('[data-action="select-all"]')) {
      const group = selectionGroup(control);
      const count = group.filter(project => checked.has(project.id)).length;
      control.checked = group.length > 0 && count === group.length;
      control.indeterminate = count > 0 && !control.checked;
    }
  }

  function selectionGroup(control) {
    const key = control.dataset.selectStage;
    return key ? visible.filter(project => stage(project) === key) : visible;
  }

  function render() {
    byId('projectCustomDates').hidden = byId('filtroPeriodo').value !== 'personalizado';
    for (const button of document.querySelectorAll('[data-project-scope], [data-project-view]')) {
      button.setAttribute('aria-pressed', String(button.dataset.projectScope === scope || button.dataset.projectView === view));
    }
    byId('resetProjectFilters').hidden = ![...filters.elements].some(input =>
      input.id !== 'filtroOrdenacao' && input.value && !input.closest('[hidden]'));
    if (!loaded) return;
    visible = visibleProjects();
    const ids = new Set(visible.map(project => project.id));
    for (const id of checked) if (!ids.has(id)) checked.delete(id);
    status.textContent = `${visible.length} ${visible.length === 1 ? 'projeto' : 'projetos'}`;
    if (!visible.length) {
      board.innerHTML = `<div class="project-empty"><p>${byId('resetProjectFilters').hidden ?
        ({ ativo: 'Nenhum projeto ativo.', arquivado: 'Nenhum projeto arquivado.', lixeira: 'A lixeira está vazia.' })[scope] :
        'Nenhum projeto corresponde aos filtros.'}</p></div>`;
    } else if (view === 'lista') {
      board.innerHTML = renderList();
    } else {
      const columns = Object.entries(stages).filter(([key]) => !stageFilter.value || stageFilter.value === key);
      board.innerHTML = `<div class="project-board-toolbar"><label><input type="checkbox" data-action="select-all"> Selecionar visíveis</label></div>
        <div class="kanban-columns-grid projects-board ${columns.length === 1 ? 'projects-one-stage' : ''}" tabindex="0" aria-label="Quadro por etapa">
          ${columns.map(([key, label]) => {
            const cards = visible.filter(project => stage(project) === key);
            return `<section class="project-column" data-drop-stage="${key}" aria-label="${label}">
              <div class="project-column-title">
                <h2 class="project-stage-label" data-stage="${key}">${label}</h2>
                <div class="project-column-controls">
                  <span>${cards.length}</span>
                  ${cards.length ? `<input type="checkbox" data-action="select-all" data-select-stage="${key}" aria-label="Selecionar projetos da etapa ${label}">` : ''}
                </div>
              </div>
              ${cards.length ? cards.map(renderCard).join('') : '<p class="project-lane-empty">Nenhum projeto</p>'}
            </section>`;
          }).join('')}
        </div>`;
    }
    updateSelection();
  }

  window.carregarProjetosGlobal = async function({ reset = false } = {}) {
    const sequence = ++requestCount;
    if (reset) {
      scope = 'ativo';
      filters.reset();
      checked.clear();
    }
    board.setAttribute('aria-busy', 'true');
    byId('projectRetry').hidden = true;
    try {
      const rows = await studioRequest('/api/projetos');
      if (sequence !== requestCount) return;
      const grouped = new Map();
      for (const row of rows) {
        if (!grouped.has(row.id)) grouped.set(row.id, { ...row, galleries: [], lastSubmission: 0 });
        const entry = grouped.get(row.id);
        if (row.galeria_id) entry.galleries.push(row);
        entry.lastSubmission = Math.max(entry.lastSubmission, Date.parse(row.envio_selecao_em) || 0);
      }
      projects = Array.from(grouped.values());
      loaded = true;
      refreshOptions();
      render();
    } catch (error) {
      if (sequence === requestCount) {
        status.textContent = error.message;
        byId('projectRetry').hidden = false;
      }
    } finally {
      if (sequence === requestCount) board.setAttribute('aria-busy', 'false');
    }
  };

  async function apply(ids, fields, message) {
    if (busy || !ids.length) return;
    busy = true;
    try {
      await studioRequest('/api/projetos/lote', studioJson('PUT', { ids, ...fields }));
      for (const project of projects) if (ids.includes(project.id)) Object.assign(project, fields);
      checked.clear();
      refreshOptions();
      render();
      showToast(message);
    } catch (error) {
      render();
      showToast(error.message, 'error');
    } finally {
      busy = false;
    }
  }

  function openActions(project) {
    byId('projectDialogTitle').textContent = title(project);
    const inTrash = scope === 'lixeira';
    byId('projectActionContent').innerHTML = `
      ${!inTrash ? project.galleries.map(gallery => `<section class="project-menu-group">
        <h3>${escapeHtml(gallery.nome_projeto || title(project))}</h3>
        <div class="project-menu-actions">
          <a class="studio-btn" href="${projectLink(gallery)}">Configurar galeria</a>
          <a class="studio-btn" href="/escolha-fotos.html?id=${gallery.galeria_id}&previa=true" target="_blank" rel="noopener">Prévia da seleção</a>
          <a class="studio-btn" href="/entrega.html?id=${gallery.galeria_id}" target="_blank" rel="noopener">Ver entrega</a>
          <button class="studio-btn" type="button" data-gallery="${gallery.galeria_id}" data-menu="drive">Link do Drive e mensagem</button>
          <button class="studio-btn" type="button" data-gallery="${gallery.galeria_id}" data-menu="lock">${gallery.selecao_bloqueada || gallery.status_galeria === 'Seleção enviada' ? 'Reabrir seleção' : 'Bloquear seleção'}</button>
          <button class="studio-btn" type="button" data-gallery="${gallery.galeria_id}" data-menu="status">Status da galeria</button>
        </div>
      </section>`).join('') : ''}
      <div class="project-menu-bottom">
        ${scope === 'ativo' ? `<label>Etapa <select data-menu="stage">${options(stage(project), 'Mover para…')}</select></label>` : ''}
        <button class="studio-btn" type="button" data-menu="archive">${scope === 'ativo' ? 'Arquivar' : 'Restaurar'}</button>
        <button class="studio-btn work-danger" type="button" data-menu="${inTrash ? 'delete' : 'trash'}">${inTrash ? 'Excluir definitivamente' : 'Mover para a lixeira'}</button>
      </div>`;
    dialog.dataset.projectId = project.id;
    dialog.showModal();
  }

  dialog.addEventListener('click', async event => {
    const button = event.target.closest('button[data-menu]');
    if (!button || busy) return;
    const project = projects.find(item => item.id === Number(dialog.dataset.projectId));
    if (!project) return;
    const action = button.dataset.menu;
    const gallery = project.galleries.find(item => item.galeria_id === Number(button.dataset.gallery));
    if (action === 'delete' && !confirm(`Excluir definitivamente “${title(project)}” e suas galerias?`)) return;
    dialog.close();
    if (gallery) {
      const locked = gallery.selecao_bloqueada || gallery.status_galeria === 'Seleção enviada';
      if (action === 'lock') window.alternarBloqueioGaleria(gallery.galeria_id, locked ? 0 : 1);
      if (action === 'drive') window.abrirModalLinkDrive(gallery.galeria_id, project.nome_cliente, project.tipo_ensaio, gallery.link_drive, gallery.mensagem_acesso);
      if (action === 'status') window.abrirModalStatusGaleria(gallery.galeria_id, project.nome_cliente, gallery.status_galeria, gallery.selecao_bloqueada);
    } else if (action === 'archive') {
      const archived = scope === 'ativo';
      await apply([project.id], { visibilidade: archived ? 'arquivado' : 'ativo' }, archived ? 'Projeto arquivado.' : 'Projeto restaurado.');
    } else if (action === 'trash') {
      await apply([project.id], { visibilidade: 'lixeira' }, 'Projeto movido para a lixeira.');
    } else if (action === 'delete') {
      busy = true;
      try {
        await studioRequest(`/api/projetos/${project.id}`, { method: 'DELETE' });
        await window.carregarProjetosGlobal();
        showToast('Projeto excluído.');
      } catch (error) {
        showToast(error.message, 'error');
      } finally {
        busy = false;
      }
    }
  });

  dialog.addEventListener('change', event => {
    if (event.target.dataset.menu !== 'stage' || !event.target.value || busy) return;
    dialog.close();
    apply([Number(dialog.dataset.projectId)], { status: event.target.value }, `Projeto movido para ${stages[event.target.value]}.`);
  });

  board.addEventListener('change', event => {
    const action = event.target.dataset.action;
    if (action === 'select-all') {
      for (const project of selectionGroup(event.target)) {
        if (event.target.checked) checked.add(project.id);
        else checked.delete(project.id);
      }
    } else if (action === 'select') {
      const id = Number(event.target.closest('[data-project-id]').dataset.projectId);
      if (event.target.checked) checked.add(id);
      else checked.delete(id);
    }
    updateSelection();
  });

  board.addEventListener('click', event => {
    const button = event.target.closest('[data-action="open"]');
    if (!button) return;
    const project = projects.find(item => item.id === Number(button.closest('[data-project-id]').dataset.projectId));
    if (project) openActions(project);
  });

  function clearDrag() {
    dragged = null;
    for (const element of board.querySelectorAll('.project-drop-target, .project-dragging')) {
      element.classList.remove('project-drop-target', 'project-dragging');
    }
  }
  board.addEventListener('dragstart', event => {
    const card = event.target.closest('.project-card');
    if (!card || !card.draggable || event.target !== card || busy) return;
    dragged = projects.find(item => item.id === Number(card.dataset.projectId));
    if (!dragged) return;
    event.dataTransfer.setData('text/plain', String(dragged.id));
    event.dataTransfer.effectAllowed = 'move';
    card.classList.add('project-dragging');
  });
  board.addEventListener('dragover', event => {
    const column = event.target.closest('[data-drop-stage]');
    if (!dragged || !column) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    for (const target of board.querySelectorAll('.project-drop-target')) target.classList.remove('project-drop-target');
    column.classList.add('project-drop-target');
  });
  board.addEventListener('dragleave', event => {
    const column = event.target.closest('[data-drop-stage]');
    if (column && !column.contains(event.relatedTarget)) column.classList.remove('project-drop-target');
  });
  board.addEventListener('drop', event => {
    const destination = event.target.closest('[data-drop-stage]')?.dataset.dropStage;
    if (!dragged || !destination) return;
    event.preventDefault();
    const project = dragged;
    clearDrag();
    if (stage(project) !== destination) apply([project.id], { status: destination }, `Projeto movido para ${stages[destination]}.`);
  });
  board.addEventListener('dragend', clearDrag);

  for (const button of document.querySelectorAll('[data-project-scope]')) {
    button.onclick = () => {
      scope = button.dataset.projectScope;
      checked.clear();
      refreshOptions();
      render();
    };
  }
  for (const button of document.querySelectorAll('[data-project-view]')) {
    button.onclick = () => {
      view = button.dataset.projectView;
      localStorage.setItem('studio-project-view', view);
      render();
    };
  }
  filters.onsubmit = event => event.preventDefault();
  filters.oninput = render;
  byId('resetProjectFilters').onclick = () => {
    filters.reset();
    render();
  };
  byId('projectRetry').onclick = () => window.carregarProjetosGlobal();
  byId('projectClearSelection').onclick = () => {
    checked.clear();
    updateSelection();
  };
  batchStage.innerHTML = options('', 'Mover para…');
  batchStage.onchange = () => {
    if (!batchStage.value) return;
    apply([...checked], { status: batchStage.value }, 'Etapa dos projetos atualizada.');
    batchStage.value = '';
  };
  batchArchive.onclick = () => {
    const archived = scope === 'ativo';
    apply([...checked], { visibilidade: archived ? 'arquivado' : 'ativo' }, archived ? 'Projetos arquivados.' : 'Projetos restaurados.');
  };
  batchTrash.onclick = () => apply([...checked], { visibilidade: 'lixeira' }, 'Projetos movidos para a lixeira.');
  byId('btnNovoProjeto').onclick = () => window.abrirModalNovoProjeto();
  const initialStage = location.hash.slice(1);
  if (initialStage === 'prova') stageFilter.value = 'entrega';
  else if (Object.hasOwn(stages, initialStage)) stageFilter.value = initialStage;
  render();
  window.carregarProjetosGlobal();
  if (new URLSearchParams(location.search).has('novo')) window.abrirModalNovoProjeto();
});
