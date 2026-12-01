"""Painel ADM: gerencia os clientes (criar, pausar, prazo do teste, senha, opiniões) pelo navegador.

Roda como o usuário sem privilégios `centraladm`. Tudo que mexe na VPS passa pelo clientes.sh,
chamado com `sudo -n` (o sudoers só libera esse script). Instale com: bash clientes.sh adm-instalar <dominio>

Variáveis (ficam em /opt/central/adm.env):
    ADMIN_SENHA     senha de entrada
    ADMIN_CHAVE     texto aleatório que assina o login
    ADMIN_PORTA     porta local (padrão 8890)
    ADMIN_BANCO_URL Postgres da Central (usuário central_adm): registro de ações do ADM
    ADMIN_DADOS     pasta do registro antigo (só se não houver banco)
    ADMIN_CLIENTES  caminho do clientes.sh (padrão /opt/central/codigo/clientes.sh)
"""
import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import banco

AQUI = Path(__file__).resolve().parent
PAGINA = AQUI / "admin" / "index.html"
SENHA = os.environ.get("ADMIN_SENHA", "")
CHAVE = os.environ.get("ADMIN_CHAVE", "").encode()
PORTA = int(os.environ.get("ADMIN_PORTA", 8890))
HOST = os.environ.get("ADMIN_HOST", "127.0.0.1")
DADOS = Path(os.environ.get("ADMIN_DADOS", AQUI / "adm-dados"))
SCRIPT = os.environ.get("ADMIN_CLIENTES", "/opt/central/codigo/clientes.sh")
BANCO_URL = os.environ.get("ADMIN_BANCO_URL", "")
_db = None


def db() -> banco.Banco:
    global _db
    if _db is None:
        _db = banco.Banco(BANCO_URL)
    return _db


COMANDO = os.environ.get("ADMIN_COMANDO")  # só para testes locais: roda o script sem sudo
COOKIE = "adm_sessao"
SESSAO_HORAS = 12

RE_AP = re.compile(r"^[a-z0-9][a-z0-9-]{1,23}$")
RE_DOM = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
RE_TXT = re.compile(r"^[^\"'\\$`\n\r]{0,80}$")
_falhas: dict = {}
_trava = threading.Lock()


class Erro(Exception):
    def __init__(self, codigo, msg):
        super().__init__(msg)
        self.codigo, self.msg = codigo, msg


