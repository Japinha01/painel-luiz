#!/usr/bin/env bash
# Clientes pagantes: cada cliente ganha a própria cópia do painel + MCP, num domínio próprio,
# com dados, senha e conector separados. Roda na mesma VPS, ao lado do painel do Ultra.
#
# Uso (como root, dentro da pasta mcp/ do clone):
#   bash clientes.sh criar   <apelido> <dominio> "<Nome do painel>"   cria e mostra senha + URL do conector
#   bash clientes.sh listar                                           lista clientes, situação e endereços
#   bash clientes.sh pausar  <apelido>                                desliga (ex.: não pagou); dados ficam guardados
#   bash clientes.sh reativar <apelido>                               liga de novo
#   bash clientes.sh senha   <apelido>                                gera uma senha comum nova
#   bash clientes.sh atualizar                                        copia o código novo para todos (o instalar.sh já chama)
#   bash clientes.sh teste   <apelido> <dias>                         teste grátis por mais N dias a partir de hoje (criar já dá 30)
#   bash clientes.sh liberar <apelido>                                cliente pagou: tira o limite do teste
#   bash clientes.sh cortesia <apelido>                               acesso grátis sem prazo (ex.: quem ajuda a testar)
#   bash clientes.sh opinioes [apelido]                               mostra as opiniões deixadas no site
#   bash clientes.sh contato <apelido> "<e-mail ou WhatsApp>"         contato que aparece para o cliente
#   bash clientes.sh contato-padrao "<e-mail ou WhatsApp>" [todos]    contato dos clientes novos e dos que estão sem contato
#                                                                     ("todos" troca também o de quem já tinha)
#   bash clientes.sh adm-instalar <dominio>                           instala o painel ADM (site para fazer tudo isso)
#   bash clientes.sh meta-app <app_id> <chave_secreta> [ig|fb] [config_id]  liga o botão "Conectar Instagram" em todos os clientes
#                                                                     (ig = entra pelo Instagram, padrão; fb = pelo Facebook, com config_id opcional)
#   bash clientes.sh migrar-ultra [apelido]                           passa o painel antigo do Ultra (/opt/youtube-mcp) a ser um cliente
#                                                                     (padrão: ultra), com cortesia; mesmo site, senha, dados e conector
#   bash clientes.sh desfazer-migracao [apelido]                      volta o Ultra para o painel antigo (se algo der errado)
#   (o painel ADM usa também: json, opinioes-json, tickets-json, ticket, info, google-web)
#
# Plano Agência (um login para vários canais; cada canal continua sendo um cliente daqui):
#   bash clientes.sh agencia-criar <apelido> <dominio> "<Nome da agência>" [limite] [dominio-dos-canais]
#                                                                     cria a agência (30 dias de teste) e mostra o link do dono
#   bash clientes.sh agencia-ligar <agencia> <cliente> [aprovado]     pede um cliente que já existe para a agência
#                                                                     (o canal aprova no painel dele; "aprovado" pula isso)
#   bash clientes.sh agencia-pedir <agencia> <endereco-do-canal>      o mesmo, achando o cliente pelo endereço (o site da agência usa)
#   bash clientes.sh agencia-desligar <agencia> <cliente>             tira o cliente da agência (o painel dele continua)
#   bash clientes.sh agencia-novo-canal <agencia> "<Nome do canal>"   cria um cliente novo já na agência (só root; o site da agência não cria)
#   bash clientes.sh agencia-limite <agencia> <n>                     quantos canais a agência pode ter
#   bash clientes.sh agencia-plano <agencia> teste <dias>|cortesia|liberar   vale para a agência e todos os canais dela
#   bash clientes.sh agencia-dominio-canais <agencia> <dominio>       ex.: japax01.com.br (canal novo = <apelido>.japax01.com.br)
#   bash clientes.sh agencia-convite <agencia>                        link novo para o dono entrar (esqueceu a senha)
#   bash clientes.sh agencia-listar                                   lista as agências e os canais
#   (o painel ADM usa também: agencia-json)
#
# <apelido>: letras minúsculas, números e hífen (ex.: contabil-silva). <dominio>: ex.: silva.seudominio.com.br
# Antes do primeiro cliente: crie no Google Cloud um "ID do cliente OAuth" do tipo **Aplicativo da Web**
# (README, seção F). O script pede o ID e a chave secreta uma vez e guarda em /opt/central/google-web.env.
set -euo pipefail

BASE=/opt/central
[[ $EUID -eq 0 ]] || { echo "Rode como root (ou com sudo)."; exit 1; }
cd "$(dirname "$0")"
ARQS=(comum.py servidor.py painel_servidor.py instagram.py cidades_br.json requirements.txt)

copiar_codigo() {  # $1 = pasta do cliente
  local app=$1
  cp "${ARQS[@]}" "$app"/
  mkdir -p "$app/painel" "$app/dados"
  cp -r painel/. "$app/painel/"
}

garantir_unidades() {
  cat > /etc/systemd/system/central-mcp@.service <<'EOF'
[Unit]
Description=MCP do cliente %i
After=network-online.target
Wants=network-online.target

[Service]
User=cl-%i
WorkingDirectory=/opt/central/%i
EnvironmentFile=/opt/central/%i/.env
ExecStart=/opt/central/venv/bin/python /opt/central/%i/servidor.py
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/opt/central/%i
PrivateTmp=true
MemoryMax=300M

[Install]
WantedBy=multi-user.target
EOF
  sed -e 's/MCP do cliente/Painel do cliente/' -e 's/servidor.py$/painel_servidor.py/' -e 's/MemoryMax=300M/MemoryMax=600M/' \
    /etc/systemd/system/central-mcp@.service > /etc/systemd/system/central-painel@.service
  systemctl daemon-reload
}

garantir_venv() {
  if [[ ! -x $BASE/venv/bin/python ]]; then
    python3 -m venv $BASE/venv
    $BASE/venv/bin/pip install -q --upgrade pip
  fi
  $BASE/venv/bin/pip install -q -r requirements.txt
}

google_web() {
  if [[ ! -f $BASE/google-web.env ]]; then
    [[ -t 0 ]] || { echo "Falta o ID do cliente OAuth 'Aplicativo da Web' do Google (no painel ADM: Configurar Google)." >&2; exit 1; }
    echo "Cole o ID do cliente OAuth do tipo 'Aplicativo da Web' (Google Cloud > APIs e serviços > Credenciais):" >&2
    read -rp "  ID do cliente: " CID
    read -rp "  Chave secreta: " CSEC
    umask 077
    printf 'GOOGLE_CLIENT_ID=%s\nGOOGLE_CLIENT_SECRET=%s\n' "$CID" "$CSEC" > $BASE/google-web.env
  fi
  cat $BASE/google-web.env
}

