BEGIN;
-- schema:begin
CREATE UNIQUE INDEX IF NOT EXISTS fotos_evento_id ON fotos(galeria_id, id);
CREATE TABLE IF NOT EXISTS venda_eventos (
    id INTEGER PRIMARY KEY REFERENCES galerias(id) ON DELETE CASCADE,
    publicado INTEGER NOT NULL DEFAULT 0 CHECK (publicado IN (0,1)),
    processar INTEGER NOT NULL DEFAULT 0 CHECK (processar IN (0,1))
);
CREATE TABLE IF NOT EXISTS venda_pessoas (
    id SERIAL PRIMARY KEY,
    evento_id INTEGER NOT NULL REFERENCES venda_eventos(id) ON DELETE CASCADE,
    nome TEXT NOT NULL,
    embedding TEXT,
    UNIQUE(evento_id, id)
);
CREATE TABLE IF NOT EXISTS venda_previas (
    id INTEGER PRIMARY KEY,
    evento_id INTEGER NOT NULL REFERENCES venda_eventos(id) ON DELETE CASCADE,
    estado TEXT NOT NULL CHECK (estado IN ('pronta','erro')),
    FOREIGN KEY(evento_id, id) REFERENCES fotos(galeria_id, id) ON DELETE CASCADE,
    UNIQUE(evento_id, id)
);
CREATE TABLE IF NOT EXISTS venda_grupos (
    id SERIAL PRIMARY KEY,
    evento_id INTEGER NOT NULL,
    foto_id INTEGER NOT NULL,
    pessoa_id INTEGER NOT NULL,
    FOREIGN KEY(evento_id, foto_id) REFERENCES venda_previas(evento_id, id) ON DELETE CASCADE,
    FOREIGN KEY(evento_id, pessoa_id) REFERENCES venda_pessoas(evento_id, id) ON DELETE CASCADE,
    UNIQUE(foto_id, pessoa_id)
);
CREATE INDEX IF NOT EXISTS venda_grupos_pessoa ON venda_grupos(pessoa_id, foto_id);
CREATE TABLE IF NOT EXISTS venda_opcoes (
    id SERIAL PRIMARY KEY,
    evento_id INTEGER NOT NULL REFERENCES venda_eventos(id) ON DELETE CASCADE,
    nome TEXT NOT NULL,
    centavos INTEGER NOT NULL CHECK (centavos BETWEEN 1 AND 10000000)
);
CREATE INDEX IF NOT EXISTS venda_opcoes_evento ON venda_opcoes(evento_id);
CREATE TABLE IF NOT EXISTS venda_pedidos (
    id TEXT PRIMARY KEY,
    evento_id INTEGER REFERENCES galerias(id) ON DELETE SET NULL,
    evento_nome TEXT NOT NULL,
    nome TEXT NOT NULL,
    email TEXT NOT NULL,
    total INTEGER NOT NULL,
    assinatura TEXT NOT NULL,
    origem TEXT NOT NULL,
    criado INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS venda_pedidos_evento ON venda_pedidos(evento_id, criado);
CREATE INDEX IF NOT EXISTS venda_pedidos_origem ON venda_pedidos(origem, criado);
CREATE TABLE IF NOT EXISTS venda_itens (
    id SERIAL PRIMARY KEY,
    pedido_id TEXT NOT NULL REFERENCES venda_pedidos(id) ON DELETE CASCADE,
    foto_id INTEGER NOT NULL,
    arquivo_nome TEXT NOT NULL,
    produto TEXT NOT NULL,
    centavos INTEGER NOT NULL,
    UNIQUE(pedido_id, foto_id)
);
-- schema:end
DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['venda_eventos','venda_pessoas','venda_previas','venda_grupos','venda_opcoes','venda_pedidos','venda_itens'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, anon, authenticated', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON public.%I TO service_role', t);
    END LOOP;
END $$;
GRANT USAGE, SELECT ON SEQUENCE venda_pessoas_id_seq, venda_grupos_id_seq, venda_opcoes_id_seq, venda_itens_id_seq TO service_role;
NOTIFY pgrst, 'reload schema';
COMMIT;
