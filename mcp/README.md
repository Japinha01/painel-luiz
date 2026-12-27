# MCP do YouTube + site do painel na VPS — passo a passo

Duas coisas rodam juntas na VPS, no mesmo endereço (`mcp.japax01.com.br`):

- **Site do painel** na raiz (`https://mcp.japax01.com.br/`), com senha: métricas, recomendações, avaliação antes de postar, recados e agendador.
- **MCP** escondido no caminho secreto (`https://mcp.japax01.com.br/<segredo>/mcp`): liga o Claude (web, celular e desktop) nas métricas do canal.

A leitura das métricas é só leitura. O único recurso que publica alguma coisa é o agendador de upload, que fica desligado até você autorizar (seção E).

São 3 partes: **(A)** criar o acesso no Google, **(B)** autorizar o canal no seu PC, **(C)** instalar na VPS.

---

## A. Google Cloud (5 min)

Use o **mesmo projeto** do painel (as duas APIs do YouTube já estão ativadas lá).

1. <https://console.cloud.google.com/apis/credentials> → **Criar credenciais → ID do cliente OAuth**.
2. Tipo: **App para computador** (não é "Aplicativo da Web"). Nome: `MCP`.
3. Clique em **Baixar JSON** e salve nesta pasta com o nome `client_secret.json`.
4. Em **Tela de consentimento OAuth → Público-alvo**, clique em **Publicar app**. Sem isso o Google derruba a autorização a cada 7 dias.

## B. Autorizar o canal (no seu PC, uma vez)

Precisa de Python 3.10+ no PC. Na pasta do projeto:

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (Mac/Linux: source .venv/bin/activate)
python autorizar.py
```

O navegador abre → entre com a **conta do canal** → se aparecer "app não verificado", clique **Avançado → Acessar** → marque as duas permissões.

No fim o terminal mostra 3 valores: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` e `YT_REFRESH_TOKEN`. Deixe essa janela aberta: você vai colar na VPS.

> ⚠️ Esses 3 valores dão leitura das métricas do canal. Não mande para ninguém nem suba no GitHub.

## C. Instalar na VPS (10 min)

**1. Subdomínio.** Onde o DNS do `japax01.com.br` é gerenciado, crie:

| Tipo | Nome | Valor |
|---|---|---|
| A | `mcp` | IP da VPS (aparece no hPanel) |

**2. Enviar os arquivos.** No terminal do seu PC, na pasta do projeto (troque o IP):

```bash
scp -r comum.py servidor.py painel_servidor.py painel requirements.txt instalar.sh root@IP_DA_VPS:/root/youtube-mcp/
```

(Se der erro de pasta inexistente, rode antes `ssh root@IP_DA_VPS "mkdir -p /root/youtube-mcp"`.)
Também dá para usar o **Terminal do navegador** do hPanel e criar os arquivos lá.

**3. Instalar.** Entre na VPS (`ssh root@IP_DA_VPS`) e rode:

```bash
cd /root/youtube-mcp
bash instalar.sh mcp.japax01.com.br seu@email.com
```

O script instala tudo, pede os 3 valores do passo B e **a senha do site** (na primeira vez), cria os dois serviços, o HTTPS e no fim mostra a **URL do conector**:

```
https://mcp.japax01.com.br/<segredo-longo>/mcp
```

Se ele parar avisando que **as portas 80/443 já estão em uso** (VPS com n8n, Coolify, EasyPanel, OpenLiteSpeed...), não force — mande a mensagem para o Claude.

**4. Conectar no Claude.** claude.ai → **Configurações → Conectores → Adicionar conector personalizado** → cole a URL. Pronto: vale no app do celular também.

Teste perguntando: *"Resumo do canal nos últimos 28 dias"*.

**5. Abrir o site.** Entre em `https://mcp.japax01.com.br/`, digite seu nome e a senha do painel. Passe a mesma senha para quem também vai acompanhar o canal. Quem já tinha o MCP instalado só precisa mandar os arquivos novos e rodar o `instalar.sh` de novo: a URL do conector não muda.

---

## D. Como o site usa o Claude (sem custo extra)