proxima_porta() {
  local p=8900
  while grep -qs "^PORT=$p\$\|^PAINEL_PORTA=$p\$" $BASE/*/.env /opt/youtube-mcp/.env || ss -ltnH "( sport = :$p )" | grep -q .; do
    p=$((p + 1))
  done
  echo $p
}

nginx_cliente() {  # $1 apelido, $2 domínio
  local ap=$1 dom=$2 env=$BASE/$1/.env
  local seg porta porta_p
  seg=$(grep '^MCP_SEGREDO=' "$env" | cut -d= -f2-)
  porta=$(grep '^PORT=' "$env" | cut -d= -f2-)
  porta_p=$(grep '^PAINEL_PORTA=' "$env" | cut -d= -f2-)
  cat > /etc/nginx/sites-available/central-$ap <<EOF
server {
    listen 80;
    server_name $dom;
    location /$seg/ {
        proxy_pass http://127.0.0.1:$porta;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header Connection "";
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 300s;
    }
    location /api/agendamentos {
        client_max_body_size 4096m;
        proxy_request_buffering off;
        proxy_pass http://127.0.0.1:$porta_p;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }
    location / {
        client_max_body_size 10m;
        proxy_pass http://127.0.0.1:$porta_p;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_read_timeout 300s;
    }
}
EOF
  ln -sf /etc/nginx/sites-available/central-$ap /etc/nginx/sites-enabled/central-$ap
  nginx -t -q
  systemctl reload nginx
  if [[ -d /etc/letsencrypt/live/$dom ]]; then
    certbot --nginx --cert-name "$dom" -d "$dom" --keep-until-expiring --agree-tos -n --redirect -q --register-unsafely-without-email
  else
    # a conta do Let's Encrypt já existe (criada pelo instalar.sh), então o e-mail é opcional aqui
    if [[ -n "${EMAIL_CERT:-}" ]]; then certbot --nginx -d "$dom" -m "$EMAIL_CERT" --agree-tos -n --redirect -q
    else certbot --nginx -d "$dom" --agree-tos -n --redirect -q --register-unsafely-without-email; fi
  fi
}

ip_do_dominio() {  # pergunta direto a DNS públicos (o cache local da VPS pode guardar um "não existe" antigo)
  local ip=""
  if command -v dig >/dev/null; then
    ip=$(dig +short +time=3 +tries=1 A "$1" @1.1.1.1 2>/dev/null | grep -E '^[0-9.]+$' | head -1)
    [[ -n "$ip" ]] || ip=$(dig +short +time=3 +tries=1 A "$1" @8.8.8.8 2>/dev/null | grep -E '^[0-9.]+$' | head -1)
  fi
  [[ -n "$ip" ]] || ip=$(getent ahostsv4 "$1" | awk 'NR==1{print $1}' || true)
  echo "$ip"
}

validar_apelido() {
  [[ "${1:-}" =~ ^[a-z0-9][a-z0-9-]{1,23}$ ]] || { echo "Apelido inválido: use 2 a 24 letras minúsculas, números ou hífen."; exit 1; }
  case "$1" in codigo|venv|adm|adm-dados|agencias|site) echo "Esse apelido é reservado."; exit 1 ;; esac
}

validar_texto() {  # texto que vai para o .env: sem aspas, $, crase, barra invertida nem quebra de linha
  [[ "$1" != *[\"\'\\\$\`]* && "$1" != *$'\n'* && ${#1} -le 80 ]] || { echo "Texto inválido: sem aspas, \$, crase ou barra invertida (até 80 letras)."; exit 1; }
}

def_env() {  # $1 arquivo, $2 chave, $3 valor (vazio = apaga)
  local tmp; tmp=$(mktemp)
  grep -v "^$2=" "$1" > "$tmp" || true
  [[ -z "$3" ]] || printf '%s=%s\n' "$2" "$3" >> "$tmp"
  cat "$tmp" > "$1"; rm -f "$tmp"
}

# App da Meta (botão "Conectar Instagram"): guardado em $BASE/meta-app.env e copiado para o .env de cada cliente.
# A volta do login passa pelo ADM (uma URI só no app da Meta), igual ao Google.
ig_volta() {
  if [[ -f $BASE/google-volta ]]; then sed 's#/google/volta$#/instagram/volta#' $BASE/google-volta; fi
}
aplicar_meta() {  # $1 = arquivo .env de um cliente
  [[ -f $BASE/meta-app.env ]] || return 0
  local k v
  while IFS='=' read -r k v; do
    [[ -n "$k" ]] && def_env "$1" "$k" "$v"
  done < $BASE/meta-app.env
  v=$(ig_volta)
  [[ -z "$v" ]] || def_env "$1" PAINEL_IG_VOLTA "$v"
}

aplicar_volta_central() {  # [apelido] põe PAINEL_GOOGLE_VOLTA nos clientes que ainda não têm
  [[ -f $BASE/google-volta ]] || return 0
  local v e ap; v=$(cat $BASE/google-volta)
  for e in $BASE/*/.env; do
    [[ -f $e ]] || continue
    ap=$(basename "$(dirname "$e")")
    [[ -z "${1:-}" || "$1" == "$ap" ]] || continue
    grep -q '^PAINEL_GOOGLE_VOLTA=.' "$e" && continue
    def_env "$e" PAINEL_GOOGLE_VOLTA "$v"
    [[ -n "${1:-}" ]] || systemctl restart "central-painel@$ap" 2>/dev/null || true
  done
}

instalar_codigo_central() {  # cópia do código só do root, usada pelo painel ADM
  [[ "$(pwd)" == "$BASE/codigo" ]] && return 0
  mkdir -p $BASE/codigo
  cp -r ./. $BASE/codigo/
  chown -R root:root $BASE/codigo; chmod -R go-w $BASE/codigo
}

copiar_site() {  # página de apresentação (inicio.html + imagens em apresentacao/), privacidade e termos
  mkdir -p $BASE/site
  cp $BASE/codigo/painel/inicio.html $BASE/codigo/painel/privacidade.html $BASE/codigo/painel/termos.html $BASE/site/
  rm -rf $BASE/site/apresentacao
  [[ -d $BASE/codigo/painel/apresentacao ]] && cp -r $BASE/codigo/painel/apresentacao $BASE/site/
  chmod -R a+rX,go-w $BASE/site
}

# ---------------------------------------------------------------- plano Agência
AGB=$BASE/agencias

validar_agencia() {
  [[ "${1:-}" =~ ^[a-z0-9][a-z0-9-]{1,23}$ ]] || { echo "Apelido da agência inválido: 2 a 24 letras minúsculas, números ou hífen."; exit 1; }
}

ag_existe() { validar_agencia "$1"; [[ -f $AGB/$1/config.json ]] || { echo "Agência '$1' não existe."; exit 1; }; }

ag_py() {  # $1 agência, $2 código python que altera "c" (config) e/ou "d" (dados); argumentos extras em A
  local ag=$1 cod=$2; shift 2
  python3 - "$AGB/$ag" "$cod" "$@" <<'PY'
import fcntl, json, os, pwd, sys, time, secrets, datetime as dt
pasta, cod, A = sys.argv[1], sys.argv[2], sys.argv[3:]
def lj(p, padrao):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return padrao
def gj(p, obj, dono):
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False, indent=1)
    try: g = pwd.getpwnam("centralag")
    except KeyError: g = None
    if g and os.geteuid() == 0: os.chown(tmp, 0 if dono == "root" else g.pw_uid, g.pw_gid)
    os.chmod(tmp, 0o640 if dono == "root" else 0o660)
    os.replace(tmp, p)
os.makedirs(pasta, exist_ok=True)
with open(os.path.join(pasta, ".trava"), "a") as tv:
    fcntl.flock(tv, fcntl.LOCK_EX)
    pc, pd = os.path.join(pasta, "config.json"), os.path.join(pasta, "dados.json")
    c, d = lj(pc, {}), lj(pd, {"membros": [], "marca": {}})
    c0, d0 = json.dumps(c, sort_keys=True), json.dumps(d, sort_keys=True)
    exec(cod)
    if json.dumps(c, sort_keys=True) != c0: gj(pc, c, "root")
    if json.dumps(d, sort_keys=True) != d0: gj(pd, d, "centralag")
PY
}

env_de() { { grep "^$2=" "$BASE/$1/.env" || true; } | cut -d= -f2-; }  # vazio se a chave não existe (sem derrubar o set -e)

agencia_instalar() {  # serviço único que atende todas as agências (porta 8891, usuário centralag)
  mkdir -p $BASE; chmod 711 $BASE
  instalar_codigo_central
  id centralag &>/dev/null || useradd --system --home $AGB --shell /usr/sbin/nologin centralag
  mkdir -p $AGB; chown root:centralag $AGB; chmod 750 $AGB
  # a agência só pede canais que já existem e tira canais da lista; criar canal é só pelo ADM/terminal
  { echo "centralag ALL=(root) NOPASSWD: /usr/bin/bash $BASE/codigo/clientes.sh agencia-pedir *"
    echo "centralag ALL=(root) NOPASSWD: /usr/bin/bash $BASE/codigo/clientes.sh agencia-desligar *"; } > /etc/sudoers.d/central-agencia.tmp
  chmod 440 /etc/sudoers.d/central-agencia.tmp
  visudo -cf /etc/sudoers.d/central-agencia.tmp >/dev/null && mv /etc/sudoers.d/central-agencia.tmp /etc/sudoers.d/central-agencia
  if [[ ! -f $BASE/agencia.env ]]; then
    ( umask 077; printf 'AGENCIA_CHAVE=%s\nAGENCIA_PORTA=8891\nAGENCIA_BASE=%s\nAGENCIA_CLIENTES=%s\n' \
      "$(python3 -c 'import secrets; print(secrets.token_hex(32))')" "$AGB" "$BASE/codigo/clientes.sh" > $BASE/agencia.env )
  fi
  chown root:centralag $BASE/agencia.env; chmod 640 $BASE/agencia.env
  cat > /etc/systemd/system/central-agencia.service <<EOF
[Unit]
Description=Site das agências (plano Agência)
After=network-online.target

[Service]
User=centralag
WorkingDirectory=$BASE/codigo
EnvironmentFile=$BASE/agencia.env
ExecStart=/usr/bin/python3 $BASE/codigo/agencia_servidor.py
Restart=always
RestartSec=5
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now central-agencia >/dev/null; systemctl restart central-agencia
}

