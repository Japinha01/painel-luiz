"""Site das agências (plano Agência): um login para vários canais.

Um único serviço atende todas as agências; a agência é escolhida pelo endereço (Host) do pedido.
Cada canal continua sendo um cliente normal do clientes.sh (/opt/central/<apelido>); aqui só ficam
a lista de canais da agência, a equipe e a marca.

Os dados ficam no Postgres da Central (banco.py), com o usuário de banco central_agencia:
    agencias, agencia_canais   escritos pelo clientes.sh (root); aqui só se lê (e muda a marca)
    membros, membro_canais     equipe de cada agência (senha em hash), escrita por este serviço

Roda como o usuário sem privilégios `centralag`. Pedir e tirar canal passam pelo clientes.sh com `sudo -n`
(o sudoers só libera agencia-pedir e agencia-desligar). A agência NÃO cria canais: isso é só pelo ADM. Instale com: bash clientes.sh agencia-instalar

Variáveis (ficam em /opt/central/agencia.env):
    AGENCIA_CHAVE     texto aleatório que assina o login
    AGENCIA_PORTA     porta local (padrão 8891)
    AGENCIA_BANCO_URL endereço do Postgres (usuário central_agencia)
    AGENCIA_CLIENTES  caminho do clientes.sh (padrão /opt/central/codigo/clientes.sh)
"""
import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import banco

AQUI = Path(__file__).resolve().parent
PAGINA = AQUI / "agencia" / "index.html"
CHAVE = os.environ.get("AGENCIA_CHAVE", "").encode()
PORTA = int(os.environ.get("AGENCIA_PORTA", 8891))
HOST = os.environ.get("AGENCIA_HOST", "127.0.0.1")
BANCO_URL = os.environ.get("AGENCIA_BANCO_URL", "")
SCRIPT = os.environ.get("AGENCIA_CLIENTES", "/opt/central/codigo/clientes.sh")
COMANDO = os.environ.get("AGENCIA_COMANDO")  # só para testes locais: roda o script sem sudo
PAINEL_HOST = os.environ.get("AGENCIA_PAINEL_HOST", "127.0.0.1")
ESQUEMA_CANAL = os.environ.get("AGENCIA_ESQUEMA_CANAL", "https")  # testes locais: http
COOKIE = "ag_sessao"
SESSAO_DIAS = 30
CACHE_SEG = 300
CORES = ("verde", "azul", "roxo", "laranja", "rosa", "grafite")
PAPEIS = ("dono", "editor", "leitura")

RE_AP = re.compile(r"^[a-z0-9][a-z0-9-]{1,23}$")
RE_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_EMAIL = re.compile(r"^[^@\s\"'<>]{1,64}@[^@\s\"'<>]{1,190}\.[a-z]{2,}$", re.I)
RE_ID = re.compile(r"^[a-f0-9]{16}$")
RE_TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
_falhas: dict = {}
_cache: dict = {}
_cache_lock = threading.Lock()
_db = None


def db() -> banco.Banco:
    global _db
    if _db is None:
        _db = banco.Banco(BANCO_URL)
    return _db


class Erro(Exception):
    def __init__(self, codigo, msg):
        super().__init__(msg)
        self.codigo, self.msg = codigo, msg


def agora_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def txt(v, n):
    return str(v or "").strip()[:n]


# ---------------------------------------------------------------- dados (Postgres)
def _iso(v):
    return v.isoformat(timespec="seconds") if isinstance(v, dt.datetime) else (v.isoformat() if isinstance(v, dt.date) else v)


def agencia_do_host(host: str) -> str | None:
    """Apelido da agência dona deste endereço."""
    host = (host or "").split(":")[0].lower()
    if not host or len(host) > 200:
        return None
    r = db().um("SELECT apelido FROM agencias WHERE dominio = %s", (host,))
    return r["apelido"] if r else None


