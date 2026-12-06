const { createHash, createHmac } = require('node:crypto');

const visible = `FROM venda_eventos e JOIN galerias g ON g.id=e.id
  LEFT JOIN projetos p ON p.id=g.projeto_id
  WHERE e.publicado=1 AND COALESCE(p.visibilidade,'ativo')='ativo'`;
const query = (sql, ...params) => ({ sql, params });
const digest = value => createHash('sha256').update(JSON.stringify(value)).digest('hex');
const fail = (status, message) => { throw Object.assign(new Error(message), { status }); };
const validId = value => Number.isSafeInteger(value) && value > 0 && value <= 2147483647;
const key = () => process.env.SUPABASE_KEY || process.env.SUPABASE_SERVICE_ROLE_KEY;
const origin = () => (process.env.SUPABASE_URL || process.env.NEXT_PUBLIC_SUPABASE_URL || '').replace(/\/$/, '');

async function supabase(path, body) {
  const headers = { apikey: key(), 'Content-Type': 'application/json' };
  if (key().startsWith('eyJ')) headers.Authorization = 'Bearer ' + key();
  const res = await fetch(origin() + path, {
    method: 'POST', headers, body: JSON.stringify(body), signal: AbortSignal.timeout(15000)
  });
  if (!res.ok) {
    const details = await res.json().catch(() => ({}));
    if (['23505', '40001', '23503'].includes(details.code)) fail(409, 'Os dados mudaram. Revise o pedido.');
    fail(503, 'A loja está temporariamente indisponível.');
  }
  return res.json();
}

function literal(value) {
  if (Number.isSafeInteger(value)) return String(value);
  if (typeof value !== 'string' || value.includes('\0')) throw new Error('Parâmetro inválido');
  return "E'" + value.replaceAll('\\', '\\\\').replaceAll("'", "''") + "'";
}

async function batch(ops, local) {
  if (!local) {
    if (!origin() || !key()) fail(503, 'Configure o Supabase no servidor.');
    const payload = ops.map(({sql, params, fingerprint}) => {
      let i = 0;
      const rendered = sql.replace(/\?/g, () => literal(params[i++]));
      if (i !== params.length) throw new Error('Parâmetros incompatíveis');
      return {sql: rendered, read: sql.startsWith('SELECT'), fingerprint};
    });
    return supabase('/rest/v1/rpc/studio_db', {operations: payload});
  }
  const { DatabaseSync } = require('node:sqlite');
  const db = new DatabaseSync(local);
  try {
    db.exec('PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000');
    db.exec(ops.some(op => !op.sql.startsWith('SELECT')) ? 'BEGIN IMMEDIATE' : 'BEGIN');
    const results = ops.map(({sql, params, fingerprint}) => {
      const stmt = db.prepare(sql);
      if (!sql.startsWith('SELECT')) {
        stmt.run(...params);
        return {};
      }
      const rows = stmt.all(...params);
      const hash = digest(rows);
      if (fingerprint !== undefined && fingerprint !== hash) fail(409, 'Os dados mudaram. Revise o pedido.');
      return {rows, fingerprint: hash};
    });
    db.exec('COMMIT');
    return results;
  } catch (error) {
    if (error.errcode === 1555 || error.errcode === 2067) fail(409, 'Este pedido já foi recebido. Confirme novamente para ver o recibo.');
    throw error;
  } finally {
    db.close();
  }
}