O site não chama o Claude por conta própria. Cada análise tem dois botões:

- **Abrir no Claude** — abre uma conversa nova no claude.ai com a pergunta pronta. Quem tem o conector deste MCP no Claude recebe a resposta com os números buscados na hora. Usa o plano do Claude de quem clicou.
- **Copiar com os dados** — copia a pergunta junto com os números que estão na tela, para colar em qualquer conversa (serve para quem não tem o conector).

Na aba **Antes de postar**: o site monta o pedido de avaliação (com o histórico de acertos e erros) e uma imagem com quadros do vídeo; você cola no Claude, anexa a imagem e traz a resposta de volta para o site. Uns 9 dias depois da publicação, o próprio servidor mede os números reais e compara com o previsto.

## E. Permissão de escrita: enviar, editar e excluir vídeos; responder e moderar comentários (opcional)

Ver os vídeos programados já funciona com a autorização de leitura. A aba Comentários (até para só ler), responder ou apagar comentários e enviar vídeos ficam desligados até você fazer isto — o Google exige a permissão de comentários até para listar:

1. No Google Cloud do projeto, em **Tela de consentimento OAuth → Acesso a dados**, adicione os escopos `https://www.googleapis.com/auth/youtube.upload`, `https://www.googleapis.com/auth/youtube.force-ssl` e `https://www.googleapis.com/auth/drive.readonly` (este último deixa o Claude pegar vídeos de uma pasta do Drive com `videos_no_drive` + `enviar_video`). Em **APIs e serviços → Biblioteca**, ative também a **Google Drive API**.
2. No seu PC, na pasta do projeto: `python autorizar.py --escrita` → entre com a conta do canal e aceite.
3. Na VPS, acrescente (ou troque) a linha que ele mostrar (`YT_ESCRITA_REFRESH_TOKEN=...`) em `/opt/youtube-mcp/.env` e rode `systemctl restart youtube-mcp youtube-painel`.

“Apagar” um comentário de outra pessoa o rejeita na moderação (ele some do vídeo); um comentário do próprio canal é apagado de vez.

> 👶 **Canal infantil:** marque o canal como "feito para crianças" no YouTube Studio (Configurações > Canal > Configurações avançadas > Público). Todo vídeo enviado pelo site ou pelo Claude copia a marca do canal; se o Google não responder na hora de conferir, o envio dá erro em vez de sair com a marca errada.

> ⚠️ Enquanto o projeto do Google Cloud não passar pela auditoria do YouTube, os vídeos enviados pela API podem ficar travados como **privados**, mesmo com data de publicação. Teste com um vídeo antes de confiar no agendamento e confira no Studio.

---

## F. Clientes pagantes (um painel por cliente)

Cada cliente ganha a própria cópia do site + conector do Claude, num domínio próprio, com dados e senha separados. O painel do Ultra continua como está.

**Uma vez só (Google Cloud):** em APIs e serviços > Credenciais > Criar credenciais > ID do cliente OAuth > tipo **Aplicativo da Web**. Na tela de consentimento OAuth, preencha a página inicial e os links `https://<dominio>/privacidade.html` e `https://<dominio>/termos.html`. Enquanto o app não for verificado pelo Google, ele aceita até 100 contas e mostra o aviso "app não verificado" (o cliente clica em Avançado > Continuar).

**Para cada cliente novo:**
1. No DNS: crie **uma vez** um registro A curinga `*` apontando para o IP da VPS (no Cloudflare, com a nuvem cinza, "somente DNS"). Assim todo subdomínio novo já funciona, sem mexer no DNS por cliente.
2. Na VPS: `cd /root/painel-luiz/mcp && sudo bash clientes.sh criar silva silva.seudominio.com.br "Painel Silva"`. Na primeira vez, ele pede o ID e a chave do cliente "Aplicativo da Web".
3. Google Cloud: com o painel ADM instalado, basta cadastrar **uma vez** a URI `https://adm.japax01.com.br/google/volta` no cliente "Aplicativo da Web"; o ADM repassa a volta do Google para o site de cada cliente. (Sem o ADM, cadastre `https://<dominio-do-cliente>/api/google/volta` para cada cliente.)
4. Mande ao cliente o endereço do site, a senha comum e a URL do conector. Ele entra e clica em **Conectar canal do YouTube**.