nginx_agencia() {  # $1 apelido da agência, $2 domínio
  cat > /etc/nginx/sites-available/central-ag-$1 <<EOF
server {
    listen 80;
    server_name $2;
    location / {
        client_max_body_size 4m;
        proxy_pass http://127.0.0.1:8891;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_read_timeout 900s;
    }
}
EOF
  ln -sf /etc/nginx/sites-available/central-ag-$1 /etc/nginx/sites-enabled/central-ag-$1
  nginx -t -q; systemctl reload nginx
  if [[ -d /etc/letsencrypt/live/$2 ]]; then certbot --nginx --cert-name "$2" -d "$2" --keep-until-expiring --agree-tos -n --redirect -q --register-unsafely-without-email
  else certbot --nginx -d "$2" --agree-tos -n --redirect -q --register-unsafely-without-email; fi
}

agencia_de_cliente() {  # imprime a agência de um cliente (vazio se nenhuma)
  local c
  for c in $AGB/*/config.json; do
    [[ -f $c ]] || continue
    if python3 -c 'import json,sys; sys.exit(0 if sys.argv[2] in json.load(open(sys.argv[1])).get("canais",{}) else 1)' "$c" "$1"; then
      basename "$(dirname "$c")"
    fi
  done
  return 0
}

vinculo_canal() {  # $1 cliente, $2 agência, $3 aprovado|pendente|apagar: grava dados/agencia.json do canal (o painel lê)
  python3 - "$BASE/$1/dados" "$2" "$3" "$AGB/$2/config.json" "cl-$1" <<'PY'
import datetime as dt, fcntl, json, os, pwd, sys
pasta, ag, modo, cfgp, usuario = sys.argv[1:6]
os.makedirs(pasta, exist_ok=True)
arq = os.path.join(pasta, "agencia.json")
with open(os.path.join(pasta, ".trava"), "a") as tv:  # mesma trava do painel do canal
    fcntl.flock(tv, fcntl.LOCK_EX)
    if modo == "apagar":
        if os.path.exists(arq):
            os.remove(arq)
        sys.exit(0)
    try: c = json.load(open(cfgp, encoding="utf-8"))
    except Exception: c = {}
    try: v = json.load(open(arq, encoding="utf-8"))
    except Exception: v = {}
    if v.get("agencia_apelido") == ag and v.get("status") == "aprovado" and modo == "pendente":
        sys.exit(0)  # já aprovado por este canal: não pede de novo
    agora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    v = {"agencia_apelido": ag, "agencia": c.get("nome", ag), "agencia_dominio": c.get("dominio", ""), "pedido_em": agora,
         "status": modo, "nivel": "completo" if modo == "aprovado" else "leitura"}
    if modo == "aprovado":
        v.update(decidido_por="(criado pela agência)", decidido_em=agora)
    tmp = arq + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(v, f, ensure_ascii=False)
    try:
        u = pwd.getpwnam(usuario); os.chown(tmp, u.pw_uid, u.pw_gid)
    except KeyError:
        pass
    os.chmod(tmp, 0o600)
    os.replace(tmp, arq)
PY
}

aplicar_plano_canal() {  # $1 agência, $2 cliente: copia o teste/cortesia da agência para o canal
  local cfg=$AGB/$1/config.json e=$BASE/$2/.env cort ate
  cort=$(python3 -c 'import json,sys; print("1" if json.load(open(sys.argv[1])).get("cortesia") else "")' "$cfg")
  ate=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("teste_ate") or "")' "$cfg")
  if [[ -n "$cort" ]]; then def_env "$e" PAINEL_TESTE_ATE ""; def_env "$e" PAINEL_CORTESIA 1
  elif [[ -n "$ate" ]]; then def_env "$e" PAINEL_CORTESIA ""; def_env "$e" PAINEL_TESTE_ATE "$ate"
  else def_env "$e" PAINEL_CORTESIA ""; def_env "$e" PAINEL_TESTE_ATE ""; fi
}

ligar() { systemctl enable --now "central-mcp@$1" "central-painel@$1" >/dev/null; systemctl restart "central-mcp@$1" "central-painel@$1"; }

cmd=${1:-}
case "$cmd" in
criar)
  AP=${2:-}; DOM=${3:-}; NOME=${4:-Painel do canal}; CONTATO=${5:-}
  validar_apelido "$AP"
  [[ "$DOM" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || { echo "Uso: bash clientes.sh criar <apelido> <dominio> \"<Nome do painel>\" [contato]"; exit 1; }
  [[ ! -d $BASE/$AP ]] || { echo "Já existe um cliente '$AP'."; exit 1; }
  validar_texto "$NOME"; validar_texto "$CONTATO"
  [[ -n "$CONTATO" || ! -f $BASE/contato-padrao ]] || CONTATO=$(cat $BASE/contato-padrao)
  IP_VPS=$(curl -s4 https://api.ipify.org || true)
  IP_DNS=$(ip_do_dominio "$DOM")
  if [[ -n "$IP_VPS" && "$IP_DNS" != "$IP_VPS" ]]; then
    echo "O domínio $DOM aponta para '${IP_DNS:-nada}', mas a VPS é $IP_VPS. Crie o registro DNS tipo A e rode de novo."; exit 1
  fi
  mkdir -p $BASE; chmod 711 $BASE
  GW=$(google_web)
  garantir_venv
  garantir_unidades
  id "cl-$AP" &>/dev/null || useradd --system --home "$BASE/$AP" --shell /usr/sbin/nologin "cl-$AP"
  mkdir -p "$BASE/$AP"
  copiar_codigo "$BASE/$AP"
  P1=$(proxima_porta); P2=$((P1 + 1))
  while grep -qs "^PORT=$P2\$\|^PAINEL_PORTA=$P2\$" $BASE/*/.env /opt/youtube-mcp/.env; do P2=$((P2 + 1)); done
  SENHA=$(python3 -c 'import secrets; print(secrets.token_urlsafe(9))')
  umask 077
  cat > "$BASE/$AP/.env" <<EOF
MCP_TRANSPORTE=http
HOST=127.0.0.1
PORT=$P1
MCP_HOST_PUBLICO=$DOM
MCP_SEGREDO=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
$GW
PAINEL_NOME=$NOME
PAINEL_SENHA=$SENHA
PAINEL_CHAVE=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
PAINEL_PORTA=$P2
PAINEL_DADOS=$BASE/$AP/dados
PAINEL_TESTE_ATE=$(TZ=America/Sao_Paulo date -d "+$(( ${DIAS_TESTE:-30} - 1 )) days" +%F)
PAINEL_CONTATO=$CONTATO
PAINEL_GOOGLE_VOLTA=$(cat $BASE/google-volta 2>/dev/null || true)
EOF
  aplicar_meta "$BASE/$AP/.env"
  umask 022
  chown -R "cl-$AP:cl-$AP" "$BASE/$AP"; chmod 700 "$BASE/$AP"; chmod 600 "$BASE/$AP/.env"
  ligar "$AP"
  sleep 3
  systemctl is-active --quiet "central-painel@$AP" || { echo "O painel não subiu. Veja: journalctl -u central-painel@$AP -n 50"; exit 1; }
  nginx_cliente "$AP" "$DOM"
  SEG=$(grep '^MCP_SEGREDO=' "$BASE/$AP/.env" | cut -d= -f2-)
  echo
  echo "================================================================"
  echo " Cliente '$AP' criado."
  echo " Site:            https://$DOM/   (teste grátis até $(grep '^PAINEL_TESTE_ATE=' "$BASE/$AP/.env" | cut -d= -f2-))"
  echo " Senha comum:     $SENHA   (mande para o cliente; cada pessoa pode criar a sua depois)"
  echo " Conector Claude: https://$DOM/$SEG/mcp   (trate como senha)"
  echo
  if [[ ! -f $BASE/google-volta ]]; then
    echo " FALTA 1 PASSO no Google Cloud > Credenciais > seu cliente 'Aplicativo da Web' >"
    echo " URIs de redirecionamento autorizados > adicionar:"
    echo "   https://$DOM/api/google/volta"
  fi
  echo " O cliente entra no site e clica em 'Conectar canal do YouTube'."
  echo "================================================================"
  ;;
listar)
  printf '%-20s %-9s %-40s %-12s %s\n' APELIDO SITUAÇÃO SITE "TESTE ATÉ" CANAL
  for d in $BASE/*/; do
    [[ -f $d/.env ]] || continue
    ap=$(basename "$d")
    dom=$(grep '^MCP_HOST_PUBLICO=' "$d/.env" | cut -d= -f2-)
    st=$(systemctl is-active "central-painel@$ap" 2>/dev/null || true)
    canal=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("canal",""))' "$d/dados/conta_google.json" 2>/dev/null || echo "(não conectado)")
    teste=$(grep '^PAINEL_TESTE_ATE=' "$d/.env" | cut -d= -f2-); teste=${teste:-pagante}
    grep -q '^PAINEL_CORTESIA=1' "$d/.env" && teste=cortesia
    printf '%-20s %-9s %-40s %-12s %s\n' "$ap" "$st" "https://$dom/" "$teste" "$canal"
  done
  ;;
pausar)
  validar_apelido "${2:-}"; [[ -d $BASE/$2 ]] || { echo "Cliente não existe."; exit 1; }
  systemctl disable --now "central-mcp@$2" "central-painel@$2" >/dev/null
  echo "Cliente '$2' pausado (site e conector fora do ar; dados guardados). Para voltar: bash clientes.sh reativar $2"
  ;;
reativar)
  validar_apelido "${2:-}"; [[ -d $BASE/$2 ]] || { echo "Cliente não existe."; exit 1; }
  ligar "$2"; echo "Cliente '$2' no ar de novo."
  ;;
senha)
  validar_apelido "${2:-}"; [[ -f $BASE/$2/.env ]] || { echo "Cliente não existe."; exit 1; }
  S=$(python3 -c 'import secrets; print(secrets.token_urlsafe(9))')
  sed -i "s/^PAINEL_SENHA=.*/PAINEL_SENHA=$S/" "$BASE/$2/.env"
  systemctl restart "central-painel@$2"
  echo "Senha comum nova de '$2': $S"
  ;;
