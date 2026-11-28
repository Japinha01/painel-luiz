# MCP do YouTube na VPS — passo a passo

Liga o Claude (web, celular e desktop) direto nas métricas do canal. Só leitura: nada é publicado, editado ou apagado.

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
scp comum.py servidor.py requirements.txt instalar.sh root@IP_DA_VPS:/root/youtube-mcp/
```

(Se der erro de pasta inexistente, rode antes `ssh root@IP_DA_VPS "mkdir -p /root/youtube-mcp"`.)
Também dá para usar o **Terminal do navegador** do hPanel e criar os arquivos lá.

**3. Instalar.** Entre na VPS (`ssh root@IP_DA_VPS`) e rode:

```bash
cd /root/youtube-mcp
bash instalar.sh mcp.japax01.com.br seu@email.com
```

O script instala tudo, pede os 3 valores do passo B, cria o serviço, o HTTPS e no fim mostra a **URL do conector**:

```
https://mcp.japax01.com.br/<segredo-longo>/mcp
```

Se ele parar avisando que **as portas 80/443 já estão em uso** (VPS com n8n, Coolify, EasyPanel, OpenLiteSpeed...), não force — mande a mensagem para o Claude.

**4. Conectar no Claude.** claude.ai → **Configurações → Conectores → Adicionar conector personalizado** → cole a URL. Pronto: vale no app do celular também.

Teste perguntando: *"Resumo do canal nos últimos 28 dias"*.

---

## Comandos úteis na VPS

| Para | Comando |
|---|---|
| Ver se está rodando | `systemctl status youtube-mcp` |
| Ver os erros recentes | `journalctl -u youtube-mcp -n 50` |
| Reiniciar | `systemctl restart youtube-mcp` |
| Ver a URL de novo | `grep SEGREDO /opt/youtube-mcp/.env` |
| Atualizar o código | envie os `.py` novos e rode `bash instalar.sh mcp.japax01.com.br seu@email.com` de novo |
| Trocar o segredo (se a URL vazar) | apague a linha `MCP_SEGREDO` de `/opt/youtube-mcp/.env`, rode o `instalar.sh` de novo e atualize a URL no claude.ai |

## Segurança

- A URL com o segredo é a única chave: quem tiver ela lê as métricas. Trate como senha.
- O servidor só tem permissão de **leitura** no YouTube.
- Roda com um usuário próprio sem privilégios (`ytmcp`), isolado do resto da VPS.

## Ferramentas que o Claude ganha

| Ferramenta | O que responde |
|---|---|
| `canal_resumo` | Inscritos, views totais, nº de vídeos |
| `listar_videos` | Vídeos recentes com views, curtidas, comentários, duração e se é Short |
| `metricas_diarias` | Views, minutos, duração média, inscritos +/−, curtidas, compart. por dia |
| `metricas_por_video` | Tudo por vídeo no período, incluindo % média assistida |
| `melhores_videos` | Ranking com nota 0–100 |
| `curva_retencao` | Curva de retenção de um vídeo e o ponto de maior queda |
| `fontes_de_trafego` | Feed de Shorts, busca, sugeridos, externo… |
| `shorts_vs_longos` | Shorts × vídeos × lives |
| `comparar_periodos` | Últimos N dias vs N anteriores |
| `melhor_dia_para_postar` | Mediana de views em 7 dias por dia da semana |

CTR de miniatura e resultado dos testes A/B **não existem na API** — continuam no painel.
