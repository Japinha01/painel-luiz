"""Rode UMA vez no computador do dono do canal: abre o navegador, ele entra na conta
do Google do canal e autoriza só leitura. Grava token.json ao lado deste arquivo.

    python autorizar.py           -> leitura das métricas (MCP e painel)
    python autorizar.py --escrita -> permissão de ESCRITA do site do painel: enviar/agendar vídeos
                                     e responder/apagar comentários; ler vídeos do Drive para enviar (--upload também funciona)
"""
import json, secrets, sys, threading, time, urllib.parse, webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from comum import ESCOPOS, TOKEN, ler_cliente, post_form

PORTA = 8765
UPLOAD = "--upload" in sys.argv or "--escrita" in sys.argv
if UPLOAD:
    ESCOPOS = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.force-ssl",
               "https://www.googleapis.com/auth/drive.readonly"]  # Drive: o MCP pega vídeos de uma pasta para enviar
cli = ler_cliente()
estado = secrets.token_urlsafe(16)
redirect = f"http://127.0.0.1:{PORTA}/"
codigo = {}


class Volta(BaseHTTPRequestHandler):
    def do_GET(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if q.get("state", [""])[0] == estado and "code" in q:
            codigo["v"] = q["code"][0]
            msg = "Pronto! Pode fechar esta aba e voltar ao terminal."
        else:
            msg = "Algo deu errado: " + q.get("error", ["resposta inesperada"])[0]
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
        self.wfile.write(f"<h2>{msg}</h2>".encode())

    def log_message(self, *a):
        pass


srv = HTTPServer(("127.0.0.1", PORTA), Volta)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
    "client_id": cli["client_id"], "redirect_uri": redirect, "response_type": "code",
    "scope": " ".join(ESCOPOS), "access_type": "offline", "prompt": "consent", "state": estado,
})
def colar_endereco():
    """Plano B: se o navegador cair em "não é possível acessar esse site", a pessoa cola o endereço aqui."""
    while "v" not in codigo:
        try:
            linha = input().strip()
        except EOFError:
            return
        q = urllib.parse.parse_qs(urllib.parse.urlparse(linha).query)
        if q.get("state", [""])[0] == estado and "code" in q:
            codigo["v"] = q["code"][0]
        elif linha:
            print("Esse endereço não é desta autorização. Cole o endereço completo que começa com http://127.0.0.1:8765/?state=")


print("Abrindo o navegador. Se não abrir, cole este link:\n", url)
print("\nDeixe esta janela aberta até o fim. Se o navegador mostrar \"não é possível acessar esse site\",")
print("copie o endereço inteiro da barra do navegador, cole aqui e aperte Enter.\n")
webbrowser.open(url)
threading.Thread(target=colar_endereco, daemon=True).start()
while "v" not in codigo:
    time.sleep(0.5)
srv.shutdown()
t = post_form("https://oauth2.googleapis.com/token", {
    "code": codigo["v"], "client_id": cli["client_id"], "client_secret": cli["client_secret"],
    "redirect_uri": redirect, "grant_type": "authorization_code",
})
if "refresh_token" not in t:
    raise SystemExit("O Google não devolveu refresh_token. Remova o acesso do app em myaccount.google.com/permissions e rode de novo.")
if UPLOAD:
    print("\nPermissão de escrita autorizada. Na VPS, acrescente esta linha em /opt/youtube-mcp/.env")
    print("(se já existir uma linha YT_UPLOAD_REFRESH_TOKEN, pode apagá-la):")
    print("  YT_ESCRITA_REFRESH_TOKEN=" + t["refresh_token"])
    print("e rode: systemctl restart youtube-mcp youtube-painel")
    raise SystemExit(0)
TOKEN.write_text(json.dumps({"refresh_token": t["refresh_token"], "access_token": t["access_token"],
                             "expira_em": time.time() + int(t.get("expires_in", 3600))}, indent=2))
print(f"\ntoken.json salvo em {TOKEN}. Guarde-o como senha: dá leitura das métricas do canal.")
print("\nPara a VPS, estes são os 3 valores que o instalar.sh vai pedir:")
print("  GOOGLE_CLIENT_ID     =", cli["client_id"])
print("  GOOGLE_CLIENT_SECRET =", cli["client_secret"])
print("  YT_REFRESH_TOKEN     =", t["refresh_token"])