teste)
  validar_apelido "${2:-}"; [[ -f $BASE/$2/.env ]] || { echo "Cliente não existe."; exit 1; }
  [[ "${3:-}" =~ ^[0-9]{1,3}$ ]] || { echo "Uso: bash clientes.sh teste <apelido> <dias>"; exit 1; }
  ATE=$(TZ=America/Sao_Paulo date -d "+$(( $3 - 1 )) days" +%F)
  if grep -q '^PAINEL_TESTE_ATE=' "$BASE/$2/.env"; then sed -i "s/^PAINEL_TESTE_ATE=.*/PAINEL_TESTE_ATE=$ATE/" "$BASE/$2/.env"
  else echo "PAINEL_TESTE_ATE=$ATE" >> "$BASE/$2/.env"; fi
  sed -i '/^PAINEL_CORTESIA=/d' "$BASE/$2/.env"
  systemctl restart "central-mcp@$2" "central-painel@$2"
  echo "Teste de '$2' vai até $ATE (inclusive)."
  ;;
liberar)
  validar_apelido "${2:-}"; [[ -f $BASE/$2/.env ]] || { echo "Cliente não existe."; exit 1; }
  sed -i '/^PAINEL_TESTE_ATE=/d; /^PAINEL_CORTESIA=/d' "$BASE/$2/.env"
  systemctl restart "central-mcp@$2" "central-painel@$2"
  echo "Cliente '$2' liberado como pagante (sem prazo de teste)."
  ;;
cortesia)
  validar_apelido "${2:-}"; [[ -f $BASE/$2/.env ]] || { echo "Cliente não existe."; exit 1; }
  sed -i '/^PAINEL_TESTE_ATE=/d; /^PAINEL_CORTESIA=/d' "$BASE/$2/.env"
  echo "PAINEL_CORTESIA=1" >> "$BASE/$2/.env"
  systemctl restart "central-mcp@$2" "central-painel@$2"
  echo "Cliente '$2' com acesso de cortesia (grátis, sem prazo)."
  ;;
contato-padrao)
  validar_texto "${2:-}"; [[ -n "${2:-}" ]] || { echo "Uso: bash clientes.sh contato-padrao \"WhatsApp 62 9...\""; exit 1; }
  mkdir -p $BASE; chmod 711 $BASE
  printf '%s' "$2" > $BASE/contato-padrao
  for e in $BASE/*/.env; do
    [[ -f $e ]] || continue
    [[ "${3:-}" == todos ]] || ! grep -q '^PAINEL_CONTATO=.' "$e" || continue
    ap=$(basename "$(dirname "$e")")
    def_env "$e" PAINEL_CONTATO "$2"
    systemctl restart "central-painel@$ap" 2>/dev/null || true
    echo "  $ap: contato preenchido"
  done
  echo "Contato padrão salvo. Clientes novos já nascem com ele."
  ;;
contato)
  validar_apelido "${2:-}"; [[ -f $BASE/$2/.env ]] || { echo "Cliente não existe."; exit 1; }
  validar_texto "${3:-}"
  def_env "$BASE/$2/.env" PAINEL_CONTATO "${3:-}"
  systemctl restart "central-painel@$2"
  echo "Contato de '$2' atualizado."
  ;;
json)  # lista para o painel ADM
  python3 - "$BASE" <<'PY'
import json, os, subprocess, sys, glob
base = sys.argv[1]
def env(p):
    d = {}
    for l in open(p, encoding="utf-8"):
        k, s, v = l.rstrip("\n").partition("=")
        if s: d[k] = v
    return d
def lj(p, padrao):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return padrao
def sc(*a):
    return subprocess.run(["systemctl", *a], capture_output=True, text=True).stdout.strip()
out = []
for e in sorted(glob.glob(base + "/*/.env")):
    d = os.path.dirname(e); ap = os.path.basename(d); v = env(e)
    conta = lj(d + "/dados/conta_google.json", {})
    reg = lj(d + "/dados/registro.json", [])
    ultimo = next((r for r in reversed(reg) if r.get("acao") == "entrou no painel"), None)
    out.append({"apelido": ap, "dominio": v.get("MCP_HOST_PUBLICO", ""), "nome": v.get("PAINEL_NOME", ""),
        "contato": v.get("PAINEL_CONTATO", ""), "teste_ate": v.get("PAINEL_TESTE_ATE") or None,
        "cortesia": v.get("PAINEL_CORTESIA") == "1",
        "ativo": sc("is-enabled", f"central-painel@{ap}") == "enabled", "rodando": sc("is-active", f"central-painel@{ap}") == "active",
        "canal": conta.get("canal"), "conectado_em": conta.get("em"), "escrita": bool(conta.get("escrita")),
        "ultimo_acesso": ultimo and {"em": ultimo.get("em"), "autor": ultimo.get("autor")},
        "usuarios": len(lj(d + "/dados/usuarios.json", [])), "opinioes": len(lj(d + "/dados/opinioes.json", [])),
        "criado_em": int(os.stat(e).st_ctime)})
print(json.dumps({"clientes": out, "google_web": os.path.exists(base + "/google-web.env")}, ensure_ascii=False))
PY
  ;;
opinioes-json)
  python3 - "$BASE" <<'PY'
import json, os, sys, glob
out = []
for p in glob.glob(sys.argv[1] + "/*/dados/opinioes.json"):
    ap = os.path.basename(os.path.dirname(os.path.dirname(p)))
    try:
        for o in json.load(open(p, encoding="utf-8")):
            out.append({**o, "cliente": ap})
    except Exception:
        pass
out.sort(key=lambda o: o.get("em", ""), reverse=True)
print(json.dumps(out[:500], ensure_ascii=False))
PY
  ;;
tickets-json)  # chamados de suporte de todos os clientes
  python3 - "$BASE" <<'PY'
import json, os, sys, glob
out = []
for p in glob.glob(sys.argv[1] + "/*/dados/tickets.json"):
    ap = os.path.basename(os.path.dirname(os.path.dirname(p)))
    try:
        for t in json.load(open(p, encoding="utf-8")):
            out.append({**t, "cliente": ap})
    except Exception:
        pass
out.sort(key=lambda t: (t.get("status") == "fechado", t.get("atualizado_em", "")), reverse=False)
abertos = [t for t in out if t.get("status") != "fechado"]; fechados = [t for t in out if t.get("status") == "fechado"]
abertos.sort(key=lambda t: t.get("atualizado_em", ""), reverse=True); fechados.sort(key=lambda t: t.get("atualizado_em", ""), reverse=True)
print(json.dumps(abertos + fechados[:200], ensure_ascii=False))
PY
  ;;
ticket)  # ticket <apelido> <id> responder|fechar|reabrir [texto em base64]   (usado pelo painel ADM)
  validar_apelido "${2:-}"; [[ -f $BASE/$2/.env ]] || { echo "Cliente não existe."; exit 1; }
  [[ "${3:-}" =~ ^[a-f0-9]{16}$ ]] || { echo "Chamado inválido."; exit 1; }
  [[ "${4:-}" =~ ^(responder|fechar|reabrir)$ ]] || { echo "Ação inválida."; exit 1; }
  python3 - "$BASE/$2/dados" "$3" "$4" "${5:-}" <<'PY'
import base64, datetime as dt, fcntl, json, os, sys
pasta, id_, acao, b64 = sys.argv[1:5]
texto = base64.b64decode(b64.encode()).decode("utf-8").strip()[:4000] if b64 else ""
if acao == "responder" and not texto:
    sys.exit("Escreva a resposta.")