async function catalog(params, local) {
  if (!params.has('evento')) {
    const [events] = await batch([query('SELECT g.id,g.nome,g.data_trabalho ' + visible + ' ORDER BY g.id DESC')], local);
    return {eventos: events.rows};
  }
  const id = Number(params.get('evento'));
  const person = Number(params.get('pessoa') || 0);
  const after = Number(params.get('apos') || 0);
  if (!validId(id) || (person !== 0 && !validId(person)) || (after !== 0 && !validId(after))) fail(400, 'Filtro inválido.');
  const photos = query(`SELECT f.id,f.numero FROM venda_previas v JOIN fotos f ON f.id=v.id
    WHERE v.evento_id=? AND v.estado='pronta' AND f.id>? ` +
    (person ? 'AND EXISTS (SELECT 1 FROM venda_grupos a WHERE a.foto_id=f.id AND a.pessoa_id=?) ' : '') +
    'ORDER BY f.id LIMIT 25', id, after, ...(person ? [person] : []));
  const [event, groups, products, page] = await batch([
    query('SELECT g.id,g.nome,g.data_trabalho ' + visible + ' AND g.id=?', id),
    query(`SELECT s.id,s.nome,COUNT(*) AS quantidade FROM venda_pessoas s JOIN venda_grupos a ON a.pessoa_id=s.id
      WHERE s.evento_id=? GROUP BY s.id,s.nome ORDER BY s.id`, id),
    query('SELECT id,nome,centavos FROM venda_opcoes WHERE evento_id=? ORDER BY id', id), photos
  ], local);
  if (!event.rows.length) fail(404, 'Este evento está indisponível.');
  const fotos = page.rows.slice(0, 24);
  if (fotos.length && !local) {
    const paths = fotos.map(f => `vitrine/${id}/${f.id}.jpg`);
    const bucket = encodeURIComponent(process.env.SUPABASE_PRIVATE_BUCKET || 'casadafoto-galerias');
    const links = await supabase('/storage/v1/object/sign/' + bucket, {paths, expiresIn: 3600});
    const byPath = new Map(links.map(item => [item.path, item.signedURL]));
    fotos.forEach((f, i) => {
      const url = byPath.get(paths[i]);
      if (!url) fail(503, 'Uma prévia está temporariamente indisponível.');
      f.previa = origin() + '/storage/v1' + url;
    });
  } else {
    fotos.forEach(f => { f.previa = `/api/vitrine-previa/${id}/${f.id}`; });
  }
  return {evento: event.rows[0], pessoas: groups.rows, opcoes: products.rows, fotos,
    proxima: page.rows.length > fotos.length ? fotos.at(-1).id : null};
}