| Para | Comando |
|---|---|
| **Painel ADM (site para fazer tudo abaixo)** | crie no DNS o registro A `adm` para o IP da VPS e rode uma vez: `sudo bash -c 'cd /root/painel-luiz/mcp && bash clientes.sh adm-instalar adm.japax01.com.br'` (pede a senha do ADM). Depois é só abrir `https://adm.japax01.com.br` |
| Cortesia (grátis, sem prazo) | `sudo bash clientes.sh cortesia silva` (ou a caixa "Cortesia" no ADM) |
| Ver clientes | `sudo bash clientes.sh listar` |
| Pausar (não pagou) / voltar | `sudo bash clientes.sh pausar silva` / `sudo bash clientes.sh reativar silva` |
| Senha comum nova | `sudo bash clientes.sh senha silva` |
| Teste grátis | `criar` já dá 30 dias. Mais prazo: `sudo bash clientes.sh teste silva 15`. Pagou: `sudo bash clientes.sh liberar silva`. Ao fim do teste, o site e o conector mostram "teste terminou" e os dados ficam guardados |
| Ler as opiniões (botão "Dar opinião" no site) | `sudo bash clientes.sh opinioes` (ou `opinioes silva`) |
| E-mail de contato nas páginas de privacidade/termos | acrescente `PAINEL_CONTATO=voce@exemplo.com` em `/opt/central/silva/.env` e rode `sudo systemctl restart central-painel@silva` |
| Atualizar o código | o `atualizar-painel` de sempre já atualiza todos os clientes |
| Erros | `journalctl -u central-painel@silva -n 50` (MCP: `central-mcp@silva`) |

Os backups diários incluem os clientes (`/var/backups/youtube-painel/cliente-*.tar.gz`).

---

## G. Instagram (métricas e comentários)

Usa a API oficial da Meta ("Instagram API com login do Instagram"). A conta precisa ser **profissional** (Empresa ou Criador de conteúdo; no app: Configurações → Tipo de conta e ferramentas). Não precisa de página do Facebook.

1. <https://developers.facebook.com/apps> → **Criar app** → caso de uso **Gerenciar mensagens e conteúdo no Instagram** → tipo **Empresa**. Pode ficar em modo de teste (Desenvolvimento).
2. No app: **Instagram → Configuração da API com login do Instagram**.
3. **Funções do app → Funções → Adicionar pessoas → Testador do Instagram** e digite a @ da conta. Aceite o convite na conta do Instagram: instagram.com → Configurações → **Apps e sites → Convites de testador**.
4. Volte em **Configuração da API com login do Instagram → Gerar tokens de acesso → Adicionar conta**, entre com a conta e copie o token.
5. No site: aba **Instagram** → cole o token → **Salvar token**. O site renova o token sozinho (vale 60 dias e é renovado todo dia em que o painel é usado).

**Apps novos da Meta (login unificado):** a tela mostra "API do Instagram (login unificado)" e o token é de **usuário do sistema** (começa com `EAA`, não vence). Em **Editar permissões** deixe marcadas `instagram_basic`, `instagram_manage_comments` e **`instagram_manage_insights`** (sem ela não há métricas); `pages_show_list` e `pages_read_engagement` ajudam o site a achar a conta sozinho. Gere o token em **2. Gerar tokens de acesso** e cole no site. Se o site pedir, informe também o ID da conta do Instagram (Meta Business Suite → Configurações → Contas do Instagram).

### Botão "Conectar Instagram" (para clientes, sem token)

O cliente clica em **Conectar Instagram**, entra com a conta do **Instagram** e autoriza. Não precisa de Página do Facebook; a conta só precisa ser profissional. O acesso vale 60 dias e o site renova sozinho.

