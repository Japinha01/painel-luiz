#!/usr/bin/env bash
# Instala o MCP do YouTube e o site do painel numa VPS Ubuntu/Debian, como serviços fixos, com HTTPS.
# O site fica na raiz do domínio (com senha) e o MCP fica escondido no caminho secreto.
# Uso (como root, dentro da pasta do projeto):
#   bash instalar.sh mcp.seudominio.com.br seu@email.com
# Pode rodar de novo para atualizar o código: ele mantém o .env e o segredo.
set -euo pipefail

DOMINIO="${1:-}"; EMAIL="${2:-}"
if [[ -z "$DOMINIO" || -z "$EMAIL" ]]; then
  echo "Uso: bash instalar.sh mcp.seudominio.com.br seu@email.com"; exit 1
fi
[[ $EUID -eq 0 ]] || { echo "Rode como root (ou com sudo)."; exit 1; }
cd "$(dirname "$0")"
for f in comum.py servidor.py painel_servidor.py instagram.py banco.py cidades_br.json requirements.txt painel/index.html painel/app.js painel/mapa_brasil.js; do [[ -f $f ]] || { echo "Falta $f nesta pasta."; exit 1; }; done

# Depois de "clientes.sh migrar-ultra", o Ultra é um cliente em /opt/central: não reinstala o painel antigo,
# só atualiza os clientes (o atalho atualizar-painel continua funcionando igual).
if [[ -f /opt/youtube-mcp/MIGRADO ]]; then
  echo "==> O painel do Ultra agora é o cliente '$(cat /opt/youtube-mcp/MIGRADO)'. Atualizando os painéis dos clientes."
  bash ./clientes.sh atualizar
  echo "Pronto: https://$DOMINIO/"
  exit 0
fi

APP=/opt/youtube-mcp
PORTA=8811
PORTA_PAINEL=8812
USUARIO=ytmcp

echo "==> 1/7 Conferindo se as portas 80/443 já têm outro servidor web"
OCUPA=$(ss -ltnpH '( sport = :80 or sport = :443 )' 2>/dev/null | grep -v nginx || true)
if [[ -n "$OCUPA" ]]; then
  echo
  echo "As portas 80/443 já estão sendo usadas por outro programa (não é o nginx):"
  echo "$OCUPA"
  echo
  echo "Isso é comum em VPS com modelo pronto (n8n/Traefik, OpenLiteSpeed, Coolify, EasyPanel...)."
  echo "Não vou mexer para não derrubar o que já roda aí. Mande essa mensagem para o Claude"
  echo "que ele te passa o jeito certo de encaixar o MCP nesse servidor."
  exit 1
fi

echo "==> 2/7 Instalando Python, nginx e certbot"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip nginx certbot python3-certbot-nginx curl >/dev/null
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || { echo "Precisa de Python 3.10+ (Ubuntu 22.04 ou mais novo)."; exit 1; }

echo "==> 3/7 Copiando o código para $APP"
id "$USUARIO" &>/dev/null || useradd --system --home "$APP" --shell /usr/sbin/nologin "$USUARIO"
mkdir -p "$APP"
cp comum.py servidor.py painel_servidor.py instagram.py banco.py cidades_br.json requirements.txt "$APP"/
mkdir -p "$APP/painel" "$APP/dados"
cp -r painel/. "$APP/painel/"
python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q --upgrade pip
"$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"

echo "==> 4/7 Credenciais do Google"
if [[ ! -f "$APP/.env" ]]; then
  echo "Cole os 3 valores que o autorizar.py mostrou no seu computador:"
  read -rp "  GOOGLE_CLIENT_ID: " CID
  read -rp "  GOOGLE_CLIENT_SECRET: " CSEC
  read -rp "  YT_REFRESH_TOKEN: " RTOK
  SEGREDO=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
  umask 077
  cat > "$APP/.env" <<EOF
MCP_TRANSPORTE=http
HOST=127.0.0.1
PORT=$PORTA
MCP_HOST_PUBLICO=$DOMINIO
MCP_SEGREDO=$SEGREDO
GOOGLE_CLIENT_ID=$CID
GOOGLE_CLIENT_SECRET=$CSEC
YT_REFRESH_TOKEN=$RTOK
EOF
else
  echo "  .env já existe, mantendo (apague $APP/.env para trocar as credenciais)."
  sed -i "s/^MCP_HOST_PUBLICO=.*/MCP_HOST_PUBLICO=$DOMINIO/" "$APP/.env"
