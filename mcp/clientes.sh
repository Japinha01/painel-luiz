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
#   bash clientes.sh opinioes [apelido]                               mostra as opiniões deixadas no site
#
# <apelido>: letras minúsculas, números e hífen (ex.: contabil-silva). <dominio>: ex.: silva.seudominio.com.br
# Antes do primeiro cliente: crie no Google Cloud um "ID do cliente OAuth" do tipo **Aplicativo da Web**
# (README, seção F). O script pede o ID e a chave secreta uma vez e guarda em /opt/central/google-web.env.
set -euo pipefail

BASE=/opt/central
[[ $EUID -eq 0 ]] || { echo "Rode como root (ou com sudo)."; exit 1; }
cd "$(dirname "$0")"
ARQS=(comum.py servidor.py painel_servidor.py cidades_br.json requirements.txt)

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
    certbot install --nginx --cert-name "$dom" -n --redirect -q
  else
    # a conta do Let's Encrypt já existe (criada pelo instalar.sh), então o e-mail é opcional aqui
    if [[ -n "${EMAIL_CERT:-}" ]]; then certbot --nginx -d "$dom" -m "$EMAIL_CERT" --agree-tos -n --redirect -q
    else certbot --nginx -d "$dom" --agree-tos -n --redirect -q --register-unsafely-without-email; fi
  fi
}

validar_apelido() {
  [[ "${1:-}" =~ ^[a-z0-9][a-z0-9-]{1,23}$ ]] || { echo "Apelido inválido: use 2 a 24 letras minúsculas, números ou hífen."; exit 1; }
}

ligar() { systemctl enable --now "central-mcp@$1" "central-painel@$1" >/dev/null; systemctl restart "central-mcp@$1" "central-painel@$1"; }

cmd=${1:-}
case "$cmd" in
criar)
  AP=${2:-}; DOM=${3:-}; NOME=${4:-Painel do canal}
  validar_apelido "$AP"
  [[ -n "$DOM" ]] || { echo "Uso: bash clientes.sh criar <apelido> <dominio> \"<Nome do painel>\""; exit 1; }
  [[ ! -d $BASE/$AP ]] || { echo "Já existe um cliente '$AP'."; exit 1; }
  [[ "$NOME" != *[\"\'\\\$\`]* ]] || { echo "O nome do painel não pode ter aspas, \$, \` nem barra invertida."; exit 1; }
  IP_VPS=$(curl -s4 https://api.ipify.org || true)
  IP_DNS=$(getent ahostsv4 "$DOM" | awk 'NR==1{print $1}' || true)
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
EOF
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
  echo " FALTA 1 PASSO no Google Cloud > Credenciais > seu cliente 'Aplicativo da Web' >"
  echo " URIs de redirecionamento autorizados > adicionar:"
  echo "   https://$DOM/api/google/volta"
  echo " Depois o cliente entra no site e clica em 'Conectar canal do YouTube'."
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
  systemctl restart "central-mcp@$2" "central-painel@$2"
  echo "Teste de '$2' vai até $ATE (inclusive)."
  ;;
liberar)
  validar_apelido "${2:-}"; [[ -f $BASE/$2/.env ]] || { echo "Cliente não existe."; exit 1; }
  sed -i '/^PAINEL_TESTE_ATE=/d' "$BASE/$2/.env"
  systemctl restart "central-mcp@$2" "central-painel@$2"
  echo "Cliente '$2' liberado (sem prazo de teste)."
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
atualizar)
  [[ -d $BASE ]] || exit 0
  garantir_venv
  garantir_unidades
  for d in $BASE/*/; do
    [[ -f $d/.env ]] || continue
    ap=$(basename "$d")
    copiar_codigo "$d"
    chown -R "cl-$ap:cl-$ap" "$d"
    if systemctl is-enabled --quiet "central-painel@$ap" 2>/dev/null; then
      systemctl restart "central-mcp@$ap" "central-painel@$ap"
    fi
    echo "  cliente $ap atualizado"
  done
  ;;
*)
  sed -n 2,19p "$0"; exit 1
  ;;
esac