1. No app da Meta (caso de uso da API do Instagram), em **URL de redirecionamento**, cadastre `https://adm.SEU-DOMINIO/instagram/volta` (uma só, serve todos os clientes; sem painel ADM, cadastre `https://DOMINIO-DO-CLIENTE/api/instagram/volta` de cada um).
2. **Configurações do app → Básico:** copie o **ID do app** e a **Chave secreta do app**.
3. Na VPS: `sudo bash clientes.sh meta-app <ID do app> <chave secreta>`. Liga o botão em todos os clientes (e nos criados depois).
4. **Modo de teste:** só entra quem for **Testador do Instagram** no app (Funções do app). Para qualquer cliente entrar: **Análise do app** pedindo **acesso avançado** a `instagram_business_basic`, `instagram_business_manage_insights`, `instagram_business_manage_comments` e `instagram_business_content_publish` (a Meta pede vídeo mostrando o uso e a **verificação da empresa**), e depois mudar o app para **Ao vivo**.

Alternativa pelo Facebook (conta ligada a uma Página; abre as telas de Portfólio da Meta): `meta-app <ID> <chave> fb [ID da configuração]`.

Painel fora do clientes.sh: ponha no `.env` `IG_APP_ID=`, `IG_APP_SECRET=` e `IG_LOGIN=ig` e reinicie.

Limites da Meta: público (idade, gênero, cidades) só com 100+ seguidores; métricas da conta ficam ~2 anos; seguidores por dia só nos últimos 30 dias; o Instagram não deixa curtir nem fixar comentários pela API.

## H. Plano Agência (um login para vários canais)

Uma agência entra num site só (ex.: `agencia-silva.japax01.com.br`), vê um card por canal com os números
dos últimos 28 dias e os avisos (comentários sem resposta, conexão vencida, muito tempo sem postar) e abre
qualquer canal já logado. Cada canal continua sendo um cliente da seção F, com dados e conector próprios.

1. No ADM, em **Nova agência**: apelido, endereço, nome e quantos canais. Ou na VPS:
   `sudo bash clientes.sh agencia-criar agencia-silva agencia-silva.japax01.com.br "Agência Silva" 5`
2. Mande o **link do dono** para a agência (ele cria e-mail e senha). Esqueceu a senha: "Link do dono" no ADM
   ou `agencia-convite`.
3. Canais: a agência **não cria canais**. Ela pede um canal que já usa a Central em **Adicionar canal** (pelo
   endereço do painel dele); você também pode pedir pelo ADM ("Pedir para a agência") ou com
   `agencia-ligar <agencia> <cliente>`. Canal novo para uma agência: crie o cliente no ADM/terminal e peça para ela
   (ou `agencia-novo-canal`, só na VPS, que já entra aprovado).
   **Aprovação do canal:** o canal só entra na agência depois que quem cuida dele aprova, no aviso que
   aparece no painel do canal, escolhendo o nível: **só ver os números**, **números e conversas** (responde e modera
   comentários, recados) ou **acesso completo**. Depois dá para mudar ou tirar em "Acesso da agência" (menu do nome).
   **Tirar canal da agência:** o dono da agência usa "Tirar da agência" no card do canal (ou "Tirar canal…" no ADM).
   Nada do canal é apagado; só some da agência.
4. Equipe: o dono convida por link. **Editor** usa o painel completo nos canais marcados; **Só leitura** (cliente
   final) só vê os números e pode conectar um canal que ainda não esteja conectado.
5. Marca: logo e cor da agência aparecem no site da agência, nos painéis abertos por ela e no relatório mensal
   (Relatórios do mês > Salvar PDF).
6. Plano: `agencia-plano <agencia> teste 30|cortesia|liberar` (ou os botões no ADM) vale para a agência e todos
   os canais dela. Limite de canais: `agencia-limite`.

Por dentro: um serviço só (`central-agencia`, porta 8891, usuário `centralag`) atende todas as agências; os dados
ficam no banco (seção I). O resumo de cada canal vem pela rede interna da VPS com uma chave
combinada (`PAINEL_AGENCIA_CHAVE` no `.env` do canal), e a entrada no canal usa um passe assinado de 60 s e uso único.

## I. Banco de dados (Postgres no Docker)