arq = os.path.join(pasta, "tickets.json")
st = os.stat(pasta)
with open(os.path.join(pasta, ".trava"), "a") as tv:  # mesma trava do painel do cliente
    fcntl.flock(tv, fcntl.LOCK_EX)
    l = json.load(open(arq, encoding="utf-8"))
    agora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    t = next((x for x in l if x.get("id") == id_), None)
    if not t:
        sys.exit("Chamado não encontrado.")
    if acao == "responder":
        t["msgs"].append({"de": "suporte", "autor": "Suporte", "texto": texto, "em": agora}); t["status"] = "respondido"
    else:
        t["status"] = "fechado" if acao == "fechar" else "aberto"
    t["atualizado_em"] = agora
    tmp = arq + ".adm.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(l, f, ensure_ascii=False)
    os.chown(tmp, st.st_uid, st.st_gid); os.chmod(tmp, 0o600)
    os.replace(tmp, arq)
print(json.dumps({"ok": True, "item": t}, ensure_ascii=False))
PY
  ;;
info)  # senha comum e URL do conector (o ADM mostra só quando pedem)
  validar_apelido "${2:-}"; [[ -f $BASE/$2/.env ]] || { echo "Cliente não existe."; exit 1; }
  python3 - "$BASE/$2/.env" <<'PY'
import json, sys
v = dict(l.rstrip("\n").split("=", 1) for l in open(sys.argv[1], encoding="utf-8") if "=" in l)
dom = v.get("MCP_HOST_PUBLICO", "")
print(json.dumps({"senha": v.get("PAINEL_SENHA", ""), "conector": f"https://{dom}/{v.get('MCP_SEGREDO','')}/mcp",
                  "redirect": v.get("PAINEL_GOOGLE_VOLTA") or f"https://{dom}/api/google/volta",
                  "central": bool(v.get("PAINEL_GOOGLE_VOLTA")), "site": f"https://{dom}/"}))
PY
  ;;
google-web)
  [[ "${2:-}" =~ ^[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com$ ]] || { echo "ID do cliente inválido (termina em .apps.googleusercontent.com)."; exit 1; }
  [[ "${3:-}" =~ ^[A-Za-z0-9_-]{10,80}$ ]] || { echo "Chave secreta inválida."; exit 1; }
  mkdir -p $BASE; chmod 711 $BASE
  umask 077
  printf 'GOOGLE_CLIENT_ID=%s\nGOOGLE_CLIENT_SECRET=%s\n' "$2" "$3" > $BASE/google-web.env
  echo "ID do Google salvo. Vale para os clientes criados daqui em diante."
  ;;
meta-app)
  [[ "${2:-}" =~ ^[0-9]{5,25}$ ]] || { echo "Uso: bash clientes.sh meta-app <ID do app> <chave secreta> [ig|fb] [ID da configuração]  (ID do app: só números)"; exit 1; }
  [[ "${3:-}" =~ ^[a-f0-9]{32}$ ]] || { echo "Chave secreta inválida (32 letras/números; Meta > app > Configurações do app > Básico)."; exit 1; }
  MODO=""; CONF=""
  for a in "${@:4}"; do  # ig/fb e o ID da configuração, em qualquer ordem
    case "$a" in ig|fb) MODO=$a ;; *[!0-9]*|"") echo "Não entendi '$a': use ig (entra pelo Instagram) ou fb (pelo Facebook)."; exit 1 ;; *) CONF=$a ;; esac
  done
  [[ -n "$MODO" ]] || { [[ -n "$CONF" ]] && MODO=fb || MODO=ig; }
  [[ "$MODO" == ig ]] && CONF=""
  [[ -z "$CONF" || "$CONF" =~ ^[0-9]{5,25}$ ]] || { echo "ID da configuração inválido (só números)."; exit 1; }
  mkdir -p $BASE; chmod 711 $BASE
  ( umask 077; printf 'IG_APP_ID=%s\nIG_APP_SECRET=%s\nIG_LOGIN=%s\nIG_CONFIG_ID=%s\n' "$2" "$3" "$MODO" "$CONF" > $BASE/meta-app.env )
  for d in $BASE/*/; do
    [[ -f $d/.env ]] || continue
    ap=$(basename "$d")
    aplicar_meta "$d/.env"
    systemctl restart "central-painel@$ap" 2>/dev/null || true
    echo "  cliente $ap: botão do Instagram ligado"
  done
  if [[ -f /opt/youtube-mcp/.env && ! -f /opt/youtube-mcp/MIGRADO ]]; then
    aplicar_meta /opt/youtube-mcp/.env
    systemctl restart youtube-painel 2>/dev/null || true
    echo "  painel antigo (/opt/youtube-mcp): botão do Instagram ligado"
  fi
  echo
  echo "Login pelo: $([[ $MODO == ig ]] && echo Instagram || echo Facebook)"
  echo "Cadastre UMA vez no app da Meta (URL de redirecionamento do login):"
  v=$(ig_volta); echo "   ${v:-https://<dominio-do-cliente>/api/instagram/volta  (sem painel ADM: uma por cliente)}"
  ;;
adm-instalar)
  DOM=${2:-}
  [[ "$DOM" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || { echo "Uso: bash clientes.sh adm-instalar adm.seudominio.com.br"; exit 1; }
  IP_VPS=$(curl -s4 https://api.ipify.org || true)
  IP_DNS=$(ip_do_dominio "$DOM")
  if [[ -n "$IP_VPS" && "$IP_DNS" != "$IP_VPS" ]]; then
    echo "O domínio $DOM aponta para '${IP_DNS:-nada}', mas a VPS é $IP_VPS. Crie o registro DNS tipo A e rode de novo."; exit 1
  fi
  mkdir -p $BASE; chmod 711 $BASE
  instalar_codigo_central
  id centraladm &>/dev/null || useradd --system --home $BASE/adm-dados --shell /usr/sbin/nologin centraladm
  mkdir -p $BASE/adm-dados; chown centraladm:centraladm $BASE/adm-dados; chmod 700 $BASE/adm-dados
  echo "centraladm ALL=(root) NOPASSWD: /usr/bin/bash $BASE/codigo/clientes.sh *" > /etc/sudoers.d/central-adm.tmp
  chmod 440 /etc/sudoers.d/central-adm.tmp
  visudo -cf /etc/sudoers.d/central-adm.tmp >/dev/null && mv /etc/sudoers.d/central-adm.tmp /etc/sudoers.d/central-adm
  if [[ ! -f $BASE/adm.env ]]; then
    while true; do
      read -rsp "Escolha a senha do painel ADM (mínimo 10 caracteres): " AS; echo
      [[ ${#AS} -ge 10 && "$AS" != *[\"\'\\\$\`]* ]] && break
      echo "  Pelo menos 10 caracteres, sem aspas, \$, crase nem barra invertida."
    done
    umask 077
    printf 'ADMIN_SENHA=%s\nADMIN_CHAVE=%s\nADMIN_PORTA=8890\nADMIN_DADOS=%s\nADMIN_CLIENTES=%s\n' \
      "$AS" "$(python3 -c 'import secrets; print(secrets.token_hex(32))')" "$BASE/adm-dados" "$BASE/codigo/clientes.sh" > $BASE/adm.env
    umask 022
  fi
  chown root:centraladm $BASE/adm.env; chmod 640 $BASE/adm.env
  cat > /etc/systemd/system/central-adm.service <<EOF
[Unit]
Description=Painel ADM dos clientes
After=network-online.target

[Service]
User=centraladm
WorkingDirectory=$BASE/codigo
EnvironmentFile=$BASE/adm.env
ExecStart=/usr/bin/python3 $BASE/codigo/admin_servidor.py
Restart=always
RestartSec=5
ProtectHome=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now central-adm >/dev/null; systemctl restart central-adm
  cat > /etc/nginx/sites-available/central-adm <<EOF
server {
    listen 80;
    server_name $DOM;
    location / {
        client_max_body_size 1m;
        proxy_pass http://127.0.0.1:8890;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_read_timeout 600s;
    }
}
EOF
  ln -sf /etc/nginx/sites-available/central-adm /etc/nginx/sites-enabled/central-adm
  nginx -t -q; systemctl reload nginx
  if [[ -d /etc/letsencrypt/live/$DOM ]]; then certbot --nginx --cert-name "$DOM" -d "$DOM" --keep-until-expiring --agree-tos -n --redirect -q --register-unsafely-without-email
  else certbot --nginx -d "$DOM" --agree-tos -n --redirect -q --register-unsafely-without-email; fi
  printf 'https://%s/google/volta' "$DOM" > $BASE/google-volta
  aplicar_volta_central
  echo "Painel ADM no ar: https://$DOM/"
  echo "Cadastre UMA vez no Google Cloud (cliente 'Aplicativo da Web' > URIs de redirecionamento):"
  echo "   https://$DOM/google/volta"
  echo "Depois disso, cliente novo não precisa de URI própria."
  if [[ -f $BASE/meta-app.env ]]; then echo "No app da Meta (URIs de redirecionamento do OAuth): https://$DOM/instagram/volta"; fi
  ;;
site-instalar)  # página pública do produto (página inicial, privacidade, termos), sem painel nem login
  DOM=${2:-}; shift 2 2>/dev/null || shift $#; EXTRAS=("$@")   # domínios extras, ex.: japax01.com.br www.japax01.com.br
  for d in "$DOM" "${EXTRAS[@]}"; do
    [[ "$d" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || { echo "Uso: bash clientes.sh site-instalar central.seudominio.com.br [outros domínios, ex.: seudominio.com.br www.seudominio.com.br]"; exit 1; }
  done
  instalar_codigo_central
  copiar_site
  printf '%s' "$DOM" > $BASE/site-dominio
  # Só usa os domínios extras que já apontam para esta VPS (senão o Let's Encrypt recusa todos).
  MEUS_IPS=" $(hostname -I 2>/dev/null) $(curl -4 -s --max-time 5 https://api.ipify.org 2>/dev/null || true) "
  OK=()
  for d in "${EXTRAS[@]}"; do
    ipd=$(getent ahostsv4 "$d" | awk 'NR==1{print $1}' || true)
    if [[ -n "$ipd" && "$MEUS_IPS" == *" $ipd "* ]]; then OK+=("$d")
    else echo "AVISO: $d não aponta para esta VPS (DNS: ${ipd:-sem registro}). Crie um registro A para ele e rode de novo. Pulando."; fi
  done
  escrever_site_nginx() {
    cat > /etc/nginx/sites-available/central-site <<NGX
server {
    listen 80;
    server_name $*;
    root $BASE/site;
    location = / { try_files /inicio.html =404; }
    location / { try_files \$uri =404; }
    location /api/ { return 404; }
}
NGX
    ln -sf /etc/nginx/sites-available/central-site /etc/nginx/sites-enabled/central-site
    nginx -t -q; systemctl reload nginx
  }
  escrever_site_nginx "$DOM" "${OK[@]}"
  if [[ ${#OK[@]} -gt 0 ]]; then
    ARGS=(-d "$DOM"); for d in "${OK[@]}"; do ARGS+=(-d "$d"); done
    if ! certbot --nginx --cert-name "$DOM" "${ARGS[@]}" --expand --agree-tos -n --redirect -q --register-unsafely-without-email; then
      echo "AVISO: o certificado com os domínios extras falhou. Deixando só $DOM no ar."
      OK=(); escrever_site_nginx "$DOM"
    fi
  fi
  if [[ ${#OK[@]} -eq 0 ]]; then
    if [[ -d /etc/letsencrypt/live/$DOM ]]; then certbot --nginx --cert-name "$DOM" -d "$DOM" --keep-until-expiring --agree-tos -n --redirect -q --register-unsafely-without-email
    else certbot --nginx -d "$DOM" --agree-tos -n --redirect -q --register-unsafely-without-email; fi
  fi
  for d in "${OK[@]}"; do echo "Também em: https://$d/"; done
  echo "Site público no ar: https://$DOM/  (privacidade: https://$DOM/privacidade.html, termos: https://$DOM/termos.html)"
  ;;
opinioes)
  for d in $BASE/*/; do
    ap=$(basename "$d")
    [[ -z "${2:-}" || "$2" == "$ap" ]] || continue
    [[ -f $d/dados/opinioes.json ]] || continue
    echo "===== $ap"
    python3 - "$d/dados/opinioes.json" <<'PY'