def config(ag: str) -> dict:
    """Agência + canais (com porta e chave do painel de cada um) + marca."""
    a = db().um("""SELECT apelido, nome, dominio, limite, dominio_canais, teste_ate, cortesia, contato, cor, logo_tipo
                   FROM agencias WHERE apelido = %s""", (ag,))
    if not a:
        return {}
    canais = {r["canal"]: {"porta": r["porta"], "chave": r["chave"], "dominio": r["dominio"], "nome": r["nome"],
                           "status": r["status"], "nivel": r["nivel"]}
              for r in db().todos("SELECT canal, porta, chave, dominio, nome, status, nivel FROM agencia_canais WHERE agencia = %s ORDER BY pedido_em, canal", (ag,))}
    return {"apelido": a["apelido"], "nome": a["nome"], "dominio": a["dominio"], "limite": a["limite"],
            "dominio_canais": a["dominio_canais"], "teste_ate": _iso(a["teste_ate"]) or "", "cortesia": a["cortesia"],
            "contato": a["contato"], "canais": canais, "marca": {"cor": a["cor"], "logo": a["logo_tipo"]}}


_COLS_M = "id, nome, email, papel, todos_canais, hash, v, convite, convite_ate, criado_em, ultimo_acesso"


def _membro(r: dict, canais: list[str]) -> dict:
    return {"id": r["id"], "nome": r["nome"], "email": r["email"], "papel": r["papel"],
            "canais": "todos" if r["todos_canais"] else canais, "hash": r["hash"], "v": r["v"], "convite": r["convite"],
            "convite_ate": r["convite_ate"].timestamp() if r["convite_ate"] else 0,
            "criado_em": _iso(r["criado_em"]), "ultimo_acesso": _iso(r["ultimo_acesso"])}


def membros(ag: str) -> list[dict]:
    cs = {}
    for r in db().todos("SELECT membro, canal FROM membro_canais WHERE agencia = %s ORDER BY canal", (ag,)):
        cs.setdefault(r["membro"], []).append(r["canal"])
    return [_membro(r, cs.get(r["id"], [])) for r in db().todos(f"SELECT {_COLS_M} FROM membros WHERE agencia = %s ORDER BY criado_em, id", (ag,))]


def membro_por(ag: str, campo: str, valor) -> dict | None:
    if campo not in ("id", "email", "convite"):
        raise ValueError(campo)
    cond = "lower(email) = lower(%s) AND email <> ''" if campo == "email" else f"{campo} = %s"
    r = db().um(f"SELECT {_COLS_M} FROM membros WHERE agencia = %s AND {cond}", (ag, valor))
    if not r:
        return None
    cs = [x["canal"] for x in db().todos("SELECT canal FROM membro_canais WHERE membro = %s ORDER BY canal", (r["id"],))]
    return _membro(r, cs)


def gravar_canais_do_membro(cur, ag: str, mid: str, canais):
    """canais: "todos" ou lista de apelidos (só os que são da agência entram)."""
    cur.execute("UPDATE membros SET todos_canais = %s WHERE id = %s AND agencia = %s", (canais == "todos", mid, ag))
    cur.execute("DELETE FROM membro_canais WHERE membro = %s", (mid,))
    if canais != "todos":
        for c in canais:
            cur.execute("""INSERT INTO membro_canais (membro, agencia, canal)
                           SELECT %s, %s, %s WHERE EXISTS (SELECT 1 FROM agencia_canais WHERE agencia = %s AND canal = %s)
                           ON CONFLICT DO NOTHING""", (mid, ag, c, ag, c))


def teste_agencia(cfg: dict) -> dict | None:
    v = cfg.get("teste_ate") or ""
    if cfg.get("cortesia") or not RE_DATA.match(v):
        return None
    hoje = dt.datetime.now(dt.timezone(dt.timedelta(hours=-3))).date()
    ate = dt.date.fromisoformat(v)
    return {"ate": v, "dias": (ate - hoje).days + 1, "acabou": hoje > ate}


# ---------------------------------------------------------------- senhas e sessão
def hash_senha(senha: str, sal: bytes | None = None) -> str:
    sal = sal or secrets.token_bytes(16)
    return f"pbkdf2${sal.hex()}${hashlib.pbkdf2_hmac('sha256', senha.encode(), sal, 200_000).hex()}"