def script(*args, timeout=300) -> str:
    """Roda o clientes.sh (como root, via sudo) e devolve a saída; erro vira mensagem para a tela."""
    base = COMANDO.split() if COMANDO else ["sudo", "-n", "/usr/bin/bash", SCRIPT]
    try:
        r = subprocess.run([*base, *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise Erro(504, "Demorou demais. Confira na VPS com: bash clientes.sh listar")
    saida = (r.stdout or "").strip()
    if r.returncode != 0:
        linhas = (saida + "\n" + (r.stderr or "")).strip().splitlines()
        raise Erro(400, linhas[-1] if linhas else "Falhou.")
    return saida


def script_json(*args):
    try:
        return json.loads(script(*args))
    except json.JSONDecodeError:
        raise Erro(500, "Resposta inesperada do clientes.sh.")


def registrar(acao, alvo, ip):
    if BANCO_URL:
        db().executar("INSERT INTO registro_adm (acao, alvo, ip) VALUES (%s, %s, %s)", (str(acao)[:200], str(alvo)[:200], str(ip)[:60]))
        return
    DADOS.mkdir(parents=True, exist_ok=True)
    p = DADOS / "registro.json"
    with _trava:
        try:
            l = json.loads(p.read_text("utf-8"))
        except Exception:
            l = []
        l.append({"em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "acao": acao, "alvo": alvo, "ip": ip})
        p.write_text(json.dumps(l[-2000:], ensure_ascii=False), "utf-8")


def assinar():
    corpo = base64.urlsafe_b64encode(json.dumps({"e": int(time.time()) + SESSAO_HORAS * 3600}).encode()).decode()
    return corpo + "." + hmac.new(CHAVE, corpo.encode(), hashlib.sha256).hexdigest()


def sessao_ok(v):
    try:
        corpo, sig = v.rsplit(".", 1)
        if not hmac.compare_digest(sig, hmac.new(CHAVE, corpo.encode(), hashlib.sha256).hexdigest()):
            return False
        return json.loads(base64.urlsafe_b64decode(corpo))["e"] > time.time()
    except Exception:
        return False


class Adm(BaseHTTPRequestHandler):
    server_version = "adm"
    sys_version = ""

    def log_message(self, *a):
        pass

    def ip(self):
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def responder(self, codigo, obj=None, cab=None, bruto=None, tipo="application/json; charset=utf-8"):
        corpo = bruto if bruto is not None else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(codigo)
        for k, v in {"Content-Type": tipo, "Content-Length": str(len(corpo)), "X-Content-Type-Options": "nosniff",
                     "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
                     "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'",
                     **(cab or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(corpo)

    def logado(self):
        for parte in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = parte.strip().partition("=")
            if k == COOKIE and sessao_ok(v):
                return True
        return False

    def corpo(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0:
            raise Erro(400, "Tamanho do envio inválido.")
        if n > 20000:
            raise Erro(413, "Grande demais.")
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            raise Erro(400, "JSON inválido.")

    def do_GET(self):
        self.rotear("GET")

    def do_POST(self):
        self.rotear("POST")

    def rotear(self, metodo):
        url = urllib.parse.urlparse(self.path)
        partes = [p for p in url.path.split("/") if p]
        try:
            if not partes:
                return self.responder(200, bruto=PAGINA.read_bytes(), tipo="text/html; charset=utf-8")
            if partes == ["google", "volta"] and metodo == "GET":
                return self.google_volta(url.query)
            if partes == ["instagram", "volta"] and metodo == "GET":
                return self.google_volta(url.query, "/api/instagram/volta")
            if partes[0] != "api":
                raise Erro(404, "Não encontrado.")
            if metodo == "POST" and self.headers.get("X-Adm") != "1":
                raise Erro(403, "Pedido recusado.")
            if partes[1:] == ["entrar"] and metodo == "POST":
                return self.entrar()
            if not self.logado():
                raise Erro(401, "Entre com a senha do ADM.")
            return self.api(metodo, partes[1:])
        except Erro as e:
            self.responder(e.codigo, {"erro": e.msg})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001
            print("erro:", repr(e), flush=True)
            self.responder(500, {"erro": "Erro interno no ADM."})

    def google_volta(self, query, destino="/api/google/volta"):
        """URI única do Google (e do app da Meta) para todos os clientes: repassa a resposta ao site do cliente escrito no state."""
        q = urllib.parse.parse_qs(query)
        host = (q.get("state", [""])[0]).partition("~")[0].lower()
        dominios = {c.get("dominio") for c in script_json("json").get("clientes", [])}
        if not RE_DOM.match(host) or host not in dominios:
            raise Erro(400, "Endereço de volta desconhecido.")
        self.send_response(302)
        self.send_header("Location", f"https://{host}{destino}?{query}")
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()

    def entrar(self):
        ip, agora = self.ip(), time.time()
        recentes = [t for t in _falhas.get(ip, []) if agora - t < 900]
        if len(recentes) >= 5:
            raise Erro(429, "Muitas tentativas. Espere 15 minutos.")
        if not hmac.compare_digest(str(self.corpo().get("senha", "")).encode(), SENHA.encode()):
            _falhas[ip] = recentes + [agora]
            time.sleep(1)
            raise Erro(401, "Senha errada.")
        _falhas.pop(ip, None)
        registrar("entrou no ADM", "", ip)
        ck = f"{COOKIE}={assinar()}; Path=/; Max-Age={SESSAO_HORAS * 3600}; HttpOnly; Secure; SameSite=Strict"
        self.responder(200, {"ok": True}, {"Set-Cookie": ck})

    def api(self, metodo, p):
        ip = self.ip()
        if p == ["sair"] and metodo == "POST":
            return self.responder(200, {"ok": True}, {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Strict"})
        if p == ["clientes"] and metodo == "GET":
            return self.responder(200, script_json("json"))
        if p == ["opinioes"] and metodo == "GET":
            return self.responder(200, {"itens": script_json("opinioes-json")})
        if p == ["tickets"] and metodo == "GET":
            return self.responder(200, {"itens": script_json("tickets-json")})
        if len(p) == 4 and p[0] == "tickets" and RE_AP.match(p[1]) and re.match(r"^[a-f0-9]{16}$", p[2]) and metodo == "POST":
            ap, id_, acao = p[1], p[2], p[3]
            if acao not in ("responder", "fechar", "reabrir"):
                raise Erro(404, "Não encontrado.")
            texto = str(self.corpo().get("texto", "")).strip()[:4000] if acao == "responder" else ""
            if acao == "responder" and not texto:
                raise Erro(400, "Escreva a resposta.")
            saida = script("ticket", ap, id_, acao, base64.b64encode(texto.encode()).decode() if texto else "")
            registrar({"responder": "respondeu chamado", "fechar": "fechou chamado", "reabrir": "reabriu chamado"}[acao], ap, ip)
            try:
                return self.responder(200, json.loads(saida))
            except json.JSONDecodeError:
                return self.responder(200, {"ok": True})
        if p == ["registro"] and metodo == "GET":
            if BANCO_URL:
                l = [{"em": r["em"].isoformat(timespec="seconds"), "acao": r["acao"], "alvo": r["alvo"], "ip": r["ip"]}
                     for r in db().todos("SELECT em, acao, alvo, ip FROM registro_adm ORDER BY n DESC LIMIT 300")]
                return self.responder(200, {"itens": l})
            try:
                l = json.loads((DADOS / "registro.json").read_text("utf-8"))
            except Exception:
                l = []
            return self.responder(200, {"itens": l[::-1][:300]})
        if p == ["google"] and metodo == "POST":
            d = self.corpo()
            saida = script("google-web", str(d.get("id", "")).strip(), str(d.get("segredo", "")).strip())
            registrar("configurou o Google", "", ip)
            return self.responder(200, {"ok": True, "msg": saida})
        if p == ["agencias"] and metodo == "GET":
            return self.responder(200, script_json("agencia-json"))
        if p == ["agencias"] and metodo == "POST":
            d = self.corpo()
            ag, dom = str(d.get("apelido", "")).strip(), str(d.get("dominio", "")).strip().lower()
            nome, dcan = str(d.get("nome", "")).strip(), str(d.get("dominio_canais", "")).strip().lower()
            lim = d.get("limite", 5)
            if not RE_AP.match(ag):
                raise Erro(400, "Apelido: 2 a 24 letras minúsculas, números ou hífen.")
            if not RE_DOM.match(dom) or (dcan and not RE_DOM.match(dcan)):
                raise Erro(400, "Domínio inválido.")
            if not nome or not RE_TXT.match(nome):
                raise Erro(400, "Nome: até 80 letras, sem aspas, $, crase ou barra invertida.")
            if not isinstance(lim, int) or not 1 <= lim <= 200:
                raise Erro(400, "Limite: de 1 a 200 canais.")
            saida = script("agencia-criar", ag, dom, nome, str(lim), *([dcan] if dcan else []), timeout=600)
            registrar("criou agência", f"{ag} ({dom})", ip)
            if d.get("cortesia") is True:
                script("agencia-plano", ag, "cortesia")
            link = next((l.strip() for l in saida.splitlines() if "/convite/" in l), "")
            return self.responder(200, {"ok": True, "link": link})
        if len(p) == 3 and p[0] == "agencias" and RE_AP.match(p[1]) and metodo == "POST":
            ag, acao = p[1], p[2]
            d = self.corpo()
            if acao in ("ligar", "desligar"):
                ap = str(d.get("cliente", ""))
                if not RE_AP.match(ap):
                    raise Erro(400, "Escolha o cliente.")
                saida = script("agencia-" + acao, ag, ap)
                acao = f"{acao} {ap}"
            elif acao == "limite":
                n = d.get("limite")
                if not isinstance(n, int) or not 1 <= n <= 200:
                    raise Erro(400, "Limite: de 1 a 200 canais.")
                saida = script("agencia-limite", ag, str(n))
            elif acao == "plano":
                tipo = d.get("tipo")
                if tipo == "teste":
                    dias = d.get("dias")
                    if not isinstance(dias, int) or not 1 <= dias <= 365:
                        raise Erro(400, "Dias: de 1 a 365.")
                    saida = script("agencia-plano", ag, "teste", str(dias))
                elif tipo in ("cortesia", "liberar"):
                    saida = script("agencia-plano", ag, tipo)
                else:
                    raise Erro(400, "Plano inválido.")
                acao = f"plano {tipo}"
            elif acao == "convite":
                saida = script("agencia-convite", ag)
                registrar("link do dono da agência", ag, ip)
                return self.responder(200, {"ok": True, "link": saida.splitlines()[-1] if saida else ""})
            else:
                raise Erro(404, "Ação desconhecida.")
            registrar("agência: " + acao, ag, ip)
            return self.responder(200, {"ok": True, "msg": saida.splitlines()[-1] if saida else "Feito."})
        if p == ["clientes"] and metodo == "POST":
            d = self.corpo()
            ap, dom = str(d.get("apelido", "")).strip(), str(d.get("dominio", "")).strip().lower()
            nome, contato = str(d.get("nome", "")).strip() or "Painel do canal", str(d.get("contato", "")).strip()
            if not RE_AP.match(ap):
                raise Erro(400, "Apelido: 2 a 24 letras minúsculas, números ou hífen.")
            if not RE_DOM.match(dom):
                raise Erro(400, "Domínio inválido.")
            if not RE_TXT.match(nome) or not RE_TXT.match(contato):
                raise Erro(400, "Nome e contato: até 80 letras, sem aspas, $, crase ou barra invertida.")
            script("criar", ap, dom, nome, contato, timeout=600)
            registrar("criou cliente", f"{ap} ({dom})", ip)
            if d.get("cortesia") is True:
                script("cortesia", ap)
                registrar("cortesia", ap, ip)
            return self.responder(200, {"ok": True, "info": script_json("info", ap)})
        if len(p) == 3 and p[0] == "clientes" and RE_AP.match(p[1]) and metodo == "POST":
            ap, acao = p[1], p[2]
            d = self.corpo()
            if acao == "info":
                registrar("viu senha/conector", ap, ip)
                return self.responder(200, script_json("info", ap))
            if acao in ("pausar", "reativar", "liberar", "senha", "cortesia"):
                saida = script(acao, ap)
            elif acao == "teste":
                dias = d.get("dias")
                if not isinstance(dias, int) or not 1 <= dias <= 365:
                    raise Erro(400, "Dias: de 1 a 365.")
                saida = script("teste", ap, str(dias))
                acao = f"teste {dias} dias"
            elif acao == "contato":
                contato = str(d.get("contato", "")).strip()
                if not RE_TXT.match(contato):
                    raise Erro(400, "Contato: até 80 letras, sem aspas, $, crase ou barra invertida.")
                saida = script("contato", ap, contato)
            else:
                raise Erro(404, "Ação desconhecida.")
            registrar(acao, ap, ip)
            return self.responder(200, {"ok": True, "msg": saida.splitlines()[-1] if saida else "Feito."})
        raise Erro(404, "Não encontrado.")


def main():
    if len(SENHA) < 10 or len(CHAVE) < 32:
        raise SystemExit("Defina ADMIN_SENHA (10+ caracteres) e ADMIN_CHAVE (32+ caracteres).")
    srv = ThreadingHTTPServer((HOST, PORTA), Adm)
    srv.daemon_threads = True
    print(f"ADM em http://{HOST}:{PORTA}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