import json, sys
for o in json.load(open(sys.argv[1])):
    nota = "-" if o.get("nota") is None else o["nota"]
    print(f"{o.get('em','')[:16].replace('T',' ')}  {o.get('autor','?')}  nota {nota}  (aba {o.get('aba') or '-'})")
    if o.get("texto"):
        print("   " + o["texto"].replace("\n", "\n   "))
PY
  done
  ;;
migrar-ultra)
  # O painel original do Ultra vira um cliente igual aos outros. Mantém o mesmo domínio, o mesmo caminho
  # secreto do conector (MCP_SEGREDO), a senha comum, a chave dos cookies (ninguém precisa entrar de novo),
  # os tokens do Google e toda a pasta dados/ (usuários, recados, avaliações, envios).
  # A pasta antiga /opt/youtube-mcp fica guardada como cópia de segurança.
  AP=${2:-ultra}; ANT=/opt/youtube-mcp
  validar_apelido "$AP"
  [[ -f $ANT/.env ]] || { echo "Não achei $ANT/.env: o painel antigo não está instalado nesta VPS."; exit 1; }
  [[ ! -f $ANT/MIGRADO ]] || { echo "O Ultra já foi migrado para o cliente '$(cat $ANT/MIGRADO)'."; exit 1; }
  [[ ! -d $BASE/$AP ]] || { echo "Já existe um cliente '$AP'. Escolha outro apelido: bash clientes.sh migrar-ultra <apelido>"; exit 1; }
  DOM=$(grep '^MCP_HOST_PUBLICO=' $ANT/.env | cut -d= -f2-)
  [[ -n "$DOM" ]] || { echo "O .env antigo não tem MCP_HOST_PUBLICO."; exit 1; }
  echo "==> Migrando o painel do Ultra ($DOM) para o cliente '$AP'"
  mkdir -p $BASE; chmod 711 $BASE
  garantir_venv
  garantir_unidades
  id "cl-$AP" &>/dev/null || useradd --system --home "$BASE/$AP" --shell /usr/sbin/nologin "cl-$AP"
  mkdir -p "$BASE/$AP"
  copiar_codigo "$BASE/$AP"
  echo "  parando o painel antigo (o site fica fora do ar por alguns segundos)"
  systemctl stop youtube-mcp youtube-painel
  rm -rf "$BASE/$AP/dados"; cp -a $ANT/dados "$BASE/$AP/dados"
  P1=$(proxima_porta); P2=$((P1 + 1))
  while grep -qs "^PORT=$P2\$\|^PAINEL_PORTA=$P2\$" $BASE/*/.env $ANT/.env; do P2=$((P2 + 1)); done
  umask 077
  cp $ANT/.env "$BASE/$AP/.env"
  E="$BASE/$AP/.env"
  def_env "$E" PORT "$P1"
  def_env "$E" PAINEL_PORTA "$P2"
  def_env "$E" PAINEL_DADOS "$BASE/$AP/dados"
  def_env "$E" PAINEL_TESTE_ATE ""
  def_env "$E" PAINEL_CORTESIA 1
  grep -q '^PAINEL_NOME=' "$E" || def_env "$E" PAINEL_NOME "Central Ultra"
  grep -q '^PAINEL_CONTATO=' "$E" || [[ ! -f $BASE/contato-padrao ]] || def_env "$E" PAINEL_CONTATO "$(cat $BASE/contato-padrao)"
  umask 022
  chown -R "cl-$AP:cl-$AP" "$BASE/$AP"; chmod 700 "$BASE/$AP"; chmod 600 "$E"
  ligar "$AP"
  sleep 3
  if ! systemctl is-active --quiet "central-painel@$AP" || ! systemctl is-active --quiet "central-mcp@$AP"; then
    echo "O cliente novo não subiu. Voltando para o painel antigo."
    systemctl disable --now "central-mcp@$AP" "central-painel@$AP" >/dev/null 2>&1 || true
    systemctl start youtube-mcp youtube-painel
    echo "Veja o erro: journalctl -u central-painel@$AP -n 50"; exit 1
  fi
  systemctl disable youtube-mcp youtube-painel >/dev/null 2>&1 || true
  rm -f /etc/nginx/sites-enabled/youtube-mcp
  nginx_cliente "$AP" "$DOM"
  echo "$AP" > $ANT/MIGRADO
  # o backup diário não precisa mais guardar a pasta antiga
  [[ ! -f /usr/local/sbin/backup-painel.sh ]] || sed -i 's|^tar -czf "$DEST/dados-$DIA.tar.gz".*-C /opt/youtube-mcp dados$|[[ -f /opt/youtube-mcp/MIGRADO ]] \|\| &|' /usr/local/sbin/backup-painel.sh
  SEG=$(grep '^MCP_SEGREDO=' "$E" | cut -d= -f2-)
  COD=$(curl -s -o /dev/null -w '%{http_code}' "https://$DOM/" || true)
  echo
  echo "================================================================"
  echo " Ultra migrado para o cliente '$AP' (cortesia, sem prazo)."
  echo " Site:            https://$DOM/   (respondeu $COD)"
  echo " Senha, usuários, recados e avaliações: os mesmos de antes."
  echo " Conector Claude: o mesmo de antes (https://$DOM/$SEG/mcp)."
  echo " A pasta antiga $ANT ficou guardada. Se algo der errado:"
  echo "   bash clientes.sh desfazer-migracao $AP"
  echo "================================================================"
  ;;
desfazer-migracao)
  AP=${2:-ultra}; ANT=/opt/youtube-mcp
  validar_apelido "$AP"
  [[ -f $ANT/MIGRADO && -d $BASE/$AP ]] || { echo "Não há migração do Ultra para '$AP' para desfazer."; exit 1; }
  DOM=$(grep '^MCP_HOST_PUBLICO=' "$BASE/$AP/.env" | cut -d= -f2-)
  systemctl disable --now "central-mcp@$AP" "central-painel@$AP" >/dev/null
  # o que mudou no cliente depois da migração volta para a pasta antiga
  rm -rf $ANT/dados; cp -a "$BASE/$AP/dados" $ANT/dados
  chown -R ytmcp:ytmcp $ANT
  rm -f /etc/nginx/sites-enabled/central-$AP
  ln -sf /etc/nginx/sites-available/youtube-mcp /etc/nginx/sites-enabled/youtube-mcp
  nginx -t -q && systemctl reload nginx
  certbot --nginx --cert-name "$DOM" -d "$DOM" --keep-until-expiring --agree-tos -n --redirect -q --register-unsafely-without-email || true
  systemctl enable --now youtube-mcp youtube-painel >/dev/null
  rm -f $ANT/MIGRADO
  mv "$BASE/$AP" "$BASE/.desfeito-$AP-$(date +%Y%m%d%H%M)"
  echo "Ultra de volta no painel antigo (https://$DOM/). A cópia do cliente ficou em $BASE/.desfeito-$AP-*."
  ;;
agencia-instalar)
  agencia_instalar; echo "Serviço das agências no ar (porta 8891)."
  ;;
agencia-criar)
  AG=${2:-}; DOM=${3:-}; NOME=${4:-}; LIM=${5:-5}; DCAN=${6:-}
  validar_agencia "$AG"
  [[ "$DOM" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ && -n "$NOME" ]] || { echo "Uso: bash clientes.sh agencia-criar <apelido> <dominio> \"<Nome da agência>\" [limite] [dominio-dos-canais]"; exit 1; }
  validar_texto "$NOME"
  [[ "$LIM" =~ ^[0-9]{1,3}$ && $LIM -ge 1 ]] || { echo "Limite de canais inválido."; exit 1; }
  [[ -n "$DCAN" ]] || DCAN=${DOM#*.}
  [[ "$DCAN" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || { echo "Domínio dos canais inválido."; exit 1; }
  [[ ! -f $AGB/$AG/config.json ]] || { echo "Já existe uma agência '$AG'."; exit 1; }
  IP_VPS=$(curl -s4 https://api.ipify.org || true)
  IP_DNS=$(ip_do_dominio "$DOM")
  if [[ -n "$IP_VPS" && "$IP_DNS" != "$IP_VPS" ]]; then
    echo "O domínio $DOM aponta para '${IP_DNS:-nada}', mas a VPS é $IP_VPS. Crie o registro DNS tipo A e rode de novo."; exit 1
  fi
  agencia_instalar
  mkdir -p "$AGB/$AG"; chown root:centralag "$AGB/$AG"; chmod 2770 "$AGB/$AG"
  ATE=$(TZ=America/Sao_Paulo date -d "+$(( ${DIAS_TESTE:-30} - 1 )) days" +%F)
  CONT=$(cat $BASE/contato-padrao 2>/dev/null || true)
  TOK=$(ag_py "$AG" '
c.update(apelido=A[0], dominio=A[1], nome=A[2], limite=int(A[3]), dominio_canais=A[4], teste_ate=A[5], contato=A[6], canais={}, criado_em=dt.date.today().isoformat())
tok = secrets.token_urlsafe(24)
d["membros"] = [{"id": secrets.token_hex(8), "nome": "", "email": "", "papel": "dono", "canais": "todos", "v": 0,
                 "criado_em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "convite": tok, "convite_ate": int(time.time()) + 14 * 86400}]
d.setdefault("marca", {})
print(tok)
' "$AG" "$DOM" "$NOME" "$LIM" "$DCAN" "$ATE" "$CONT")
  chown root:centralag "$AGB/$AG/.trava"; chmod 660 "$AGB/$AG/.trava"
  nginx_agencia "$AG" "$DOM"
  echo
  echo "================================================================"
  echo " Agência '$AG' criada (teste grátis até $ATE, até $LIM canais)."
  echo " Site da agência: https://$DOM/"
  echo " Link do dono (vale 14 dias; ele cria e-mail e senha):"
  echo "   https://$DOM/convite/$TOK"
  echo " Canais novos criados pelo site: <apelido>.$DCAN"
  echo " Pôr um cliente que já existe: bash clientes.sh agencia-ligar $AG <cliente>"
  echo "================================================================"
  ;;
agencia-pedir)
  AG=${2:-}; DOM=$(printf '%s' "${3:-}" | tr 'A-Z' 'a-z' | sed -E 's#^https?://##; s#/.*$##')
  ag_existe "$AG"
  [[ "$DOM" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || { echo "Endereço do canal inválido (ex.: canal.japax01.com.br)."; exit 1; }
  AP=""
  for e in $BASE/*/.env; do
    [[ -f $e ]] || continue
    if grep -qx "MCP_HOST_PUBLICO=$DOM" "$e"; then AP=$(basename "$(dirname "$e")"); break; fi
  done
  [[ -n "$AP" ]] || { echo "Não achei nenhum painel da Central com o endereço $DOM."; exit 1; }
  read -r LIM USADOS JA < <(python3 -c 'import json,sys; c=json.load(open(sys.argv[1])); k=c.get("canais") or {}; print(int(c.get("limite") or 5), len(k), 1 if sys.argv[2] in k else 0)' "$AGB/$AG/config.json" "$AP")
  [[ $JA == 1 || $USADOS -lt $LIM ]] || { echo "A agência já usa os $LIM canais do plano."; exit 1; }
  OUTRA=$(agencia_de_cliente "$AP")  # não conta para a agência qual outra agência cuida do canal
  [[ -z "$OUTRA" || "$OUTRA" == "$AG" ]] || { echo "Este canal não está aceitando pedidos de agência agora."; exit 1; }
  bash "$0" agencia-ligar "$AG" "$AP" >&2
  echo "$AP"
  ;;
