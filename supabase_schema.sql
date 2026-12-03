BEGIN;

CREATE TABLE IF NOT EXISTS usuarios (
    id SERIAL PRIMARY KEY,
    tipo VARCHAR(20) NOT NULL CHECK (tipo IN ('admin', 'fotografo', 'cliente')),
    nome VARCHAR(150) NOT NULL,
    email VARCHAR(255) UNIQUE,
    login VARCHAR(150) UNIQUE,
    telefone VARCHAR(50),
    senha_hash VARCHAR(255) NOT NULL,
    avatar TEXT,
    ativo SMALLINT DEFAULT 1,
    tentativas_login INTEGER DEFAULT 0,
    bloqueado_ate TIMESTAMP WITH TIME ZONE,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    ultimo_login TIMESTAMP WITH TIME ZONE
);

CREATE TABLE IF NOT EXISTS projetos (
    id SERIAL PRIMARY KEY,
    nome_cliente VARCHAR(150) NOT NULL,
    tipo_ensaio VARCHAR(100) NOT NULL,
    categoria_tag VARCHAR(100) NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'novos' CHECK (status IN ('novos', 'andamento', 'revisao', 'entrega', 'finalizados', 'prova')),
    sessoes INTEGER DEFAULT 1,
    prazo VARCHAR(50),
    avatar_img TEXT,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS galerias (
    id SERIAL PRIMARY KEY,
    projeto_id INTEGER REFERENCES projetos(id) ON DELETE SET NULL,
    nome VARCHAR(200) NOT NULL,
    categoria VARCHAR(100) DEFAULT '',
    data_trabalho VARCHAR(50) DEFAULT '',
    exibicao VARCHAR(100) DEFAULT 'Ultra HD - 4K (3840 pixels)',
    idioma VARCHAR(50) DEFAULT 'Português (Brasil)',
    mensagem_acesso TEXT,
    permitir_comentarios SMALLINT DEFAULT 1,
    permitir_compartilhar SMALLINT DEFAULT 0,
    prazo_selecao VARCHAR(50) DEFAULT '',
    horario_prazo VARCHAR(10) DEFAULT '23:59',
    limite_pacote INTEGER DEFAULT 10,
    valor_foto_extra NUMERIC(10,2) DEFAULT 25.00,
    permitir_extras SMALLINT DEFAULT 1,
    confirmar_extras SMALLINT DEFAULT 1,
    tipo_acesso VARCHAR(50) DEFAULT 'convite',
    senha_galeria VARCHAR(100) DEFAULT '',
    marca_dagua SMALLINT DEFAULT 1,
    bloquear_clique SMALLINT DEFAULT 1,
    permitir_download SMALLINT DEFAULT 0,
    quando_disponibilizar VARCHAR(150) DEFAULT 'Após revisão e aprovação do fotógrafo',
    fotos_liberadas VARCHAR(150) DEFAULT 'Somente seleção aprovada',
    formato_download VARCHAR(100) DEFAULT 'JPEG - qualidade máxima',
    perfil_cor VARCHAR(50) DEFAULT 'sRGB',
    resolucao_download VARCHAR(100) DEFAULT 'Alta resolução - tamanho original',
    versao_redes SMALLINT DEFAULT 1,
    agrupar_zip SMALLINT DEFAULT 1,
    prazo_download_dias INTEGER DEFAULT 30,
    download_liberado_em TEXT,
    avisar_expirar SMALLINT DEFAULT 1,
    organizacao_fotos VARCHAR(50) DEFAULT 'Grade regular',
    espacamento VARCHAR(50) DEFAULT 'Confortável',
    exibir_numero SMALLINT DEFAULT 1,
    mostrar_boas_vindas SMALLINT DEFAULT 1,
    foto_capa TEXT DEFAULT 'assets/logo/logo.png',
    estilo_capa VARCHAR(100) DEFAULT 'Foto e título lado a lado',
    enquadramento VARCHAR(100) DEFAULT 'Preservar imagem original',
    tema_visual VARCHAR(100) DEFAULT 'Casa da Foto - creme e bronze',
    tipografia VARCHAR(100) DEFAULT 'Inter - clara e acolhedora',
    link_drive TEXT DEFAULT '',
    status_galeria VARCHAR(100) DEFAULT 'Aguardando seleção',
    selecao_bloqueada SMALLINT DEFAULT 0,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS fotos (
    id SERIAL PRIMARY KEY,
    galeria_id INTEGER NOT NULL REFERENCES galerias(id) ON DELETE CASCADE,
    numero VARCHAR(50) NOT NULL,
    titulo VARCHAR(150),
    arquivo TEXT NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'nao_selecionada' CHECK (status IN ('pacote', 'extra', 'nao_selecionada')),
    ordem INTEGER DEFAULT 0,
    comentarios_count INTEGER DEFAULT 0,
    favoritada SMALLINT NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS destinatarios (
    id SERIAL PRIMARY KEY,
    galeria_id INTEGER NOT NULL REFERENCES galerias(id) ON DELETE CASCADE,
    nome VARCHAR(150) NOT NULL,
    email VARCHAR(255) NOT NULL,
    cliente_id INTEGER REFERENCES usuarios(id) ON DELETE CASCADE,
    permissao VARCHAR(100) DEFAULT 'Apenas visualizar',
    principal SMALLINT DEFAULT 0,
    status_convite VARCHAR(100) DEFAULT 'Convite preparado',
    data_convite VARCHAR(50),
    ultimo_acesso VARCHAR(100) DEFAULT 'Aguardando acesso',
    total_acessos INTEGER DEFAULT 0,
    fotos_pacote_count INTEGER DEFAULT 0,
    fotos_extras_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS atividades (
    id SERIAL PRIMARY KEY,
    galeria_id INTEGER NOT NULL REFERENCES galerias(id) ON DELETE CASCADE,
    data_hora VARCHAR(50) NOT NULL,
    autor_tipo VARCHAR(50) NOT NULL,
    titulo VARCHAR(150) NOT NULL,
    descricao TEXT,
    dispositivo VARCHAR(50) DEFAULT 'Computador',
    tipo_badge VARCHAR(50) DEFAULT 'Fotógrafo',
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS contatos (
    id SERIAL PRIMARY KEY,
    nome VARCHAR(150) NOT NULL,
    email VARCHAR(255),
    telefone VARCHAR(50),
    tipo_ensaio VARCHAR(100),
    mensagem TEXT NOT NULL,
    lido SMALLINT DEFAULT 0,
    data_envio TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS site_categorias (
    id SERIAL PRIMARY KEY,
    nome VARCHAR(100) NOT NULL UNIQUE,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS site_fotos (
    id SERIAL PRIMARY KEY,
    titulo VARCHAR(150) NOT NULL,
    categoria_nome VARCHAR(100) NOT NULL,
    arquivo TEXT NOT NULL,
    descricao TEXT,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS site_pacotes (
    id SERIAL PRIMARY KEY,
    titulo VARCHAR(150) NOT NULL,
    descricao TEXT,
    imagem TEXT,
    valor VARCHAR(100) DEFAULT 'Consultar valores',
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_log (
    id SERIAL PRIMARY KEY,
    ip VARCHAR(45),
    rota VARCHAR(255),
    metodo VARCHAR(10),
    usuario_id INTEGER,
    acao VARCHAR(100),
    detalhe TEXT,
    status INTEGER,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS site_textos (
    chave VARCHAR(100) PRIMARY KEY,
    valor TEXT NOT NULL,
    descricao TEXT
);

CREATE TABLE IF NOT EXISTS categorias (
    id SERIAL PRIMARY KEY,
    nome VARCHAR(100) UNIQUE NOT NULL,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS error_log (
    id SERIAL PRIMARY KEY,
    origem VARCHAR(20) DEFAULT 'frontend',
    mensagem TEXT NOT NULL,
    detalhe TEXT,
    rota VARCHAR(255),
    ip VARCHAR(50),
    user_agent VARCHAR(255),
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_usuarios_login ON usuarios(login);
CREATE INDEX IF NOT EXISTS idx_usuarios_email ON usuarios(email);
CREATE INDEX IF NOT EXISTS idx_projetos_status ON projetos(status);
CREATE INDEX IF NOT EXISTS idx_galerias_projeto ON galerias(projeto_id);
CREATE INDEX IF NOT EXISTS idx_fotos_galeria ON fotos(galeria_id);
CREATE INDEX IF NOT EXISTS idx_destinatarios_galeria ON destinatarios(galeria_id);
CREATE INDEX IF NOT EXISTS idx_atividades_galeria ON atividades(galeria_id);
CREATE INDEX IF NOT EXISTS idx_site_fotos_cat ON site_fotos(categoria_nome);
CREATE INDEX IF NOT EXISTS idx_audit_ip ON audit_log(ip);
CREATE INDEX IF NOT EXISTS idx_error_log_criado ON error_log(criado_em);

ALTER TABLE projetos ADD COLUMN IF NOT EXISTS visibilidade TEXT NOT NULL DEFAULT 'ativo'
    CHECK (visibilidade IN ('ativo', 'arquivado', 'lixeira'));

ALTER TABLE galerias ADD COLUMN IF NOT EXISTS modo_selecao TEXT NOT NULL DEFAULT 'pacote';
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS minimo_pacote INTEGER NOT NULL DEFAULT 0;
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS cor_destaque TEXT NOT NULL DEFAULT '#74442f';
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS proporcao_fotos TEXT NOT NULL DEFAULT '4:3';
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS pedido_extras_centavos BIGINT;
ALTER TABLE fotos ADD COLUMN IF NOT EXISTS nome_arquivo TEXT;

CREATE TABLE IF NOT EXISTS foto_comentarios (
    id SERIAL PRIMARY KEY,
    foto_id INTEGER NOT NULL REFERENCES fotos(id) ON DELETE CASCADE,
    autor TEXT NOT NULL,
    texto TEXT NOT NULL,
    criado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_foto_comentarios_foto ON foto_comentarios(foto_id, id);

CREATE TABLE IF NOT EXISTS galeria_presets (
    id SERIAL PRIMARY KEY,
    nome TEXT UNIQUE NOT NULL,
    configuracao TEXT NOT NULL
);

ALTER TABLE foto_comentarios ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE foto_comentarios FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE foto_comentarios TO service_role;
GRANT USAGE, SELECT ON SEQUENCE foto_comentarios_id_seq TO service_role;

ALTER TABLE galeria_presets ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE galeria_presets FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE galeria_presets TO service_role;
GRANT USAGE, SELECT ON SEQUENCE galeria_presets_id_seq TO service_role;

ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS telefone VARCHAR(50);
ALTER TABLE usuarios ALTER COLUMN login TYPE VARCHAR(150);
ALTER TABLE destinatarios ADD COLUMN IF NOT EXISTS cliente_id INTEGER REFERENCES usuarios(id) ON DELETE CASCADE;
ALTER TABLE fotos ADD COLUMN IF NOT EXISTS favoritada SMALLINT NOT NULL DEFAULT 0;
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS status_galeria VARCHAR(100) DEFAULT 'Aguardando seleção';
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS selecao_bloqueada SMALLINT DEFAULT 0;
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS link_drive TEXT DEFAULT '';
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS mensagem_acesso TEXT DEFAULT '';
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS foto_capa TEXT DEFAULT 'assets/logo/logo.png';
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS limite_pacote INTEGER DEFAULT 10;
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS valor_foto_extra NUMERIC(10,2) DEFAULT 25.00;
ALTER TABLE galerias ADD COLUMN IF NOT EXISTS download_liberado_em TEXT;
ALTER TABLE galerias ALTER COLUMN senha_galeria SET DEFAULT '';
ALTER TABLE galerias ALTER COLUMN categoria SET DEFAULT '';
ALTER TABLE galerias ALTER COLUMN data_trabalho SET DEFAULT '';
ALTER TABLE galerias ALTER COLUMN prazo_selecao SET DEFAULT '';
ALTER TABLE galerias ALTER COLUMN foto_capa SET DEFAULT 'assets/logo/logo.png';
ALTER TABLE projetos ADD COLUMN IF NOT EXISTS avatar_img TEXT DEFAULT 'assets/logo/logo.png';
ALTER TABLE projetos ADD COLUMN IF NOT EXISTS categoria_tag VARCHAR(100) DEFAULT '';
ALTER TABLE projetos ADD COLUMN IF NOT EXISTS sessoes INTEGER DEFAULT 1;
ALTER TABLE projetos ADD COLUMN IF NOT EXISTS prazo VARCHAR(50) DEFAULT 'sem prazo';
ALTER TABLE error_log ALTER COLUMN mensagem TYPE TEXT;

WITH candidatos AS (
    SELECT d.id, u.id AS cliente_id,
           ROW_NUMBER() OVER (PARTITION BY d.galeria_id, u.id ORDER BY d.id) AS posicao,
           COUNT(*) OVER (PARTITION BY d.id) AS total_clientes
    FROM destinatarios d
    JOIN usuarios u ON u.tipo = 'cliente'
        AND (LOWER(u.email) = LOWER(d.email) OR LOWER(u.login) = LOWER(d.email))
    WHERE d.cliente_id IS NULL
        AND NOT EXISTS (
            SELECT 1 FROM destinatarios x WHERE x.galeria_id = d.galeria_id AND x.cliente_id = u.id
        )
)
UPDATE destinatarios AS d
SET cliente_id = c.cliente_id
FROM candidatos c
WHERE d.id = c.id AND c.posicao = 1 AND c.total_clientes = 1;

CREATE UNIQUE INDEX IF NOT EXISTS idx_destinatarios_cliente_galeria ON destinatarios(cliente_id, galeria_id);
CREATE INDEX IF NOT EXISTS idx_usuarios_telefone ON usuarios(telefone);

ALTER TABLE usuarios ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE usuarios FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE usuarios TO service_role;
GRANT USAGE, SELECT ON SEQUENCE usuarios_id_seq TO service_role;
ALTER TABLE projetos ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE projetos FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE projetos TO service_role;
GRANT USAGE, SELECT ON SEQUENCE projetos_id_seq TO service_role;
ALTER TABLE galerias ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE galerias FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE galerias TO service_role;
GRANT USAGE, SELECT ON SEQUENCE galerias_id_seq TO service_role;
ALTER TABLE fotos ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE fotos FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE fotos TO service_role;
GRANT USAGE, SELECT ON SEQUENCE fotos_id_seq TO service_role;
ALTER TABLE destinatarios ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE destinatarios FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE destinatarios TO service_role;
GRANT USAGE, SELECT ON SEQUENCE destinatarios_id_seq TO service_role;
ALTER TABLE atividades ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE atividades FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE atividades TO service_role;
GRANT USAGE, SELECT ON SEQUENCE atividades_id_seq TO service_role;
ALTER TABLE contatos ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE contatos FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE contatos TO service_role;
GRANT USAGE, SELECT ON SEQUENCE contatos_id_seq TO service_role;
ALTER TABLE site_categorias ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE site_categorias FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE site_categorias TO service_role;
GRANT USAGE, SELECT ON SEQUENCE site_categorias_id_seq TO service_role;
ALTER TABLE site_fotos ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE site_fotos FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE site_fotos TO service_role;
GRANT USAGE, SELECT ON SEQUENCE site_fotos_id_seq TO service_role;
ALTER TABLE site_pacotes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE site_pacotes FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE site_pacotes TO service_role;
GRANT USAGE, SELECT ON SEQUENCE site_pacotes_id_seq TO service_role;
ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE audit_log FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE audit_log TO service_role;
GRANT USAGE, SELECT ON SEQUENCE audit_log_id_seq TO service_role;
ALTER TABLE site_textos ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE site_textos FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE site_textos TO service_role;
ALTER TABLE categorias ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE categorias FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE categorias TO service_role;
GRANT USAGE, SELECT ON SEQUENCE categorias_id_seq TO service_role;
ALTER TABLE error_log ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE error_log FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE error_log TO service_role;
GRANT USAGE, SELECT ON SEQUENCE error_log_id_seq TO service_role;

DROP POLICY IF EXISTS "Permitir upload para backend serverless" ON storage.objects;

INSERT INTO storage.buckets (id, name, public)
VALUES ('casadafoto-uploads', 'casadafoto-uploads', true)
ON CONFLICT (id) DO NOTHING;

INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
VALUES ('casadafoto-galerias', 'casadafoto-galerias', false, 20971520,
        ARRAY['image/jpeg', 'image/png', 'image/webp', 'image/gif'])
ON CONFLICT (id) DO UPDATE SET public = false, file_size_limit = EXCLUDED.file_size_limit,
                              allowed_mime_types = EXCLUDED.allowed_mime_types;

CREATE OR REPLACE FUNCTION public.studio_db(operations jsonb, preview boolean DEFAULT false)
RETURNS json
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $studio$
DECLARE
    operation jsonb;
    statement text;
    item record;
    rows json[];
    row_count integer;
    fingerprint text;
    results json[] := '{}';
BEGIN
    IF current_user <> 'service_role' THEN
        RAISE insufficient_privilege;
    END IF;

    IF EXISTS (SELECT 1 FROM jsonb_array_elements(operations) op WHERE upper(op->>'sql') !~ '^SELECT[[:space:]]') THEN
        PERFORM pg_advisory_xact_lock(435611023);
    END IF;

    BEGIN
        FOR operation IN SELECT value FROM jsonb_array_elements(operations) LOOP
            statement := operation->>'sql';
            IF upper(statement) !~ '^(SELECT|INSERT|UPDATE|DELETE)[[:space:]]' THEN
                RAISE EXCEPTION 'Comando não permitido' USING ERRCODE = '22023';
            END IF;

            rows := '{}';
            IF (operation->>'read')::boolean THEN
                FOR item IN EXECUTE statement LOOP
                    rows := array_append(rows, row_to_json(item));
                END LOOP;
                row_count := cardinality(rows);
                fingerprint := md5(to_jsonb(rows)::text);
            ELSE
                EXECUTE statement;
                GET DIAGNOSTICS row_count = ROW_COUNT;
                fingerprint := null;
            END IF;

            IF (operation ? 'fingerprint' AND operation->>'fingerprint' IS DISTINCT FROM fingerprint)
                OR (operation ? 'count' AND (operation->>'count')::int IS DISTINCT FROM row_count) THEN
                RAISE EXCEPTION 'Dados alterados em outra operação' USING ERRCODE = '40001';
            END IF;

            results := array_append(results, json_build_object(
                'rows', CASE WHEN operation ? 'fingerprint' THEN '{}'::json[] ELSE rows END,
                'count', row_count, 'fingerprint', fingerprint
            ));
        END LOOP;

        IF preview THEN
            RAISE SQLSTATE 'P9211';
        END IF;
    EXCEPTION WHEN SQLSTATE 'P9211' THEN
        NULL;
    END;

    RETURN to_json(results);
END;
$studio$;

REVOKE ALL ON FUNCTION public.studio_db(jsonb, boolean) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.studio_db(jsonb, boolean) TO service_role;
NOTIFY pgrst, 'reload schema';

COMMIT;