fi
if ! grep -q '^PAINEL_SENHA=' "$APP/.env"; then
  echo "Escolha a senha do site do painel (quem for ver o canal usa a mesma; mínimo 8 caracteres):"
  while true; do
    read -rsp "  Senha do painel: " PSENHA; echo
    [[ ${#PSENHA} -ge 8 && "$PSENHA" != *[\\\"\']* ]] && break
    echo "  Precisa ter pelo menos 8 caracteres e não pode ter aspas nem barra invertida."
  done
  {
    echo "PAINEL_SENHA=$PSENHA"
    echo "PAINEL_CHAVE=$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
    echo "PAINEL_PORTA=$PORTA_PAINEL"
    echo "PAINEL_DADOS=$APP/dados"
  } >> "$APP/.env"
fi
chown -R "$USUARIO":"$USUARIO" "$APP"
chmod 600 "$APP/.env"
SEGREDO=$(grep '^MCP_SEGREDO=' "$APP/.env" | cut -d= -f2-)

echo "==> 5/7 Criando o serviço (liga sozinho quando a VPS reinicia)"
cat > /etc/systemd/system/youtube-mcp.service <<EOF
[Unit]
Description=MCP do YouTube (metricas do canal)
After=network-online.target
Wants=network-online.target

[Service]
User=$USUARIO
WorkingDirectory=$APP
EnvironmentFile=$APP/.env
ExecStart=$APP/.venv/bin/python $APP/servidor.py
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$APP
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
cat > /etc/systemd/system/youtube-painel.service <<EOF
[Unit]
Description=Site do painel do canal
After=network-online.target youtube-mcp.service
Wants=network-online.target

[Service]
User=$USUARIO
WorkingDirectory=$APP
EnvironmentFile=$APP/.env
ExecStart=$APP/.venv/bin/python $APP/painel_servidor.py
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$APP
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
chown -R "$USUARIO":"$USUARIO" "$APP"

# backup diário da pasta dados/ (avaliações, recados, usuários, registro), guarda os últimos 14 dias
mkdir -p /var/backups/youtube-painel
chmod 700 /var/backups/youtube-painel
cat > /usr/local/sbin/backup-painel.sh <<'EOF'
#!/usr/bin/env bash
# Guarda dados/ do painel do Ultra e de cada cliente (/opt/central/*) por 14 dias.
set -u
DEST=/var/backups/youtube-painel
DIA=$(date +%F)
[[ -f /opt/youtube-mcp/MIGRADO ]] || tar -czf "$DEST/dados-$DIA.tar.gz" --exclude=envios --exclude=envios-mcp -C /opt/youtube-mcp dados
for d in /opt/central/*/dados; do
  [[ -d $d ]] || continue
  ap=$(basename "$(dirname "$d")")
  tar -czf "$DEST/cliente-$ap-$DIA.tar.gz" --exclude=envios --exclude=envios-mcp -C "$(dirname "$d")" dados
done
find "$DEST" -name "*.tar.gz" -mtime +14 -delete
EOF
chmod 700 /usr/local/sbin/backup-painel.sh
cat > /etc/systemd/system/youtube-painel-backup.service <<EOF
[Unit]
Description=Backup diario dos dados do painel

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/backup-painel.sh
EOF
cat > /etc/systemd/system/youtube-painel-backup.timer <<EOF
[Unit]
Description=Backup diario dos dados do painel

[Timer]
OnCalendar=*-*-* 04:30:00
Persistent=true

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now youtube-painel-backup.timer >/dev/null
for s in youtube-mcp youtube-painel; do
  systemctl enable --now $s >/dev/null
  systemctl restart $s
done
sleep 3
systemctl is-active --quiet youtube-mcp || { echo "O MCP não subiu. Veja: journalctl -u youtube-mcp -n 50"; exit 1; }
systemctl is-active --quiet youtube-painel || { echo "O site do painel não subiu. Veja: journalctl -u youtube-painel -n 50"; exit 1; }

echo "==> 6/7 Configurando o nginx para $DOMINIO"
cat > /etc/nginx/sites-available/youtube-mcp <<EOF
server {
    listen 80;
    server_name $DOMINIO;

    # MCP: só no caminho secreto
    location /$SEGREDO/ {
        proxy_pass http://127.0.0.1:$PORTA;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header Connection "";
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 300s;
    }

    # envio de vídeos do agendador (arquivos grandes, sem guardar na memória do nginx)
    location /api/agendamentos {
        client_max_body_size 4096m;
        proxy_request_buffering off;
        proxy_pass http://127.0.0.1:$PORTA_PAINEL;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }

    # site do painel
    location / {
        client_max_body_size 10m;
        proxy_pass http://127.0.0.1:$PORTA_PAINEL;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_read_timeout 300s;
    }
}
EOF
ln -sf /etc/nginx/sites-available/youtube-mcp /etc/nginx/sites-enabled/youtube-mcp
nginx -t -q
systemctl reload nginx

echo "==> 7/7 Certificado HTTPS (Let's Encrypt)"
IP_VPS=$(curl -s4 https://api.ipify.org || true)
IP_DNS=$(getent ahostsv4 "$DOMINIO" | awk 'NR==1{print $1}' || true)
if [[ -n "$IP_VPS" && "$IP_DNS" != "$IP_VPS" ]]; then
  echo
  echo "O domínio $DOMINIO aponta para '${IP_DNS:-nada}', mas o IP desta VPS é $IP_VPS."
  echo "Crie um registro DNS tipo A:  ${DOMINIO%%.*}  ->  $IP_VPS"
  echo "Espere alguns minutos e rode este script de novo (ele continua de onde parou)."
  exit 1
fi
if [[ -d "/etc/letsencrypt/live/$DOMINIO" ]]; then
  certbot install --nginx --cert-name "$DOMINIO" -n --redirect -q   # certificado já existe: só reaplica no nginx novo
else
  certbot --nginx -d "$DOMINIO" -m "$EMAIL" --agree-tos -n --redirect -q
fi

if [[ -d /opt/central ]]; then
  echo "==> Atualizando os painéis dos clientes"
  bash ./clientes.sh atualizar
fi

URL="https://$DOMINIO/$SEGREDO/mcp"
echo
echo "==> Testando"
if curl -s -X POST "$URL" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"teste","version":"1"}}}' | grep -q '"result"'; then
  echo "Tudo certo! O MCP está no ar."
else
  echo "O serviço subiu mas o teste falhou. Veja: journalctl -u youtube-mcp -n 50"
fi
COD=$(curl -s -o /dev/null -w '%{http_code}' "https://$DOMINIO/")
[[ "$COD" == "200" ]] && echo "Site do painel no ar: https://$DOMINIO/" || echo "O site respondeu $COD. Veja: journalctl -u youtube-painel -n 50"
echo
echo "================================================================"
echo " URL do conector (trate como senha):"
echo " $URL"
echo
echo " No claude.ai: Configurações > Conectores > Adicionar conector"
echo " personalizado > cole a URL acima."
echo "================================================================"
