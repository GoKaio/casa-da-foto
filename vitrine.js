(() => {
  const brl = new Intl.NumberFormat('pt-BR', {style:'currency', currency:'BRL'});
  const money = cents => brl.format(cents / 100);
  const escape = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[ch]));
  const notices = '<div class="vf-notices"><p>Se gostou, não tire Print. comprar é mais bonito!</p><p>Usar imagens SEM AUTORIZAÇÃO você pode acabar pagando caro.</p></div>';

  async function api(params, body) {
    const response = await fetch('/api/vitrine?' + new URLSearchParams(params), body ? {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
    } : {});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Falha ao carregar o evento.');
    return data;
  }

  class CasaVitrine extends HTMLElement {
    connectedCallback() {
      if (this.initialized) return;
      this.initialized = true;
      this.event = this.getAttribute('evento') || new URLSearchParams(location.search).get('evento');
      this.classList.add('vf');
      this.innerHTML = `<header class="vf-heading"><p class="studio-eyebrow">Casa da Foto · Eventos</p>
        <h1>Fotografias de eventos</h1></header><p data-status role="status">Carregando…</p>
        <div data-filters class="vf-filters" role="group" aria-label="Filtrar por pessoa"></div>
        <div data-grid class="vf-grid"></div><button data-more hidden>Carregar mais fotos</button>
        <div class="vf-cart" hidden><span data-summary aria-live="polite"></span><button data-review>Revisar pedido</button></div>
        <dialog><button class="vf-close" aria-label="Fechar">Fechar</button><div data-dialog></div></dialog>`;
      this.grid = this.querySelector('[data-grid]');
      this.status = this.querySelector('[data-status]');
      this.dialog = this.querySelector('dialog');
      this.photos = new Map();
      this.cart = new Map();
      this.person = 0;
      this.serial = 0;
      this.addEventListener('click', e => this.click(e));
      this.addEventListener('submit', e => this.submit(e));
      this.addEventListener('contextmenu', e => { if (e.target.closest('.vf-image')) e.preventDefault(); });
      this.addEventListener('dragstart', e => { if (e.target.closest('.vf-image')) e.preventDefault(); });
      if (this.event) {
        this.storage = 'vitrine-pedido-' + this.event;
        try {
          const saved = JSON.parse(sessionStorage.getItem(this.storage));
          if (saved) {
            this.cart = new Map(saved.cart);
            this.key = saved.key;
          }
        } catch {}
      }
      this.load();
    }

    async load(append = false) {
      const serial = ++this.serial;
      const more = this.querySelector('[data-more]');
      more.disabled = true;
      this.status.textContent = 'Carregando…';
      try {
        if (!this.event) {
          const {eventos} = await api({});
          this.grid.innerHTML = eventos.map(e => `<a class="vf-event" href="/eventos.html?evento=${e.id}">
            <span>${escape(e.data_trabalho || 'Fotografias de evento')}</span><strong>${escape(e.nome)}</strong>Ver fotografias →</a>`).join('');
          this.status.textContent = eventos.length ? '' : 'Ainda não há eventos publicados.';
          return;
        }
        const result = await api({evento:this.event, pessoa:this.person, apos:append ? this.next : 0});
        if (serial !== this.serial) return;
        this.querySelector('h1').textContent = result.evento.nome;
        this.options = result.opcoes;
        if (!append) {
          this.photos.clear();
          this.grid.replaceChildren();
        }
        this.querySelector('[data-filters]').innerHTML = [{id:0,nome:'Todas as fotos'}, ...result.pessoas].map(p =>
          `<button data-person="${p.id}" aria-pressed="${p.id === this.person}">${escape(p.nome)}${p.quantidade ? ' · ' + p.quantidade : ''}</button>`).join('');
        for (const photo of result.fotos) {
          this.photos.set(photo.id, photo);
          this.grid.insertAdjacentHTML('beforeend', `<article class="vf-card" data-id="${photo.id}">
            <div class="vf-image"><button class="vf-preview" data-zoom aria-label="Ampliar ${escape(photo.numero)}">
              <img src="${escape(photo.previa)}" alt="${escape(photo.numero)}" loading="lazy" draggable="false"></button>
              <button class="vf-select" data-pick aria-label="Selecionar ${escape(photo.numero)}"></button></div>
            <div class="vf-card-info"><strong>${escape(photo.numero)}</strong><button data-options>Ver opções disponíveis</button></div>
            ${notices}</article>`);
        }
        this.next = result.proxima;
        more.hidden = !this.next;
        this.status.textContent = this.photos.size ? '' : 'Nenhuma foto disponível neste filtro.';
        this.refresh();
      } catch (error) {
        if (serial === this.serial) {
          this.status.textContent = error.message + ' ';
          const retry = document.createElement('button');
          retry.textContent = 'Tentar novamente';
          retry.onclick = () => this.load(append);
          this.status.append(retry);
        }
      } finally {
        if (serial === this.serial) more.disabled = false;
      }
    }

    persist() {
      try { sessionStorage.setItem(this.storage, JSON.stringify({cart:[...this.cart],key:this.key})); } catch {}
    }

    total() {
      return [...this.cart.values()].reduce((sum, item) => sum + item.centavos, 0);
    }

    refresh() {
      for (const card of this.grid.querySelectorAll('[data-id]')) {
        const selected = this.cart.has(Number(card.dataset.id));
        const btn = card.querySelector('[data-pick]');
        btn.textContent = selected ? '✓' : '+';
        btn.setAttribute('aria-pressed', String(selected));
      }
      this.querySelector('.vf-cart').hidden = false;
      this.querySelector('[data-review]').disabled = this.cart.size === 0;
      this.querySelector('[data-summary]').textContent = `${this.cart.size} ${this.cart.size === 1 ? 'foto adicionada' : 'fotos adicionadas'} — ${money(this.total())}`;
    }

    change(id, optionId) {
      if (optionId) {
        const option = this.options.find(o => o.id === optionId);
        if (!option) return;
        const numero = this.photos.get(id)?.numero || this.cart.get(id)?.numero;
        if (!this.cart.has(id) && this.cart.size >= 150) { this.status.textContent = 'Cada pedido aceita até 150 fotos.'; return; }
        this.cart.set(id, {numero, opcao:option.id, nome:option.nome, centavos:option.centavos});
      } else this.cart.delete(id);
      this.key = null;
      this.persist();
      this.refresh();
    }

    open(title, body) {
      this.dialog.setAttribute('aria-label', title);
      this.dialog.querySelector('[data-dialog]').innerHTML = '<h2>' + escape(title) + '</h2>' + body;
      if (!this.dialog.open) this.dialog.showModal();
    }

    review() {
      this.open('Revisar pedido', `<ul class="vf-lines">${[...this.cart].map(([id,i]) => `<li><span><strong>${escape(i.numero)}</strong>
        · ${escape(i.nome)} · ${money(i.centavos)}</span><button data-remove="${id}">Remover</button></li>`).join('')}</ul>
        <p><strong>Total · ${money(this.total())}</strong></p>
        <form><label>Nome<input name="nome" required maxlength="120" autocomplete="name"></label>
        <label>E-mail<input name="email" required maxlength="254" type="email" autocomplete="email"></label>
        <p>O estúdio receberá a seleção e combinará o pagamento e a entrega por e-mail.</p>
        <p data-result role="status"></p><button>Confirmar pedido</button></form>`);
    }

    click(e) {
      const btn = e.target.closest('button');
      if (!btn) return;
      const id = Number(btn.closest('[data-id]')?.dataset.id);
      if (btn.matches('.vf-close')) this.dialog.close();
      else if (btn.hasAttribute('data-person')) { this.person = Number(btn.dataset.person); this.load(); }
      else if (btn.hasAttribute('data-more')) this.load(true);
      else if (btn.hasAttribute('data-pick')) this.change(id, this.cart.has(id) ? null : this.options[0]?.id);
      else if (btn.hasAttribute('data-review')) this.review();
      else if (btn.hasAttribute('data-remove')) {
        this.change(Number(btn.dataset.remove), null);
        if (this.cart.size) this.review(); else this.dialog.close();
      } else if (btn.hasAttribute('data-zoom')) {
        const f = this.photos.get(id);
        this.open(f.numero, `<button data-magnify aria-pressed="false">Ampliar detalhe</button>
          <div class="vf-image vf-large" tabindex="0" aria-label="Prévia ampliada"><img draggable="false" src="${escape(f.previa)}" alt="${escape(f.numero)}"></div>${notices}`);
      } else if (btn.hasAttribute('data-magnify')) {
        const zoom = this.dialog.querySelector('.vf-large').classList.toggle('vf-magnified');
        btn.setAttribute('aria-pressed', String(zoom));
        btn.textContent = zoom ? 'Ajustar à tela' : 'Ampliar detalhe';
      } else if (btn.hasAttribute('data-options')) {
        this.open('Opções de ' + this.photos.get(id).numero, `<div class="vf-choices">${this.options.map(o =>
          `<button data-photo="${id}" data-option="${o.id}" aria-pressed="${this.cart.get(id)?.opcao === o.id}">
            <strong>${escape(o.nome)}</strong><span>${money(o.centavos)}</span></button>`).join('')}</div>`);
      } else if (btn.hasAttribute('data-option')) {
        this.change(Number(btn.dataset.photo), Number(btn.dataset.option));
        this.dialog.close();
      }
    }

    async submit(e) {
      e.preventDefault();
      const form = e.target;
      const button = form.querySelector('button');
      if (button.disabled) return;
      button.disabled = true;
      this.key ||= crypto.randomUUID();
      this.persist();
      try {
        const data = await api({}, {evento:Number(this.event), chave:this.key,
          ...Object.fromEntries(new FormData(form)), itens:[...this.cart].map(([foto,item]) => ({foto,opcao:item.opcao,centavos:item.centavos}))});
        this.cart.clear();
        this.key = null;
        this.persist();
        this.refresh();
        this.open('Pedido recebido', `<p>O estúdio recebeu a seleção de ${money(data.total)}.</p><p>Pedido <strong>${escape(data.pedido)}</strong></p>`);
      } catch (error) {
        form.querySelector('[data-result]').textContent = error.message;
        button.disabled = false;
      }
    }
  }
  customElements.define('casa-vitrine', CasaVitrine);
})();