def confere_hash(senha: str, guardado: str) -> bool:
    try:
        _, sal, h = guardado.split("$")
        return hmac.compare_digest(hash_senha(senha, bytes.fromhex(sal)).split("$")[2], h)
    except Exception:
        return False


def assinar(ag: str, m: dict) -> str:
    corpo = base64.urlsafe_b64encode(json.dumps({"a": ag, "m": m["id"], "v": m.get("v", 0),
                                                 "e": int(time.time()) + SESSAO_DIAS * 86400}).encode()).decode()
    return corpo + "." + hmac.new(CHAVE, corpo.encode(), hashlib.sha256).hexdigest()


def ler_sessao(valor: str, ag: str) -> dict | None:
    try:
        corpo, sig = valor.rsplit(".", 1)
        if not hmac.compare_digest(sig, hmac.new(CHAVE, corpo.encode(), hashlib.sha256).hexdigest()):
            return None
        s = json.loads(base64.urlsafe_b64decode(corpo))
        if s["e"] <= time.time() or s["a"] != ag:
            return None
        m = membro_por(ag, "id", s["m"]) if RE_ID.match(str(s.get("m", ""))) else None
        if not m or not m.get("hash") or m.get("v", 0) != s.get("v"):
            return None
        return m
    except Exception:
        return None


def canais_do_membro(cfg: dict, m: dict) -> list[str]:
    todos = list((cfg.get("canais") or {}).keys())
    if m["papel"] == "dono" or m.get("canais") == "todos":
        return todos
    return [c for c in (m.get("canais") or []) if c in todos]


def membro_publico(m: dict) -> dict:
    return {"id": m["id"], "nome": m.get("nome", ""), "email": m.get("email", ""), "papel": m["papel"],
            "canais": m.get("canais", []), "ativo": bool(m.get("hash")), "convite_pendente": bool(m.get("convite")),
            "criado_em": m.get("criado_em"), "ultimo_acesso": m.get("ultimo_acesso")}


def novo_convite(cur, mid: str) -> str:
    tok = secrets.token_urlsafe(24)
    cur.execute("UPDATE membros SET convite = %s, convite_ate = now() + interval '7 days' WHERE id = %s", (tok, mid))
    return tok


# ---------------------------------------------------------------- canais
def pedir_painel(info: dict, caminho: str, timeout=40) -> dict:
    req = urllib.request.Request(f"http://{PAINEL_HOST}:{info['porta']}{caminho}", headers={"X-Agencia": info["chave"]})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("erro")
        except Exception:
            msg = None
        raise Erro(502, msg or f"O painel do canal respondeu {e.code}.")
    except (urllib.error.URLError, TimeoutError, OSError):
        raise Erro(502, "O painel do canal não respondeu (pausado ou reiniciando).")


def resumo_canal(ap: str, info: dict, fresco=False) -> dict:
    chave = ap + ":" + str(info.get("porta"))
    with _cache_lock:
        hit = _cache.get(chave)
    if hit and not fresco and time.time() - hit[0] < CACHE_SEG:
        return hit[1]
    try:
        r = pedir_painel(info, "/api/agencia/resumo")
    except Erro as e:
        r = {"fora": e.msg}
    r.update(apelido=ap, nome=info.get("nome") or r.get("painel") or ap, dominio=info.get("dominio"), em=int(time.time() * 1000))
    with _cache_lock:
        _cache[chave] = (time.time(), r)
    return r


_pool = ThreadPoolExecutor(max_workers=6)