agencia-ligar)
  AG=${2:-}; AP=${3:-}; MODO=pendente; [[ "${4:-}" == aprovado ]] && MODO=aprovado
  ag_existe "$AG"; validar_apelido "$AP"; [[ -f $BASE/$AP/.env ]] || { echo "Cliente '$AP' não existe."; exit 1; }
  OUTRA=$(agencia_de_cliente "$AP")
  [[ -z "$OUTRA" || "$OUTRA" == "$AG" ]] || { echo "O cliente '$AP' já está na agência '$OUTRA'. Tire de lá antes: bash clientes.sh agencia-desligar $OUTRA $AP"; exit 1; }
  CH=$(env_de "$AP" PAINEL_AGENCIA_CHAVE)
  [[ -n "$CH" ]] || CH=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
  def_env "$BASE/$AP/.env" PAINEL_AGENCIA_CHAVE "$CH"
  ag_py "$AG" 'c.setdefault("canais", {})[A[0]] = {"porta": int(A[1]), "chave": A[2], "dominio": A[3], "nome": A[4]}' \
    "$AP" "$(env_de "$AP" PAINEL_PORTA)" "$CH" "$(env_de "$AP" MCP_HOST_PUBLICO)" "$(env_de "$AP" PAINEL_NOME)"
  vinculo_canal "$AP" "$AG" "$MODO"
  systemctl restart "central-painel@$AP" 2>/dev/null || true
  if [[ $MODO == aprovado ]]; then echo "Cliente '$AP' agora aparece na agência '$AG' (acesso completo)."
  else echo "Pedido enviado: '$AP' aparece na agência '$AG' quando o canal aprovar no painel dele."; fi
  ;;
agencia-desligar)
  AG=${2:-}; AP=${3:-}
  ag_existe "$AG"; validar_apelido "$AP"
  ag_py "$AG" '
c.get("canais", {}).pop(A[0], None)
for m in d.get("membros", []):
    if isinstance(m.get("canais"), list) and A[0] in m["canais"]: m["canais"].remove(A[0])