Desde 01/12/2026 a Central guarda no Postgres: agências, equipe das agências, canais de cada agência com a
aprovação e o nível que o canal escolheu, chamados de suporte e o registro do ADM (etapa 1), e os dados de cada
canal que eram arquivos JSON: usuários, senhas próprias, recados, avaliações, envios/agendamentos, atividade e
opiniões (etapa 2, tabela `canal_docs`, um documento por tipo e por canal). Continuam em arquivos só os tokens do
Google/Instagram (`dados/conta_google.json` e afins), as imagens dos recados e os vídeos em envio.
No `atualizar`, cada canal é parado por alguns segundos enquanto os arquivos dele passam para o banco.

- **Instalação:** automática no próximo `atualizar-painel` (instala o Docker se faltar, sobe o container
  `central-postgres`, cria as tabelas e passa os JSON antigos para o banco). Se o banco não subir, o
  atualizar para antes de mexer no código, e tudo continua como estava. Os JSON importados ficam como
  `*.migrado` (cópia de segurança).
- **Só dentro da VPS:** o Postgres escuta em `127.0.0.1` (porta em `/opt/central/postgres/porta`, normalmente 5432).
  Nada fica aberto para a internet.
- **Cada um com seu usuário de banco:** cada painel de canal tem o próprio (`canal_<apelido>`) e só vê os próprios
  chamados e o próprio pedido de agência; o site das agências não lê chamados nem muda limite/plano; o ADM só
  grava o registro dele. Senhas nos `.env` de cada serviço; a do superusuário em `/opt/central/postgres/` (só root).
- **Backup:** todo dia às 03:30 em `/opt/central/backups/` (últimos 14 dias). Na hora: `bash clientes.sh banco-backup`.
  Restaurar (troca o que está no banco pelo backup; pare os serviços antes e ligue depois):
  `systemctl stop central-agencia central-adm 'central-painel@*'` e então
  `gunzip -c /opt/central/backups/postgres-AAAA-MM-DD-HHMM.sql.gz | docker exec -i central-postgres psql -U postgres -d postgres`
  e `systemctl start central-agencia central-adm` + `bash clientes.sh atualizar` (religa os painéis).
- **Outros projetos:** `bash clientes.sh banco-novo meuprojeto` cria um banco separado (com usuário próprio, sem
  acesso ao da Central) e mostra o endereço. `banco-listar` mostra os bancos; `banco-senha <nome>` troca a senha.
- **Olhar os dados:** `docker exec -it central-postgres psql -U postgres -d central` (`\dt` lista as tabelas).

## Comandos úteis na VPS

| Para | Comando |
|---|---|
| Ver se está rodando | `systemctl status youtube-mcp youtube-painel` |
| Ver os erros recentes | `journalctl -u youtube-mcp -n 50` (site: `-u youtube-painel`) |
| Reiniciar | `systemctl restart youtube-mcp youtube-painel` |
| Mudar o limite de envios por dia (padrão 20; o Google libera 100) | acrescente `PAINEL_ENVIOS_DIA=30` em `/opt/youtube-mcp/.env` e rode `systemctl restart youtube-painel` |
| Trocar a senha comum do site | edite `PAINEL_SENHA` em `/opt/youtube-mcp/.env` e rode `systemctl restart youtube-painel` |
| Senha própria de cada pessoa | no site, clique no seu nome no topo ("criar senha"). Depois disso a senha comum não vale mais para esse nome |
| Alguém esqueceu a senha própria | `sudo -u ytmcp env PAINEL_DADOS=/opt/youtube-mcp/dados /opt/youtube-mcp/.venv/bin/python /opt/youtube-mcp/painel_servidor.py zerar-senha "Nome"` (volta a entrar com a senha comum) |
| Desligar a senha comum (quando todos já têm senha própria) | acrescente `PAINEL_SO_SENHA_PESSOAL=1` em `/opt/youtube-mcp/.env` e rode `systemctl restart youtube-painel` |
| Ver quem fez o quê | no site: Conversas > Atividade (fica em `/opt/youtube-mcp/dados/registro.json`) |
| Avaliações, recados, envios, senhas | ficam em `/opt/youtube-mcp/dados/`. Backup automático todo dia às 04:30 (horário da VPS) em `/var/backups/youtube-painel/` (últimos 14 dias). Ver: `ls -lh /var/backups/youtube-painel` |
| Restaurar um backup | `sudo systemctl stop youtube-painel && sudo tar -xzf /var/backups/youtube-painel/dados-AAAA-MM-DD.tar.gz -C /opt/youtube-mcp && sudo chown -R ytmcp:ytmcp /opt/youtube-mcp/dados && sudo systemctl start youtube-painel` |
| Ver a URL de novo | `grep SEGREDO /opt/youtube-mcp/.env` |
| Atualizar o código | `cd` na pasta do clone na VPS, `git pull` e rode `bash mcp/instalar.sh mcp.japax01.com.br seu@email.com` de novo |
| Trocar o segredo (se a URL vazar) | apague a linha `MCP_SEGREDO` de `/opt/youtube-mcp/.env`, rode o `instalar.sh` de novo e atualize a URL no claude.ai |