async function checkout(data, ip, local) {
  const {evento, chave, itens} = data;
  const nome = typeof data.nome === 'string' && data.nome.trim();
  const email = typeof data.email === 'string' && data.email.trim().toLowerCase();
  if (!validId(evento) || typeof chave !== 'string' || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(chave) ||
      !nome || nome.length > 120 || !email || email.length > 254 || !/^\S+@\S+\.\S+$/.test(email) ||
      /[\u0000-\u001f]/.test(nome + email)) fail(400, 'Confira o evento, o nome e o e-mail.');
  if (!Array.isArray(itens) || !itens.length || itens.length > 150 ||
      itens.some(i => !i || !validId(i.foto) || !validId(i.opcao) || !validId(i.centavos)) ||
      new Set(itens.map(i => i.foto)).size !== itens.length) fail(400, 'Selecione de 1 a 150 fotos diferentes.');
  const sorted = itens.map(({foto, opcao, centavos}) => [foto, opcao, centavos]).sort((a,b) => a[0]-b[0]);
  const signature = digest([evento,nome,email,sorted]);
  const existing = query('SELECT assinatura,total FROM venda_pedidos WHERE id=?', chave);
  const [previous] = await batch([existing], local);
  if (previous.rows.length) {
    if (previous.rows[0].assinatura !== signature) fail(409, 'Este número já pertence a outro pedido.');
    return {pedido: chave, total: previous.rows[0].total};
  }
  if (!process.env.SECRET_KEY) fail(503, 'Configure a chave de sessão do estúdio.');
  const source = createHmac('sha256', process.env.SECRET_KEY).update(ip).digest('hex');
  const now = Math.floor(Date.now() / 1000);
  const checks = [
    query('SELECT g.nome ' + visible + ' AND g.id=?', evento),
    query('SELECT id,nome,centavos FROM venda_opcoes WHERE evento_id=? ORDER BY id', evento),
    query(`SELECT f.id,COALESCE(NULLIF(f.nome_arquivo,''),f.titulo,f.numero) AS nome FROM fotos f
      JOIN venda_previas v ON v.id=f.id WHERE v.evento_id=? AND v.estado='pronta'
      AND f.id IN (${sorted.map(() => '?').join(',')}) ORDER BY f.id`, evento, ...sorted.map(i => i[0])),
    query('SELECT COUNT(*) AS n FROM venda_pedidos WHERE origem=? AND criado>=?', source, now-300)
  ];
  const reads = await batch(checks, local);
  const [event, options, photos, recent] = reads.map(r => r.rows);
  if (!event.length) fail(404, 'Este evento está indisponível.');
  if (recent[0].n >= 8) fail(429, 'Aguarde alguns minutos antes de enviar outro pedido.');
  if (photos.length !== sorted.length) fail(409, 'Uma foto já não está disponível.');
  const lines = sorted.map(([foto, opcao, centavos], i) => {
    const product = options.find(o => o.id === opcao);
    if (!product || product.centavos !== centavos) fail(409, 'Uma opção mudou. Atualize a galeria para revisar os preços.');
    return [chave, foto, photos[i].nome, product.nome, product.centavos];
  });
  const total = lines.reduce((sum, line) => sum + line[4], 0);
  await batch([
    ...checks.map((op, i) => ({...op, fingerprint: reads[i].fingerprint})),
    query('INSERT INTO venda_pedidos (id,evento_id,evento_nome,nome,email,total,assinatura,origem,criado) VALUES (?,?,?,?,?,?,?,?,?)',
      chave, evento, event[0].nome, nome, email, total, signature, source, now),
    query('INSERT INTO venda_itens (pedido_id,foto_id,arquivo_nome,produto,centavos) VALUES ' +
      lines.map(() => '(?,?,?,?,?)').join(','), ...lines.flat())
  ], local);
  return {pedido: chave, total};
}

async function dispatch({method, search, body, ip}, local) {
  try {
    if (method === 'GET') return [200, {ok: true, ...await catalog(new URLSearchParams(search), local)}];
    if (method === 'POST') return [200, {ok: true, ...await checkout(body || {}, ip, local)}];
    fail(405, 'Método não permitido.');
  } catch (e) {
    return [e.status || 503, {ok: false, error: e.status ? e.message : 'A loja está temporariamente indisponível.'}];
  }
}

module.exports = async (req, res) => {
  res.setHeader('Cache-Control', 'private, no-store');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  if (req.method === 'POST' && !/^application\/json\b/i.test(req.headers['content-type'] || ''))
    return res.status(415).json({ok:false, error:'Envie o pedido em JSON.'});
  if (req.method === 'POST' && req.headers.origin && req.headers.origin !== 'https://' + req.headers.host)
    return res.status(403).json({ok:false, error:'Origem não permitida.'});
  if (Number(req.headers['content-length']) > 65536) return res.status(413).json({ok:false, error:'Pedido muito grande.'});
  const [status, result] = await dispatch({method:req.method, search:new URL(req.url,'https://local').search,
    body:req.body, ip:String(req.headers['x-vercel-forwarded-for'] || req.socket.remoteAddress || '').split(',')[0].trim()});
  return res.status(status).json(result);
};

if (require.main === module && process.argv[2] === '--local') {
  (async () => {
    const chunks = [];
    for await (const chunk of process.stdin) chunks.push(chunk);
    const input = JSON.parse(Buffer.concat(chunks).toString());
    process.stdout.write(JSON.stringify(await dispatch(input, key() && origin() ? null : process.env.DB_FILE)));
  })().catch(() => { process.exitCode = 1; });
}
