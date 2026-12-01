"""Site das agências (plano Agência): um login para vários canais.

Um único serviço atende todas as agências; a agência é escolhida pelo endereço (Host) do pedido.
Cada canal continua sendo um cliente normal do clientes.sh (/opt/central/<apelido>); aqui só ficam
a lista de canais da agência, a equipe e a marca.

Arquivos de cada agência (em AGENCIA_BASE/<apelido>/):
    config.json   escrito pelo clientes.sh (root): nome, domínio, limite de canais, plano e, por canal,
                  porta interna e chave combinada (PAINEL_AGENCIA_CHAVE do painel do canal)
    dados.json    escrito por este serviço: equipe (com senha em hash) e marca
    logo          imagem da marca (opcional)

Roda como o usuário sem privilégios `centralag`. Criar canal passa pelo clientes.sh com `sudo -n`
(o sudoers só libera o comando agencia-novo-canal). Instale com: bash clientes.sh agencia-instalar

Variáveis (ficam em /opt/central/agencia.env):
    AGENCIA_CHAVE     texto aleatório que assina o login
    AGENCIA_PORTA     porta local (padrão 8891)
    AGENCIA_BASE      pasta das agências (padrão /opt/central/agencias)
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

try:
    import fcntl
except ImportError:  # Windows (só para testes)
    fcntl = None

AQUI = Path(__file__).resolve().parent
PAGINA = AQUI / "agencia" / "index.html"
CHAVE = os.environ.get("AGENCIA_CHAVE", "").encode()
PORTA = int(os.environ.get("AGENCIA_PORTA", 8891))
HOST = os.environ.get("AGENCIA_HOST", "127.0.0.1")
BASE = Path(os.environ.get("AGENCIA_BASE", "/opt/central/agencias"))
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
_lock = threading.RLock()


class Erro(Exception):
    def __init__(self, codigo, msg):
        super().__init__(msg)
        self.codigo, self.msg = codigo, msg


def agora_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def txt(v, n):
    return str(v or "").strip()[:n]


# ---------------------------------------------------------------- arquivos
class Trava:
    """Trava da pasta da agência (vale entre threads e com o clientes.sh)."""
    def __init__(self, pasta: Path):
        self.pasta = pasta

    def __enter__(self):
        _lock.acquire()
        self.f = None
        if fcntl:
            try:
                self.f = open(self.pasta / ".trava", "a")
                fcntl.flock(self.f, fcntl.LOCK_EX)
            except OSError:
                self.f = None
        return self

    def __exit__(self, *a):
        if self.f:
            self.f.close()
        _lock.release()


def ler_json(p: Path, padrao):
    try:
        return json.loads(p.read_text("utf-8"))
    except Exception:
        return padrao


def gravar_json(p: Path, obj):
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), "utf-8")
    os.chmod(tmp, 0o660)
    os.replace(tmp, p)


_mapa = {"em": 0, "hosts": {}}


def agencia_do_host(host: str) -> str | None:
    """Apelido da agência dona deste endereço (lista relida a cada 20 s)."""
    host = (host or "").split(":")[0].lower()
    if time.time() - _mapa["em"] > 20:
        hosts = {}
        for c in BASE.glob("*/config.json"):
            d = ler_json(c, {})
            if d.get("dominio"):
                hosts[d["dominio"].lower()] = c.parent.name
        _mapa.update(em=time.time(), hosts=hosts)
    return _mapa["hosts"].get(host)


def config(ag: str) -> dict:
    return ler_json(BASE / ag / "config.json", {})


def dados(ag: str) -> dict:
    d = ler_json(BASE / ag / "dados.json", {})
    d.setdefault("membros", [])
    d.setdefault("marca", {})
    return d


def alterar_dados(ag: str, fn):
    pasta = BASE / ag
    with Trava(pasta):
        d = dados(ag)
        r = fn(d)
        gravar_json(pasta / "dados.json", d)
    return r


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
        m = next((x for x in dados(ag)["membros"] if x["id"] == s["m"]), None)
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


def novo_convite(m: dict) -> str:
    m["convite"] = secrets.token_urlsafe(24)
    m["convite_ate"] = int(time.time()) + 7 * 86400
    return m["convite"]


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
    d = dados(ag)
    ro = m["papel"] == "leitura"
    canais = [[c, (cfg["canais"][c].get("nome") or c)] for c in canais_do_membro(cfg, m)][:40]
    corpo = {"n": m.get("nome") or "Agência", "e": int(time.time()) + 60, "r": secrets.token_hex(12), "ro": ro, "ir": ir,
             "ag": {"n": cfg.get("nome", ""), "u": f"https://{cfg['dominio']}/", "c": canais,
                    "cor": d["marca"].get("cor", ""), "logo": bool(d["marca"].get("logo")), "a": atual}}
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
        n = int(self.headers.get("Content-Length") or 0)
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
                d = dados(ag)
                return self.responder(200, {"nome": cfg.get("nome", ""), "cor": d["marca"].get("cor", ""), "logo": bool(d["marca"].get("logo"))})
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
                return self.novo_canal(ag, cfg, m)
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
        m = next((x for x in dados(ag)["membros"] if x.get("email", "").lower() == email and x.get("hash")), None)
        if not m or not confere_hash(senha, m["hash"]):
            _falhas[ip] = recentes + [agora]
            time.sleep(1)
            raise Erro(401, "E-mail ou senha errados.")
        _falhas.pop(ip, None)
        alterar_dados(ag, lambda dd: [x.update(ultimo_acesso=agora_iso()) for x in dd["membros"] if x["id"] == m["id"]])
        self.responder(200, {"ok": True}, {"Set-Cookie": self.cookie(ag, m)})

    def cookie(self, ag, m):
        return f"{COOKIE}={assinar(ag, m)}; Path=/; Max-Age={SESSAO_DIAS * 86400}; HttpOnly; Secure; SameSite=Lax"

    def convite(self, ag, cfg, token, metodo):
        if not RE_TOKEN.match(token):
            raise Erro(404, "Convite inválido.")
        dd = dados(ag)
        m = next((x for x in dd["membros"] if x.get("convite") and hmac.compare_digest(x["convite"], token)), None)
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

        def f(dd):
            if any(x["id"] != m["id"] and x.get("email", "").lower() == email for x in dd["membros"]):
                raise Erro(409, "Já existe outra pessoa com esse e-mail nesta agência.")
            for x in dd["membros"]:
                if x["id"] == m["id"]:
                    x.update(nome=nome, email=email, hash=hash_senha(senha), v=x.get("v", 0) + 1, ultimo_acesso=agora_iso())
                    x.pop("convite", None); x.pop("convite_ate", None)
                    return dict(x)
        novo = alterar_dados(ag, f)
        self.responder(200, {"ok": True}, {"Set-Cookie": self.cookie(ag, novo)})

    def trocar_senha(self, ag, m):
        d = self.corpo()
        if not confere_hash(str(d.get("atual", "")), m["hash"]):
            raise Erro(401, "A senha atual não confere.")
        nova = str(d.get("nova", ""))
        if len(nova) < 8:
            raise Erro(400, "A senha nova precisa de pelo menos 8 caracteres.")

        def f(dd):
            for x in dd["membros"]:
                if x["id"] == m["id"]:
                    x.update(hash=hash_senha(nova), v=x.get("v", 0) + 1)
                    return dict(x)
        novo = alterar_dados(ag, f)
        self.responder(200, {"ok": True}, {"Set-Cookie": self.cookie(ag, novo)})

    def eu(self, ag, cfg, m):
        d = dados(ag)
        return {"id": m["id"], "nome": m.get("nome", ""), "email": m.get("email", ""), "papel": m["papel"],
                "agencia": {"nome": cfg.get("nome", ""), "limite": int(cfg.get("limite") or 5), "usados": len(cfg.get("canais") or {}),
                            "teste": teste_agencia(cfg), "cortesia": bool(cfg.get("cortesia")), "contato": cfg.get("contato", ""),
                            "pode_criar": bool(cfg.get("dominio_canais"))},
                "marca": {"cor": d["marca"].get("cor", ""), "logo": bool(d["marca"].get("logo"))},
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

    def novo_canal(self, ag, cfg, m):
        if m["papel"] != "dono":
            raise Erro(403, "Só o dono da agência adiciona canais.")
        if not cfg.get("dominio_canais"):
            raise Erro(409, "Adicionar canal pelo site ainda não está ligado para esta agência. Fale com o suporte.")
        if len(cfg.get("canais") or {}) >= int(cfg.get("limite") or 5):
            raise Erro(409, f"Você já usa os {cfg.get('limite') or 5} canais do plano. Fale com o suporte para aumentar.")
        nome = txt(self.corpo().get("nome"), 60)
        if len(nome) < 2 or re.search(r"[\"'\\$`\n\r]", nome):
            raise Erro(400, "Nome do canal: de 2 a 60 letras, sem aspas, $, crase ou barra invertida.")
        saida = script("agencia-novo-canal", ag, nome)
        ap = saida.strip().splitlines()[-1].strip() if saida.strip() else ""
        _mapa["em"] = 0
        if not RE_AP.match(ap):
            raise Erro(500, "O canal foi criado, mas não deu para ler o endereço. Atualize a página.")
        self.responder(200, {"ok": True, "apelido": ap})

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
            return [c for c in v if c in todos]
        if not p and metodo == "GET":
            return self.responder(200, {"membros": [membro_publico(x) for x in dados(ag)["membros"]]})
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
            novo = {"id": secrets.token_hex(8), "nome": nome, "email": email, "papel": papel, "canais": canais, "criado_em": agora_iso(), "v": 0}
            tok = novo_convite(novo)

            def f(dd):
                if len(dd["membros"]) >= 50:
                    raise Erro(409, "Limite de 50 pessoas na equipe.")
                if email and any(x.get("email", "").lower() == email for x in dd["membros"]):
                    raise Erro(409, "Já existe alguém com esse e-mail.")
                dd["membros"].append(novo)
            alterar_dados(ag, f)
            return self.responder(200, {"ok": True, "link": f"https://{cfg['dominio']}/convite/{tok}", "membro": membro_publico(novo)})
        if len(p) >= 1 and RE_ID.match(p[0]):
            mid = p[0]
            if mid == m["id"] and (metodo == "DELETE" or p[1:] == []):
                raise Erro(400, "Você não pode mudar ou remover a si mesmo.")

            def achar(dd):
                x = next((x for x in dd["membros"] if x["id"] == mid), None)
                if not x:
                    raise Erro(404, "Pessoa não encontrada.")
                return x
            if metodo == "DELETE" and len(p) == 1:
                def f(dd):
                    x = achar(dd)
                    if x["papel"] == "dono" and sum(1 for y in dd["membros"] if y["papel"] == "dono") <= 1:
                        raise Erro(400, "A agência precisa de pelo menos um dono.")
                    dd["membros"].remove(x)
                alterar_dados(ag, f)
                return self.responder(200, {"ok": True})
            if metodo == "POST" and p[1:] == ["convite"]:
                def f(dd):
                    x = achar(dd)
                    return novo_convite(x)
                tok = alterar_dados(ag, f)
                return self.responder(200, {"ok": True, "link": f"https://{cfg['dominio']}/convite/{tok}"})
            if metodo == "POST" and len(p) == 1:
                d = self.corpo()

                def f(dd):
                    x = achar(dd)
                    if x["papel"] == "dono":
                        raise Erro(400, "O papel de dono não muda por aqui.")
                    if d.get("papel") in ("editor", "leitura"):
                        x["papel"] = d["papel"]
                    if "canais" in d:
                        c = canais_validos(d["canais"])
                        if not c:
                            raise Erro(400, "Marque pelo menos um canal.")
                        x["canais"] = c
                    return membro_publico(x)
                return self.responder(200, {"ok": True, "membro": alterar_dados(ag, f)})
        raise Erro(404, "Não encontrado.")

    # ---- marca
    def logo(self, ag):
        d = dados(ag)
        tipo = d["marca"].get("logo")
        p = BASE / ag / "logo"
        if not tipo or not p.is_file():
            raise Erro(404, "Sem logo.")
        self.responder(200, bruto=p.read_bytes(), tipo=tipo, cab={"Cache-Control": "public, max-age=300",
                                                                  "Cross-Origin-Resource-Policy": "cross-origin"})

    def marca(self, ag, m, metodo, p):
        if m["papel"] != "dono":
            raise Erro(403, "Só o dono da agência muda a marca.")
        if p == [] and metodo == "POST":
            cor = self.corpo().get("cor", "")
            if cor not in CORES and cor != "":
                raise Erro(400, "Cor inválida.")
            alterar_dados(ag, lambda dd: dd["marca"].update(cor=cor))
            return self.responder(200, {"ok": True})
        if p == ["logo"] and metodo == "POST":
            bruto = self.corpo(limite=400_000)
            if not isinstance(bruto, bytes) or not bruto:
                raise Erro(400, "Envie a imagem.")
            if bruto[:8] == b"\x89PNG\r\n\x1a\n":
                tipo = "image/png"
            elif bruto[:3] == b"\xff\xd8\xff":
                tipo = "image/jpeg"
            elif bruto[:4] == b"RIFF" and bruto[8:12] == b"WEBP":
                tipo = "image/webp"
            else:
                raise Erro(400, "Use PNG, JPG ou WEBP (até 400 KB).")
            with Trava(BASE / ag):
                tmp = BASE / ag / "logo.tmp"
                tmp.write_bytes(bruto)
                os.replace(tmp, BASE / ag / "logo")
            alterar_dados(ag, lambda dd: dd["marca"].update(logo=tipo))
            return self.responder(200, {"ok": True})
        if p == ["logo"] and metodo == "DELETE":
            alterar_dados(ag, lambda dd: dd["marca"].pop("logo", None))
            (BASE / ag / "logo").unlink(missing_ok=True)
            return self.responder(200, {"ok": True})
        raise Erro(404, "Não encontrado.")


def main():
    if len(CHAVE) < 32:
        raise SystemExit("Defina AGENCIA_CHAVE com pelo menos 32 caracteres aleatórios.")
    BASE.mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer((HOST, PORTA), Agencia)
    srv.daemon_threads = True
    print(f"Agências em http://{HOST}:{PORTA}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
