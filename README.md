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

## Loja de fotografias de eventos

A página `/eventos.html` lista os eventos publicados. Em **Projetos → Configurações da galeria → Loja do evento**, o fotógrafo envia fotos pela aba Fotos, cadastra produtos com preços em reais e solicita **Processar fotos e agrupar rostos**. Para vender digitais em resolução original, desmarque **Economizar espaço** durante o upload. O arquivo enviado é o que o estúdio conserva para a entrega.

O worker gera JPEGs de prova de até 1.440 px, grava a marca diagonal nos pixels e associa cada foto a zero, uma ou várias pessoas. Trabalha apenas com originais privados enviados pelo fluxo de galeria. Fotos antigas em URLs públicas precisam ser reenviadas por esse fluxo. Confira o andamento, revise os grupos e clique em **Publicar evento no site**. O nome da galeria e os nomes dos grupos publicados ficam visíveis a qualquer visitante. Use o recurso em eventos autorizados para exposição e agrupamento. **Retirar do site** fecha o catálogo e os novos pedidos. Links assinados de prévias já emitidos duram até uma hora.

No painel, **Pessoas** permite criar e renomear grupos. **Conferir fotos → Alterar pessoas** corrige as associações individuais. Solicitar novo processamento prepara fotos novas e repete as que tiveram erro. As correções já salvas são preservadas. Embeddings são restritos ao servidor e comparados dentro do mesmo evento.

O visitante escolhe uma opção por foto. O carrinho acompanha a navegação por pessoa e a atualização da aba. Ao confirmar, a loja confere as fotos e os preços no servidor e grava o pedido com os nomes de arquivo, os produtos e os preços daquele momento. O fotógrafo encontra esses dados e o contato em **Pedidos recebidos**, para combinar cobrança e entrega. O módulo registra encomendas para atendimento pelo estúdio.

### Instalação no Supabase e na Vercel

1. No SQL Editor do projeto Supabase aplique primeiro o esquema base, se ainda não estiver instalado, e depois execute [supabase_facial_gallery.sql](supabase_facial_gallery.sql). A migração é aditiva e pode ser repetida. As sete tabelas da loja têm RLS e acesso pelo papel de serviço. Galerias existentes começam fora da loja.
2. Use no backend da Vercel e na máquina do worker o mesmo `SUPABASE_URL`, `SUPABASE_KEY` de serviço e `SUPABASE_PRIVATE_BUCKET` (padrão `casadafoto-galerias`, **privado**). Mantenha `SECRET_KEY` configurada na Vercel. Os visitantes recebem somente os JPEGs derivados da pasta `vitrine/`. Os originais continuam no bucket privado. Preserve as credenciais nas configurações de ambiente.
3. Importe o repositório na Vercel ou publique na integração Git já vinculada. Use Node.js 24.x. O `vercel.json` encaminha o catálogo e o checkout em `/api/vitrine` à função Node nativa. As rotas de equipe, login e upload continuam na função Bottle. O build estático continua sendo `python3 build_pages.py --vercel`. Em Preview, abra `/eventos.html`, publique um evento de teste e confira o pedido pelo painel.
4. No desenvolvimento local, use Node.js 24.x no PATH junto ao Python do site. O comando habitual `python server.py` serve os dois fluxos. Com as variáveis Supabase vazias, a loja usa o mesmo arquivo SQLite do servidor.

### Worker de reconhecimento facial

Em um computador ou serviço com disco persistente, a partir da raiz do projeto, instale as dependências e baixe os dois modelos. A máquina precisa de acesso ao banco e ao Storage do ambiente escolhido. Com SQLite, use os mesmos `DB_FILE` e `UPLOAD_DIR` do site.

```sh
python -m pip install -r requirements.txt
python -m pip install opencv-python-headless
python scripts/facial_worker.py --baixar-modelos
python scripts/facial_worker.py --watch
```

O download verifica o SHA-256 dos modelos. Defina `FACE_MODEL_DIR` para guardá-los em uma pasta persistente. O modo contínuo consulta a fila a cada 30 segundos. Para executar uma única vez, rode `python scripts/facial_worker.py`. Para atender somente um evento já enfileirado, acrescente `--galeria ID`. Mantenha o worker ativo enquanto houver fotos para preparar. Modelos e bibliotecas de reconhecimento ficam fora das funções da Vercel. [Modelos e exemplos do OpenCV](https://docs.opencv.org/4.x/d0/dd4/tutorial_dnn_face.html)

Para embutir a loja em outra página do site, inclua `styles.css`, `vitrine.css`, o script diferido `vitrine.js` e `<casa-vitrine evento="42"></casa-vitrine>`, substituindo 42 pelo ID do evento publicado. Sem o atributo, o componente lê `?evento=` ou mostra o índice de eventos. Execute `python test_vitrine.py` para verificar publicação, isolamento dos originais, filtros, correções manuais, preços e reenvio de pedidos em SQLite temporário.
