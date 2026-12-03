# Casa da Foto Studio

Sistema de estúdio com portfólio, gestão de clientes, seleção e entrega de fotos. O servidor Python usa Bottle e o front-end usa HTML, CSS e JavaScript.

## Desenvolvimento local

1. Instale o Python 3.9+ e execute `python -m pip install -r requirements.txt`.
2. Copie `.env.example` para `.env`. Configure `ADMIN_USER` e uma senha em `ADMIN_PASS` ou um hash bcrypt em `ADMIN_PASS_HASH`. Quando ambos estiverem definidos, o hash prevalece.
3. Execute `python server.py` e abra [o site local](http://127.0.0.1:8082/).

Com as variáveis do Supabase vazias, o SQLite cria o esquema na primeira execução. Use `DB_FILE` e `UPLOAD_DIR` para escolher os caminhos locais. Se o arquivo do banco estiver em um sistema somente leitura, o servidor usa uma cópia temporária. Alterações nessa cópia duram apenas enquanto ela estiver acessível.

Entre em `/admin-login.html` para cadastrar fotógrafos e clientes. Vincule clientes a novos ensaios pelo painel ou na aba Clientes de cada galeria. A conta do cliente mostra os ensaios vinculados em `/login-cliente.html`. Use `/acesso.html` com o código individual para compartilhar um único ensaio. O estúdio controla a liberação e o prazo de download na aba Download. O link do Drive pode apontar para os arquivos finais organizados pelo estúdio.

## Prova e entrega

- Na aba Seleção, escolha o modo livre ou configure o mínimo e a quantidade incluída. O sistema classifica as fotos acima do pacote como extras e registra o valor aprovado na revisão, quando exigida. O pedido aprovado é registrado para o estúdio tratar a cobrança.
- Na aba Design, salve e reutilize presets com as regras e a aparência da galeria. A aba Fotos mostra os comentários, e a aba Seleção exporta os nomes para busca e para arquivo TXT. Registros antigos sem o nome original usam o título disponível no banco.
- Na aba Fotos, **Economizar espaço** compacta JPEGs maiores no navegador. O modo usa até 3.200 px no lado maior e busca manter cada JPEG processado abaixo de 2 MiB. Fotos pequenas, PNG, WebP e GIF mantêm o formato e o arquivo enviados. Desative a opção para conservar os JPEGs originais na entrega. A prova aplica a marca d’água quando habilitada e o navegador pode reutilizar a prévia depois que o servidor confirma o acesso.
- O ZIP é montado no navegador para que os originais não passem juntos por uma função da Vercel. Navegadores sem gravação direta em disco têm limite de 512 MiB por lote. Fotos legadas em URLs de terceiros dependem das permissões do servidor de origem.

## Produção na Vercel

1. Aplique [supabase_schema.sql](supabase_schema.sql) no editor SQL do Supabase. O arquivo cria as tabelas, aplica migrações aditivas e prepara dois buckets. Revise o acesso a mídias antigas que ainda estejam em buckets públicos.
2. Configure `SUPABASE_URL` e `SUPABASE_KEY` na Vercel. Use uma chave privada do servidor com função `service_role`. A aplicação usa o RPC `studio_db` com essas duas variáveis. Se também configurar `DATABASE_URL`, o banco usa a conexão PostgreSQL direta e os uploads continuam no Supabase Storage.
3. Configure `ADMIN_USER`, `ADMIN_PASS_HASH` ou `ADMIN_PASS`, e `SECRET_KEY`. Gere uma chave de sessão com `python -c "import secrets; print(secrets.token_hex(32))"` e use o mesmo valor em todas as instâncias do ambiente. Opcionais `SUPABASE_PRIVATE_BUCKET` e `SUPABASE_STORAGE_BUCKET` podem substituir os buckets padrão quando eles já existirem com as permissões equivalentes.
4. Crie um deploy de Preview. Confira um login, um upload de galeria e um download liberado usando o domínio do Preview. O build publica os arquivos estáticos em `dist/` e encaminha as rotas `/api/` à função Python.

Fotos da galeria são enviadas diretamente ao bucket privado por URL assinada, até 20 MiB por foto. As capas usam envio multipart com limite de 4 MiB no formulário. Outros uploads administrativos de imagens públicas continuam sujeitos ao limite de payload da Vercel. [Limites de Vercel Functions](https://vercel.com/docs/functions/limitations)

## Verificação

```sh
python test_suite.py
python test_novas_funcoes.py
node --check app.js
python build_pages.py --vercel
```

As duas suítes Python usam bancos SQLite temporários e exercitam o mesmo ponto de entrada WSGI usado na Vercel.