def script(*args, timeout=600) -> str:
    base = COMANDO.split() if COMANDO else ["sudo", "-n", "/usr/bin/bash", SCRIPT]
    try:
        r = subprocess.run([*base, *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise Erro(504, "Demorou demais. Atualize a página daqui a pouco: o canal pode ter sido criado.")
    saida = (r.stdout or "").strip()
    if r.returncode != 0:
        linhas = (saida + "\n" + (r.stderr or "")).strip().splitlines()
        raise Erro(400, linhas[-1] if linhas else "Não deu para criar o canal.")
    return saida


def passe(info: dict, m: dict, ag: str, cfg: dict, ir: str = "", atual: str = "") -> str:
    """Passe de uso único para abrir o painel do canal já logado (assinado com a chave do canal)."""
    marca = cfg.get("marca") or {}
    ro = m["papel"] == "leitura"
    canais = [[c, (cfg["canais"][c].get("nome") or c)] for c in canais_do_membro(cfg, m)][:40]
    corpo = {"n": m.get("nome") or "Agência", "e": int(time.time()) + 60, "r": secrets.token_hex(12), "ro": ro, "ir": ir,
             "ag": {"n": cfg.get("nome", ""), "u": f"https://{cfg['dominio']}/", "c": canais,
                    "cor": marca.get("cor", ""), "logo": bool(marca.get("logo")), "a": atual}}
    b = base64.urlsafe_b64encode(json.dumps(corpo, ensure_ascii=False).encode()).decode()
    return b + "." + hmac.new(info["chave"].encode(), b"sso:" + b.encode(), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- HTTP
class Agencia(BaseHTTPRequestHandler):
    server_version = "agencia"
    sys_version = ""

    def log_message(self, *a):
        pass

    def ip(self):
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def responder(self, codigo, obj=None, cab=None, bruto=None, tipo="application/json; charset=utf-8"):
        corpo = bruto if bruto is not None else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(codigo)
        for k, v in {"Content-Type": tipo, "Content-Length": str(len(corpo)), "X-Content-Type-Options": "nosniff",
                     "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin", "Cache-Control": "no-store",
                     "Content-Security-Policy": "default-src 'self'; img-src 'self' data: https:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline'",
                     **(cab or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(corpo)

    def redirecionar(self, para):
        self.send_response(302)
        self.send_header("Location", para)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()

    def corpo(self, limite=20000):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0:
            raise Erro(400, "Tamanho do envio inválido.")
        if n > limite:
            raise Erro(413, "Grande demais.")
        bruto = self.rfile.read(n) if n else b""
        if self.headers.get("Content-Type", "").startswith("application/json") or not bruto:
            try:
                return json.loads(bruto or b"{}")
            except json.JSONDecodeError:
                raise Erro(400, "JSON inválido.")
        return bruto

    def membro(self, ag):
        for parte in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = parte.strip().partition("=")
            if k == COOKIE:
                return ler_sessao(v, ag)
        return None

    def do_HEAD(self):
        self.rotear("GET")

    def do_GET(self):
        self.rotear("GET")

    def do_POST(self):
        self.rotear("POST")

    def do_DELETE(self):
        self.rotear("DELETE")

    def rotear(self, metodo):
        url = urllib.parse.urlparse(self.path)
        partes = [p for p in url.path.split("/") if p]
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        try:
            ag = agencia_do_host(self.headers.get("Host", ""))
            if not ag:
                raise Erro(404, "Agência não encontrada neste endereço.")
            cfg = config(ag)
            if not partes or partes[0] in ("convite", "relatorio") and metodo == "GET":
                return self.responder(200, bruto=PAGINA.read_bytes(), tipo="text/html; charset=utf-8")
            if partes == ["logo"] and metodo == "GET":
                return self.logo(ag)
            if partes[0] == "entrar" and len(partes) == 2 and metodo == "GET":
                return self.entrar_canal(ag, cfg, partes[1], q)
            if partes[0] != "api":
                raise Erro(404, "Não encontrado.")
            if metodo != "GET" and self.headers.get("X-Agencia-Site") != "1":
                raise Erro(403, "Pedido recusado.")  # barra formulários de outros sites (CSRF)
            p = partes[1:]
            if p == ["publico"]:
                return self.responder(200, {"nome": cfg.get("nome", ""), "cor": cfg["marca"]["cor"], "logo": bool(cfg["marca"]["logo"])})
            if p == ["login"] and metodo == "POST":
                return self.login(ag)
            if len(p) == 2 and p[0] == "convite":
                return self.convite(ag, cfg, p[1], metodo)
            m = self.membro(ag)
            if not m:
                raise Erro(401, "Entre com seu e-mail e senha.")
            self.m = m
            if p == ["sair"] and metodo == "POST":
                return self.responder(200, {"ok": True}, {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"})
            if p == ["eu"]:
                return self.responder(200, self.eu(ag, cfg, m))
            if p == ["senha"] and metodo == "POST":
                return self.trocar_senha(ag, m)
            t = teste_agencia(cfg)
            if t and t["acabou"]:
                raise Erro(402, "O teste grátis da agência terminou. Fale com o suporte para continuar.")
            if p == ["canais"] and metodo == "GET":
                return self.canais(cfg, m, q.get("fresco") == "1")
            if p == ["canais"] and metodo == "POST":
                raise Erro(403, "A agência não cria canais. Peça um canal que já usa a Central ou fale com o suporte.")
            if p == ["canais", "pedir"] and metodo == "POST":
                return self.pedir_canal(ag, cfg, m)
            if len(p) == 2 and p[0] == "canais" and metodo == "DELETE":
                return self.tirar_canal(ag, cfg, m, p[1])
            if len(p) == 3 and p[0] == "canais" and p[2] == "relatorio" and metodo == "GET":
                return self.relatorio(cfg, m, p[1], q)
            if p and p[0] == "membros":
                return self.membros(ag, cfg, m, metodo, p[1:])
            if p and p[0] == "marca":
                return self.marca(ag, m, metodo, p[1:])
            raise Erro(404, "Não encontrado.")
        except Erro as e:
            self.responder(e.codigo, {"erro": e.msg})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001
            print("erro:", repr(e), flush=True)
            self.responder(500, {"erro": "Erro interno no site da agência."})

    # ---- entrada
    def login(self, ag):
        ip, agora = self.ip(), time.time()
        recentes = [t for t in _falhas.get(ip, []) if agora - t < 900]
        if len(recentes) >= 6:
            raise Erro(429, "Muitas tentativas. Espere 15 minutos.")
        d = self.corpo()
        email, senha = txt(d.get("email"), 200).lower(), str(d.get("senha", ""))
        m = membro_por(ag, "email", email) if email else None
        if not m or not m.get("hash") or not confere_hash(senha, m["hash"]):
            _falhas[ip] = recentes + [agora]
            time.sleep(1)
            raise Erro(401, "E-mail ou senha errados.")
        _falhas.pop(ip, None)
        db().executar("UPDATE membros SET ultimo_acesso = now() WHERE id = %s", (m["id"],))
        self.responder(200, {"ok": True}, {"Set-Cookie": self.cookie(ag, m)})

    def cookie(self, ag, m):
        return f"{COOKIE}={assinar(ag, m)}; Path=/; Max-Age={SESSAO_DIAS * 86400}; HttpOnly; Secure; SameSite=Lax"

    def convite(self, ag, cfg, token, metodo):
        if not RE_TOKEN.match(token):
            raise Erro(404, "Convite inválido.")
        m = membro_por(ag, "convite", token)
        if not m or m.get("convite_ate", 0) < time.time():
            raise Erro(404, "Este convite não vale mais. Peça um link novo para quem te convidou.")
        if metodo == "GET":
            return self.responder(200, {"agencia": cfg.get("nome", ""), "nome": m.get("nome", ""), "email": m.get("email", ""),
                                        "papel": m["papel"], "ja_tem_senha": bool(m.get("hash"))})
        if metodo != "POST":
            raise Erro(405, "Método não permitido.")
        d = self.corpo()
        nome, email, senha = txt(d.get("nome"), 40), txt(d.get("email"), 200).lower(), str(d.get("senha", ""))
        if not nome:
            raise Erro(400, "Diga seu nome.")
        if not RE_EMAIL.match(email):
            raise Erro(400, "E-mail inválido.")
        if len(senha) < 8:
            raise Erro(400, "A senha precisa de pelo menos 8 caracteres.")

        outro = membro_por(ag, "email", email)
        if outro and outro["id"] != m["id"]:
            raise Erro(409, "Já existe outra pessoa com esse e-mail nesta agência.")
        n = db().executar("""UPDATE membros SET nome = %s, email = %s, hash = %s, v = v + 1, ultimo_acesso = now(),
                                    convite = NULL, convite_ate = NULL
                              WHERE id = %s AND agencia = %s AND convite = %s AND convite_ate > now()""",
                          (nome, email, hash_senha(senha), m["id"], ag, token))
        if n != 1:  # outro pedido usou o convite no mesmo instante
            raise Erro(404, "Este convite não vale mais. Peça um link novo para quem te convidou.")
        novo = membro_por(ag, "id", m["id"])
        self.responder(200, {"ok": True}, {"Set-Cookie": self.cookie(ag, novo)})

    def trocar_senha(self, ag, m):
        d = self.corpo()
        if not confere_hash(str(d.get("atual", "")), m["hash"]):
            raise Erro(401, "A senha atual não confere.")
        nova = str(d.get("nova", ""))
        if len(nova) < 8:
            raise Erro(400, "A senha nova precisa de pelo menos 8 caracteres.")

        db().executar("UPDATE membros SET hash = %s, v = v + 1 WHERE id = %s", (hash_senha(nova), m["id"]))
        novo = membro_por(ag, "id", m["id"])
        self.responder(200, {"ok": True}, {"Set-Cookie": self.cookie(ag, novo)})

    def eu(self, ag, cfg, m):
        return {"id": m["id"], "nome": m.get("nome", ""), "email": m.get("email", ""), "papel": m["papel"],
                "agencia": {"nome": cfg.get("nome", ""), "limite": int(cfg.get("limite") or 5), "usados": len(cfg.get("canais") or {}),
                            "teste": teste_agencia(cfg), "cortesia": bool(cfg.get("cortesia")), "contato": cfg.get("contato", "")},
                "marca": {"cor": cfg["marca"]["cor"], "logo": bool(cfg["marca"]["logo"])},
                "canais": [{"apelido": c, "nome": cfg["canais"][c].get("nome") or c, "dominio": cfg["canais"][c].get("dominio")}
                           for c in canais_do_membro(cfg, m)]}

    def entrar_canal(self, ag, cfg, ap, q):
        m = self.membro(ag)
        if not m:
            return self.redirecionar("/")
        if not RE_AP.match(ap) or ap not in canais_do_membro(cfg, m):
            raise Erro(404, "Canal não encontrado.")
        t = teste_agencia(cfg)
        if t and t["acabou"]:
            return self.redirecionar("/")
        info = cfg["canais"][ap]
        ir = q.get("ir") if q.get("ir") in ("yt", "ig") and m["papel"] != "leitura" else ""
        tok = passe(info, m, ag, cfg, ir, ap)
        self.redirecionar(f"{ESQUEMA_CANAL}://{info['dominio']}/api/agencia/entrar?" + urllib.parse.urlencode({"t": tok}))

    # ---- canais
    def canais(self, cfg, m, fresco):
        meus = canais_do_membro(cfg, m)
        futuros = {ap: _pool.submit(resumo_canal, ap, cfg["canais"][ap], fresco) for ap in meus}
        out = []
        for ap, f in futuros.items():
            try:
                out.append(f.result(timeout=90))
            except Exception:  # noqa: BLE001
                out.append({"apelido": ap, "nome": cfg["canais"][ap].get("nome") or ap, "fora": "Demorou demais para responder."})
        self.responder(200, {"canais": out})

    def relatorio(self, cfg, m, ap, q):
        if not RE_AP.match(ap) or ap not in canais_do_membro(cfg, m):
            raise Erro(404, "Canal não encontrado.")
        ini, fim = q.get("inicio", ""), q.get("fim", "")
        if not (RE_DATA.match(ini) and RE_DATA.match(fim)):
            raise Erro(400, "Período inválido.")
        r = pedir_painel(cfg["canais"][ap], "/api/agencia/relatorio?" + urllib.parse.urlencode({"inicio": ini, "fim": fim}), timeout=120)
        r.update(apelido=ap, nome=cfg["canais"][ap].get("nome") or r.get("painel") or ap)
        self.responder(200, r)

    def pedir_canal(self, ag, cfg, m):
        """Pede um canal que já usa a Central: ele só aparece com números depois que o canal aprovar."""
        if m["papel"] != "dono":
            raise Erro(403, "Só o dono da agência pede canais.")
        end = txt(self.corpo().get("endereco"), 200).lower()
        end = re.sub(r"^https?://", "", end).split("/")[0]
        if not re.match(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", end):
            raise Erro(400, "Escreva o endereço do painel do canal (ex.: canal.japax01.com.br).")
        saida = script("agencia-pedir", ag, end)
        ap = saida.strip().splitlines()[-1].strip() if saida.strip() else ""
        with _cache_lock:
            _cache.clear()
        self.responder(200, {"ok": True, "apelido": ap if RE_AP.match(ap) else ""})

    def tirar_canal(self, ag, cfg, m, ap):
        if m["papel"] != "dono":
            raise Erro(403, "Só o dono da agência tira canais.")
        if not RE_AP.match(ap) or ap not in (cfg.get("canais") or {}):
            raise Erro(404, "Canal não encontrado.")
        script("agencia-desligar", ag, ap, timeout=120)
        with _cache_lock:
            _cache.clear()
        self.responder(200, {"ok": True})

    # ---- equipe
    def membros(self, ag, cfg, m, metodo, p):
        if m["papel"] != "dono":
            raise Erro(403, "Só o dono da agência mexe na equipe.")
        todos = set((cfg.get("canais") or {}).keys())

        def canais_validos(v):
            if v == "todos":
                return "todos"
            if not isinstance(v, list):
                raise Erro(400, "Escolha os canais.")
            return [c for c in v if isinstance(c, str) and c in todos]
        if not p and metodo == "GET":
            return self.responder(200, {"membros": [membro_publico(x) for x in membros(ag)]})
        if not p and metodo == "POST":
            d = self.corpo()
            nome, email, papel = txt(d.get("nome"), 40), txt(d.get("email"), 200).lower(), d.get("papel")
            if papel not in ("editor", "leitura"):
                raise Erro(400, "Papel: editor ou só leitura.")
            if email and not RE_EMAIL.match(email):
                raise Erro(400, "E-mail inválido.")
            canais = canais_validos(d.get("canais"))
            if not canais:
                raise Erro(400, "Marque pelo menos um canal.")
            mid = secrets.token_hex(8)
            with db().tx() as cur:
                cur.execute("SELECT count(*) AS n FROM membros WHERE agencia = %s", (ag,))
                if cur.fetchone()["n"] >= 50:
                    raise Erro(409, "Limite de 50 pessoas na equipe.")
                if email:
                    cur.execute("SELECT 1 FROM membros WHERE agencia = %s AND lower(email) = %s", (ag, email))
                    if cur.fetchone():
                        raise Erro(409, "Já existe alguém com esse e-mail.")
                cur.execute("INSERT INTO membros (id, agencia, nome, email, papel) VALUES (%s,%s,%s,%s,%s)", (mid, ag, nome, email, papel))
                gravar_canais_do_membro(cur, ag, mid, canais)
                tok = novo_convite(cur, mid)
            return self.responder(200, {"ok": True, "link": f"https://{cfg['dominio']}/convite/{tok}", "membro": membro_publico(membro_por(ag, "id", mid))})
        if len(p) >= 1 and RE_ID.match(p[0]):
            mid = p[0]
            if mid == m["id"] and (metodo == "DELETE" or p[1:] == []):
                raise Erro(400, "Você não pode mudar ou remover a si mesmo.")
            x = membro_por(ag, "id", mid)
            if not x:
                raise Erro(404, "Pessoa não encontrada.")
            if metodo == "DELETE" and len(p) == 1:
                with db().tx() as cur:
                    cur.execute("SELECT id FROM membros WHERE agencia = %s AND papel = 'dono' FOR UPDATE", (ag,))
                    donos = [r["id"] for r in cur.fetchall()]
                    if x["papel"] == "dono" and len(donos) <= 1:
                        raise Erro(400, "A agência precisa de pelo menos um dono.")
                    cur.execute("DELETE FROM membros WHERE id = %s AND agencia = %s", (mid, ag))
                return self.responder(200, {"ok": True})
            if metodo == "POST" and p[1:] == ["convite"]:
                with db().tx() as cur:
                    tok = novo_convite(cur, mid)
                return self.responder(200, {"ok": True, "link": f"https://{cfg['dominio']}/convite/{tok}"})
            if metodo == "POST" and len(p) == 1:
                d = self.corpo()
                if x["papel"] == "dono":
                    raise Erro(400, "O papel de dono não muda por aqui.")
                with db().tx() as cur:
                    if d.get("papel") in ("editor", "leitura"):
                        cur.execute("UPDATE membros SET papel = %s WHERE id = %s AND agencia = %s", (d["papel"], mid, ag))
                    if "canais" in d:
                        c = canais_validos(d["canais"])
                        if not c:
                            raise Erro(400, "Marque pelo menos um canal.")
                        gravar_canais_do_membro(cur, ag, mid, c)
                return self.responder(200, {"ok": True, "membro": membro_publico(membro_por(ag, "id", mid))})
        raise Erro(404, "Não encontrado.")

    # ---- marca
    def logo(self, ag):
        r = db().um("SELECT logo, logo_tipo FROM agencias WHERE apelido = %s", (ag,))
        if not r or not r["logo"] or not r["logo_tipo"]:
            raise Erro(404, "Sem logo.")
        self.responder(200, bruto=bytes(r["logo"]), tipo=r["logo_tipo"], cab={"Cache-Control": "public, max-age=300",
                                                                             "Cross-Origin-Resource-Policy": "cross-origin"})

    def marca(self, ag, m, metodo, p):
        if m["papel"] != "dono":
            raise Erro(403, "Só o dono da agência muda a marca.")
        if p == [] and metodo == "POST":
            cor = self.corpo().get("cor", "")
            if cor not in CORES and cor != "":
                raise Erro(400, "Cor inválida.")
            db().executar("UPDATE agencias SET cor = %s WHERE apelido = %s", (cor, ag))
            return self.responder(200, {"ok": True})
        if p == ["logo"] and metodo == "POST":
            bruto = self.corpo(limite=3_000_000)
            if not isinstance(bruto, bytes) or not bruto:
                raise Erro(400, "Envie a imagem.")
            if bruto[:8] == b"\x89PNG\r\n\x1a\n":
                tipo = "image/png"
            elif bruto[:3] == b"\xff\xd8\xff":
                tipo = "image/jpeg"
            elif bruto[:4] == b"RIFF" and bruto[8:12] == b"WEBP":
                tipo = "image/webp"
            else:
                raise Erro(400, "Use PNG, JPG ou WEBP (até 3 MB).")
            db().executar("UPDATE agencias SET logo = %s, logo_tipo = %s WHERE apelido = %s", (bruto, tipo, ag))
            return self.responder(200, {"ok": True})
        if p == ["logo"] and metodo == "DELETE":
            db().executar("UPDATE agencias SET logo = NULL, logo_tipo = NULL WHERE apelido = %s", (ag,))
            return self.responder(200, {"ok": True})
        raise Erro(404, "Não encontrado.")


def main():
    if len(CHAVE) < 32:
        raise SystemExit("Defina AGENCIA_CHAVE com pelo menos 32 caracteres aleatórios.")
    if not BANCO_URL:
        raise SystemExit("Defina AGENCIA_BANCO_URL (banco da Central: bash clientes.sh banco-instalar).")
    srv = ThreadingHTTPServer((HOST, PORTA), Agencia)
    srv.daemon_threads = True
    print(f"Agências em http://{HOST}:{PORTA}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