## Segurança

- A URL com o segredo é a única chave: quem tiver ela lê as métricas. Trate como senha.
- O MCP lê com o token de leitura. As ferramentas que alteram o canal (`enviar_video`, `agendar_video`, `editar_video`) usam o token de escrita (seção E) e o Claude pede confirmação antes de usar.
- Roda com um usuário próprio sem privilégios (`ytmcp`), isolado do resto da VPS.

## Ferramentas que o Claude ganha

| Ferramenta | O que responde |
|---|---|
| `canal_resumo` | Inscritos, views totais, nº de vídeos |
| `listar_videos` | Vídeos recentes com views, curtidas, comentários, duração, se é Short e se está programado |
| `videos_agendados` | Vídeos programados no Studio e a data em que vão ao ar |
| `comentarios_recentes` | Comentários mais recentes (do canal ou de um vídeo), com respostas e se o canal já respondeu |
| `perfil_do_publico` | Idade, gênero, países, cidades (com estado), aparelhos, onde assistem, termos de busca |
| `agendar_video` | **Altera o canal:** programa um vídeo privado para ir ao ar numa data e hora de Brasília |
| `editar_video` | **Altera o canal:** muda título, descrição, tags, idioma e/ou títulos traduzidos de um vídeo |
| `trocar_miniatura` | **Altera o canal:** troca a miniatura de um vídeo por uma imagem JPG ou PNG (até 2 MB) de um link público |
| `ig_resumo`, `ig_posts`, `ig_metricas`, `ig_publico`, `ig_comentarios` | Instagram: conta, posts com alcance/salvamentos/compartilhamentos, métricas do período, público e comentários |
| `ig_responder_comentario`, `ig_ocultar_comentario`, `ig_apagar_comentario` | **Alteram o Instagram:** responder, ocultar/mostrar e apagar comentários |
| `videos_no_drive` | Lista os vídeos de uma pasta do Google Drive da conta do canal (nome, tamanho, duração, se parece Short) |
| `enviar_video` | **Altera o canal:** sobe um vídeo novo de um arquivo do Drive da conta do canal (`drive_id`, sem precisar compartilhar) ou de um **link** público (Drive, Dropbox ou link direto). Entra privado ou programado. Aceita `idioma` e `traducoes` (título e descrição em outras línguas, que o YouTube mostra conforme quem assiste). Usa a mesma fila e o mesmo limite diário do "Enviar vídeo" do site |
| `envios_recentes` | Últimos envios (site e Claude), com situação, link do Studio e quantos envios ainda cabem hoje |
| `metricas_diarias` | Views, minutos, duração média, inscritos +/−, curtidas, compart. por dia |
| `metricas_por_video` | Tudo por vídeo no período, incluindo % média assistida |
| `melhores_videos` | Ranking com nota 0–100 |
| `curva_retencao` | Curva de retenção de um vídeo e o ponto de maior queda |
| `fontes_de_trafego` | Feed de Shorts, busca, sugeridos, externo… |
| `shorts_vs_longos` | Shorts × vídeos × lives |
| `comparar_periodos` | Últimos N dias vs N anteriores |
| `melhor_dia_para_postar` | Mediana de views em 7 dias por dia da semana |

CTR de miniatura e resultado dos testes A/B **não existem na API** — continuam no painel.