' "$AP"
  if [[ -f $BASE/$AP/.env ]]; then
    def_env "$BASE/$AP/.env" PAINEL_AGENCIA_CHAVE ""; vinculo_canal "$AP" "$AG" apagar
    systemctl restart "central-painel@$AP" 2>/dev/null || true
  fi
  echo "Cliente '$AP' saiu da agência '$AG' (o painel dele continua no ar)."
  ;;
agencia-novo-canal)
  AG=${2:-}; NOME=${3:-}
  ag_existe "$AG"
  [[ ${#NOME} -ge 2 ]] || { echo "Diga o nome do canal."; exit 1; }
  validar_texto "$NOME"
  read -r LIM USADOS DCAN < <(python3 -c 'import json,sys; c=json.load(open(sys.argv[1])); print(int(c.get("limite") or 5), len(c.get("canais") or {}), c.get("dominio_canais") or "-")' "$AGB/$AG/config.json")
  [[ $USADOS -lt $LIM ]] || { echo "A agência já usa os $LIM canais do plano."; exit 1; }
  [[ "$DCAN" != "-" ]] || { echo "A agência não tem domínio para canais novos (agencia-dominio-canais)."; exit 1; }
  BASEAP=$(python3 -c '
import re, sys, unicodedata
s = unicodedata.normalize("NFKD", sys.argv[1]).encode("ascii", "ignore").decode().lower()
s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:20].strip("-")
print(s if len(s) >= 2 else "canal")' "$NOME")
  AP=$BASEAP; N=2
  while [[ -d $BASE/$AP || "$AP" =~ ^(codigo|venv|adm|adm-dados|agencias|site)$ ]]; do AP="$BASEAP-$N"; N=$((N + 1)); done
  CONT=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("contato",""))' "$AGB/$AG/config.json")
  bash "$0" criar "$AP" "$AP.$DCAN" "$NOME" "$CONT" >&2
  aplicar_plano_canal "$AG" "$AP"
  bash "$0" agencia-ligar "$AG" "$AP" aprovado >&2
  systemctl restart "central-mcp@$AP" 2>/dev/null || true
  echo "$AP"
  ;;
agencia-limite)
  ag_existe "${2:-}"; [[ "${3:-}" =~ ^[0-9]{1,3}$ && $3 -ge 1 ]] || { echo "Uso: bash clientes.sh agencia-limite <agencia> <n>"; exit 1; }
  ag_py "$2" 'c["limite"] = int(A[0])' "$3"; echo "Agência '$2' pode ter até $3 canais."
  ;;
agencia-dominio-canais)
  ag_existe "${2:-}"
  [[ "${3:-}" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || { echo "Uso: bash clientes.sh agencia-dominio-canais <agencia> <dominio>"; exit 1; }
  ag_py "$2" 'c["dominio_canais"] = A[0]' "$3"; echo "Canais novos da agência '$2': <apelido>.$3"
  ;;
agencia-plano)
  AG=${2:-}; ag_existe "$AG"
  case "${3:-}" in
    teste) [[ "${4:-}" =~ ^[0-9]{1,3}$ ]] || { echo "Uso: bash clientes.sh agencia-plano <agencia> teste <dias>"; exit 1; }
           ATE=$(TZ=America/Sao_Paulo date -d "+$(( $4 - 1 )) days" +%F); ag_py "$AG" 'c["teste_ate"] = A[0]; c.pop("cortesia", None)' "$ATE"; MSG="teste até $ATE" ;;
    cortesia) ag_py "$AG" 'c["cortesia"] = True; c.pop("teste_ate", None)'; MSG="cortesia sem prazo" ;;
    liberar) ag_py "$AG" 'c.pop("cortesia", None); c.pop("teste_ate", None)'; MSG="pagante" ;;
    *) echo "Uso: bash clientes.sh agencia-plano <agencia> teste <dias>|cortesia|liberar"; exit 1 ;;
  esac
  for AP in $(python3 -c 'import json,sys; print(" ".join(json.load(open(sys.argv[1])).get("canais",{})))' "$AGB/$AG/config.json"); do
    [[ -f $BASE/$AP/.env ]] || continue
    aplicar_plano_canal "$AG" "$AP"
    if systemctl is-enabled --quiet "central-painel@$AP" 2>/dev/null; then systemctl restart "central-mcp@$AP" "central-painel@$AP"; fi
  done
  echo "Agência '$AG' e seus canais: $MSG."
  ;;
agencia-convite)
  ag_existe "${2:-}"
  ag_py "$2" '
dono = next((m for m in d.get("membros", []) if m.get("papel") == "dono"), None)
if not dono:
    dono = {"id": secrets.token_hex(8), "nome": "", "email": "", "papel": "dono", "canais": "todos", "v": 0}
    d.setdefault("membros", []).append(dono)
dono["convite"] = secrets.token_urlsafe(24); dono["convite_ate"] = int(time.time()) + 7 * 86400
print("https://" + c["dominio"] + "/convite/" + dono["convite"])
'
  ;;
agencia-json)
  python3 - "$AGB" <<'PY'
import glob, json, os, sys
out = []
def st(ap):  # situação do pedido no canal (o canal aprova no painel dele)
    try: v = json.load(open(os.path.join(os.path.dirname(sys.argv[1]), ap, "dados", "agencia.json"), encoding="utf-8"))
    except Exception: return "aprovado"
    return v.get("status", "aprovado") + ("" if v.get("status") != "aprovado" else ":" + v.get("nivel", ""))
for p in sorted(glob.glob(sys.argv[1] + "/*/config.json")):
    try: c = json.load(open(p, encoding="utf-8"))
    except Exception: continue
    try: d = json.load(open(os.path.join(os.path.dirname(p), "dados.json"), encoding="utf-8"))
    except Exception: d = {}
    ms = d.get("membros", [])
    out.append({"apelido": os.path.basename(os.path.dirname(p)), "nome": c.get("nome"), "dominio": c.get("dominio"), "limite": c.get("limite"),
                "dominio_canais": c.get("dominio_canais"), "teste_ate": c.get("teste_ate"), "cortesia": bool(c.get("cortesia")),
                "canais": [{"apelido": k, "nome": v.get("nome"), "dominio": v.get("dominio"), "situacao": st(k)} for k, v in (c.get("canais") or {}).items()],
                "pessoas": len(ms), "dono_ativo": any(m.get("papel") == "dono" and m.get("hash") for m in ms),
                "dono": next((m.get("email") for m in ms if m.get("papel") == "dono" and m.get("email")), ""), "criado_em": c.get("criado_em")})
print(json.dumps({"agencias": out}, ensure_ascii=False))
PY
  ;;
agencia-listar)
  for c in $AGB/*/config.json; do
    [[ -f $c ]] || continue
    python3 - "$c" <<'PY'
import json, sys
c = json.load(open(sys.argv[1]))
pl = "cortesia" if c.get("cortesia") else ("teste até " + c["teste_ate"] if c.get("teste_ate") else "pagante")
print(f'{c.get("apelido")}  https://{c.get("dominio")}/  {len(c.get("canais") or {})}/{c.get("limite")} canais  {pl}')
for k, v in (c.get("canais") or {}).items():
    print(f'   - {k}  {v.get("nome")}  https://{v.get("dominio")}/')
PY
  done
  ;;
atualizar)
  [[ -d $BASE ]] || exit 0
  if [[ -f /etc/systemd/system/central-adm.service ]]; then
    instalar_codigo_central
    systemctl restart central-adm
  fi
  if [[ -d $BASE/site ]]; then
    instalar_codigo_central
    copiar_site
  fi
  if [[ -f /etc/systemd/system/central-agencia.service ]]; then
    agencia_instalar
    # logo da agência agora vai até 3 MB: sobe o limite do nginx dos sites de agência já criados
    for f in /etc/nginx/sites-available/central-ag-*; do
      [[ -f $f ]] && sed -i 's/client_max_body_size 1m;/client_max_body_size 4m;/' "$f"
    done
    nginx -t -q 2>/dev/null && systemctl reload nginx 2>/dev/null || true
  fi
  garantir_venv
  garantir_unidades
  for d in $BASE/*/; do
    [[ -f $d/.env ]] || continue
    ap=$(basename "$d")
    copiar_codigo "$d"
    chown -R "cl-$ap:cl-$ap" "$d"
    aplicar_volta_central "$ap"
    aplicar_meta "$d/.env"
    if systemctl is-enabled --quiet "central-painel@$ap" 2>/dev/null; then
      systemctl restart "central-mcp@$ap" "central-painel@$ap"
    fi
    echo "  cliente $ap atualizado"
  done
  ;;
*)
  sed -n 2,40p "$0"; exit 1
  ;;
esac
