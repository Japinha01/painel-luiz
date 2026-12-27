"""Site do painel do canal — roda na VPS ao lado do MCP.

Serve a página (pasta painel/) e uma API JSON em /api, tudo protegido por senha.
Os números vêm das MESMAS funções do servidor.py (só leitura), com cache de 10 min.

Uso:
    PAINEL_SENHA=... PAINEL_CHAVE=... python painel_servidor.py
Variáveis (ficam no .env da VPS):
    PAINEL_SENHA            senha de entrada do site (compartilhe só com quem pode ver)
    PAINEL_CHAVE            texto aleatório que assina o login (o instalar.sh gera)
    PAINEL_PORTA            porta local (padrão 8812)
    PAINEL_DADOS            pasta onde ficam avaliações, recados e envios (padrão ./dados)
    YT_UPLOAD_REFRESH_TOKEN opcional: liga o agendador de uploads (veja o README)
"""
import base64
import datetime as dt
import hashlib
import hmac
import http.client
import json
import mimetypes
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import banco  # Postgres da Central (vínculo com agência e chamados), se PAINEL_BANCO_URL existir
import servidor as ferr  # funções do MCP (canal_resumo, metricas_diarias, ...)
import instagram as ig
from comum import teste_info
from comum import CONTA, ESCOPOS_SITE, ToolError, YouTube, conta_google, ler_cliente, post_form, token_escrita, token_leitura

AQUI = Path(__file__).resolve().parent
PAGINAS = AQUI / "painel"
DADOS = Path(os.environ.get("PAINEL_DADOS", AQUI / "dados")).resolve()
SENHA = os.environ.get("PAINEL_SENHA", "")
CHAVE = os.environ.get("PAINEL_CHAVE", "").encode()
PORTA = int(os.environ.get("PAINEL_PORTA", 8812))
HOST = os.environ.get("PAINEL_HOST", "127.0.0.1")
COOKIE = "painel_sessao"
SESSAO_DIAS = 30
CACHE_SEG = 600
CACHE_POR_FERRAMENTA = {"comentarios_recentes": 45, "videos_agendados": 120, "ig_comentarios": 45}  # coisas que mudam rápido
MAX_JSON = 8 * 1024 * 1024          # recados com imagem
MAX_VIDEO = 4 * 1024 * 1024 * 1024  # 4 GB

RE_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_VIDEO = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
RE_ID = re.compile(r"^[a-f0-9]{16}$")
EXT_VIDEO = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".wmv", ".flv", ".3gp", ".mpg", ".mpeg")


def parece_video(inicio: bytes) -> bool:
    """Confere a assinatura dos primeiros bytes (MP4/MOV/3GP, WebM/MKV, AVI, ASF/WMV, FLV, MPEG-PS)."""
    return (inicio[4:8] == b"ftyp" or inicio[:4] == b"\x1a\x45\xdf\xa3" or (inicio[:4] == b"RIFF" and inicio[8:12] == b"AVI ")
            or inicio[:4] == b"\x30\x26\xb2\x75" or inicio[:3] == b"FLV" or inicio[:4] == b"\x00\x00\x01\xba"
            or inicio[4:8] in (b"moov", b"mdat", b"wide", b"free"))


RE_COMENT = re.compile(r"^[A-Za-z0-9_.-]{10,120}$")

# ---------------------------------------------------------------- ferramentas
def _int(lo, hi):
    def f(v):
        n = int(v)
        if not lo <= n <= hi:
            raise ValueError
        return n
    return f


def _data(v):
    if not RE_DATA.match(v):
        raise ValueError
    dt.date.fromisoformat(v)
    return v


def _video(v):
    if not RE_VIDEO.match(v):
        raise ValueError
    return v


def _opcao(*validas):
    def f(v):
        if v not in validas:
            raise ValueError
        return v
    return f


def _ig_id(v):
    if not (v.isdigit() and len(v) <= 30):
        raise ValueError
    return v



FERRAMENTAS = {
    "canal_resumo": (ferr.canal_resumo, {}),
    "listar_videos": (ferr.listar_videos, {"limite": _int(1, 200)}),
    "metricas_diarias": (ferr.metricas_diarias, {"inicio": _data, "fim": _data, "tipo": _opcao("shorts", "longos", "lives")}),
    "metricas_por_video": (ferr.metricas_por_video, {"inicio": _data, "fim": _data, "limite": _int(1, 200), "tipo": _opcao("shorts", "longos", "lives")}),
    "melhores_videos": (ferr.melhores_videos, {"inicio": _data, "fim": _data, "top": _int(1, 200), "tipo": _opcao("shorts", "longos", "lives")}),
    "curva_retencao": (ferr.curva_retencao, {"video_id": _video, "inicio": _data, "fim": _data}),
    "fontes_de_trafego": (ferr.fontes_de_trafego, {"inicio": _data, "fim": _data, "video_id": _video, "tipo": _opcao("shorts", "longos", "lives")}),
    "shorts_vs_longos": (ferr.shorts_vs_longos, {"inicio": _data, "fim": _data}),
    "perfil_do_publico": (ferr.perfil_do_publico, {"inicio": _data, "fim": _data, "video_id": _video, "tipo": _opcao("shorts", "longos", "lives")}),
    "comparar_periodos": (ferr.comparar_periodos, {"dias": _int(1, 365), "inicio": _data, "fim": _data, "tipo": _opcao("shorts", "longos", "lives")}),
    "melhor_dia_para_postar": (ferr.melhor_dia_para_postar, {"limite": _int(1, 200)}),
    "videos_agendados": (ferr.videos_agendados, {"limite": _int(1, 200)}),
    "comentarios_recentes": (ferr.comentarios_recentes, {"limite": _int(1, 500), "video_id": _video}),
    "ig_resumo": (ferr.ig_resumo, {}),
    "ig_posts": (ferr.ig_posts, {"limite": _int(1, 60)}),
    "ig_metricas": (ferr.ig_metricas, {"inicio": _data, "fim": _data, "tipo": _opcao("feed", "reels", "stories")}),
    "ig_publico": (ferr.ig_publico, {"quem": _opcao("seguidores", "engajados", "alcancados"), "periodo": _opcao("this_week", "this_month")}),
    "ig_comentarios": (ferr.ig_comentarios, {"limite": _int(1, 300), "post_id": _ig_id}),
}
_cache: dict = {}
_cache_lock = threading.Lock()


def chamar(nome: str, args: dict, fresco: bool = False):
    func, campos = FERRAMENTAS[nome]
    limpos = {}
    for k, v in args.items():
        if k not in campos or v in (None, ""):
            continue
        try:
            limpos[k] = campos[k](str(v))
        except (ValueError, TypeError):
            raise ErroHTTP(400, f"Valor inválido em {k}.")
    chave = nome + json.dumps(limpos, sort_keys=True)
    agora = time.time()
    with _cache_lock:
        hit = _cache.get(chave)
    if hit and not fresco and agora - hit[0] < CACHE_POR_FERRAMENTA.get(nome, CACHE_SEG):
        return hit[1], hit[0]
    try:
        res = func(**limpos)
    except ToolError as e:
        raise ErroHTTP(502, str(e))
    with _cache_lock:
        _cache[chave] = (agora, res)
        if len(_cache) > 500:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:100]:
                _cache.pop(k, None)
    return res, agora


# ---------------------------------------------------------------- armazenamento
_lock_arq = threading.RLock()
try:
    import fcntl  # trava entre processos: o MCP (enviar_video) também grava agendamentos.json
except ImportError:  # Windows
    fcntl = None


class _Trava:
    """Trava da pasta dados/ válida entre threads e entre o site e o MCP."""
    def __enter__(self):
        _lock_arq.acquire()
        self.f = None
        if fcntl:
            try:
                DADOS.mkdir(parents=True, exist_ok=True)
                self.f = open(DADOS / ".trava", "a")
                fcntl.flock(self.f, fcntl.LOCK_EX)
            except OSError:
                self.f = None
        return self

    def __exit__(self, *a):
        if self.f:
            self.f.close()
        _lock_arq.release()


BANCO_URL = os.environ.get("PAINEL_BANCO_URL", "").strip()
_db = None


def db() -> "banco.Banco":
    global _db
    if _db is None:
        _db = banco.Banco(BANCO_URL)
    return _db


def _no_banco(nome) -> bool:
    """Com PAINEL_BANCO_URL, os dados do canal (usuários, senhas, recados...) ficam no Postgres (tabela canal_docs)."""
    return bool(BANCO_URL) and nome in banco.DOCS_CANAL


def ler(nome, padrao):
    if _no_banco(nome):
        r = db().um("SELECT dados FROM canal_docs WHERE canal = canal_da_sessao() AND nome = %s", (nome,))
        return r["dados"] if r else padrao
    p = DADOS / nome
    with _Trava():
        if not p.exists():
            return padrao
        try:
            return json.loads(p.read_text("utf-8"))
        except Exception:
            return padrao


def gravar(nome, obj):
    if _no_banco(nome):
        db().executar("""INSERT INTO canal_docs (nome, dados) VALUES (%s, %s)
                         ON CONFLICT (canal, nome) DO UPDATE SET dados = EXCLUDED.dados, atualizado_em = now()""", (nome, banco.Json(obj)))
        return
    p = DADOS / nome
    tmp = p.with_suffix(".tmp")
    with _Trava():
        tmp.write_text(json.dumps(obj, ensure_ascii=False), "utf-8")
        os.replace(tmp, p)


def alterar(nome, padrao, fn):
    """Lê, altera e grava sob a mesma trava (evita perder escrita concorrente).
    No banco, a trava é a da linha (SELECT ... FOR UPDATE): vale também entre o site e o MCP."""
    if _no_banco(nome):
        with db().tx() as cur:
            cur.execute("INSERT INTO canal_docs (nome, dados) VALUES (%s, %s) ON CONFLICT DO NOTHING", (nome, banco.Json(padrao)))
            cur.execute("SELECT dados FROM canal_docs WHERE canal = canal_da_sessao() AND nome = %s FOR UPDATE", (nome,))
            atual = cur.fetchone()["dados"]
            resultado = fn(atual)  # se der erro aqui, nada é gravado (a transação volta)
            cur.execute("UPDATE canal_docs SET dados = %s, atualizado_em = now() WHERE canal = canal_da_sessao() AND nome = %s",
                        (banco.Json(atual), nome))
        return resultado
    p = DADOS / nome
    with _Trava():
        try:
            atual = json.loads(p.read_text("utf-8")) if p.exists() else padrao
        except Exception:
            atual = padrao
        resultado = fn(atual)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(atual, ensure_ascii=False), "utf-8")
        os.replace(tmp, p)
    return resultado


def novo_id():
    return secrets.token_hex(8)


def agora_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def txt(v, n):
    return str(v or "")[:n]


def num(v, lo=0, hi=10**9):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0
    return max(lo, min(hi, round(x, 1)))


# ---------------------------------------------------------------- login
_falhas: dict = {}


def _formatar_nome(n: str) -> str:
    """'  gabriel   lima ' -> 'Gabriel Lima' (sem mexer no resto da palavra: 'McDonald' continua igual)."""
    return " ".join(p[:1].upper() + p[1:] for p in n.split())


def nome_canonico(n: str) -> str:
    """O mesmo nome com maiúsculas diferentes é a mesma pessoa: devolve sempre a forma do primeiro login."""
    n = _formatar_nome(n)
    if not n:
        return n
    chave = n.casefold()
    for u in ler("usuarios.json", []):  # caso comum: já existe, só lê (não regrava o arquivo a cada clique)
        if u.casefold() == chave:
            return u

    def achar(lista):
        for u in lista:
            if u.casefold() == chave:
                return u
        lista.append(n)
        return n
    return alterar("usuarios.json", [], achar)


SO_SENHA_PESSOAL = os.environ.get("PAINEL_SO_SENHA_PESSOAL") == "1"  # 1 = a senha comum deixa de funcionar


def _hash_senha(senha: str, sal: bytes | None = None) -> str:
    sal = sal or secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", senha.encode(), sal, 200_000)
    return f"pbkdf2${sal.hex()}${h.hex()}"


def _confere_hash(senha: str, guardado: str) -> bool:
    try:
        _, sal, h = guardado.split("$")
        return hmac.compare_digest(_hash_senha(senha, bytes.fromhex(sal)).split("$")[2], h)
    except Exception:
        return False


def senha_pessoal(nome: str) -> dict | None:
    """{"hash": ..., "v": n} de quem já criou senha própria; None se ainda usa a senha comum."""
    s = ler("senhas.json", {}).get(nome.casefold())
    return s if s and s.get("hash") else None


def versao_senha(nome: str) -> int:
    s = ler("senhas.json", {}).get(nome.casefold())  # a versão fica mesmo depois de zerar a senha
    return int(s.get("v", 0)) if s else 0


def confere_login(nome: str, senha: str) -> bool:
    s = senha_pessoal(nome)
    if s:  # quem tem senha própria só entra com ela
        return _confere_hash(senha, s.get("hash", ""))
    if SO_SENHA_PESSOAL:
        return False
    return hmac.compare_digest(senha.encode(), SENHA.encode())


def assinar(nome, extra=None, dias=SESSAO_DIAS):
    corpo = base64.urlsafe_b64encode(json.dumps({"n": nome, "e": int(time.time()) + dias * 86400,
                                                 "v": versao_senha(nome), **(extra or {})}).encode()).decode()
    sig = hmac.new(CHAVE, corpo.encode(), hashlib.sha256).hexdigest()
    return f"{corpo}.{sig}"


def ler_sessao(valor):
    d = ler_sessao_completa(valor)
    return d["n"] if d else None


def ler_sessao_completa(valor) -> dict | None:
    """Conteúdo do cookie de login. Quem entrou pela agência traz "ag" (agência, canais, se é só leitura)."""
    try:
        corpo, sig = valor.rsplit(".", 1)
        if not hmac.compare_digest(sig, hmac.new(CHAVE, corpo.encode(), hashlib.sha256).hexdigest()):
            return None
        d = json.loads(base64.urlsafe_b64decode(corpo))
        if d["e"] <= time.time():
            return None
        if int(d.get("v", 0)) != versao_senha(d["n"]):  # trocou a senha: as outras sessões saem
            return None
        if SO_SENHA_PESSOAL and not d.get("ag") and not senha_pessoal(d["n"]):
            return None
        return d
    except Exception:
        return None


# ---------------------------------------------------------------- registro de ações
REGISTRO_MAX = 3000


def registrar(autor, acao, alvo="", ip=""):
    """Guarda quem fez o quê (edições, exclusões, comentários, envios, entradas)."""
    item = {"em": agora_iso(), "autor": txt(autor, 40), "acao": txt(acao, 60), "alvo": txt(alvo, 200), "ip": txt(ip, 45)}

    def f(l):
        l.append(item)
        del l[:-REGISTRO_MAX]
    try:
        alterar("registro.json", [], f)
    except OSError as e:
        print("registro:", repr(e), flush=True)


# ---------------------------------------------------------------- medição das avaliações
_medindo = threading.Lock()


def medir_avaliacoes():
    if not _medindo.acquire(blocking=False):
        return
    try:
        hoje = dt.date.today()
        for a in ler("avaliacoes.json", []):
            if not a.get("video_id") or not a.get("publicado"):
                continue
            pub = dt.date.fromisoformat(a["publicado"])
            patch = {}
            for chave, dias, espera in (("real7", 7, 9), ("real28", 28, 30)):
                if a.get(chave) or pub + dt.timedelta(days=espera) > hoje:
                    continue
                try:
                    linhas = ferr.metricas_por_video(pub.isoformat(), (pub + dt.timedelta(days=dias - 1)).isoformat(), 200)
                except ToolError:
                    return
                r = next((l for l in linhas if l.get("video") == a["video_id"]), None)
                if r is None:
                    # o relatório ainda não trouxe o vídeo: tenta de novo depois; só desiste (zero) após 60 dias
                    if pub + dt.timedelta(days=espera + 60) > hoje:
                        continue
                    r = {}
                patch[chave] = {"views": r.get("views", 0), "pct": round(r.get("averageViewPercentage", 0) or 0, 1),
                                "inscritos": r.get("subscribersGained", 0), "curtidas": r.get("likes", 0),
                                "medido_em": hoje.isoformat()}
            if patch:
                def aplicar(lista, i=a["id"], p=patch):
                    for x in lista:
                        if x.get("id") == i:
                            x.update(p)
                alterar("avaliacoes.json", [], aplicar)
    finally:
        _medindo.release()


def limpar_avaliacao(corpo, autor):
    r = corpo.get("resultado") or {}
    mudar = []
    for m in (r.get("mudar") or [])[:8]:
        if isinstance(m, dict):
            mudar.append({"o_que": txt(m.get("o_que"), 300), "por_que": txt(m.get("por_que"), 500), "como": txt(m.get("como"), 500)})
        else:
            mudar.append({"o_que": txt(m, 300), "por_que": "", "como": ""})
    return {
        "id": novo_id(), "autor": txt(autor, 40), "criado_em": agora_iso(),
        "titulo": txt(corpo.get("titulo"), 150) or "(sem título)", "tipo": "longo" if corpo.get("tipo") == "longo" else "short",
        "duracao_s": int(num(corpo.get("duracao_s"), 0, 86400)) or None, "roteiro": txt(corpo.get("roteiro"), 4000),
        "nota": int(num(r.get("nota"), 0, 100)), "previsao_views_7d": int(num(r.get("previsao_views_7d"))),
        "previsao_pct_assistida": num(r.get("previsao_pct_assistida"), 0, 100),
        "resumo": txt(r.get("resumo"), 800), "pontos_fortes": [txt(x, 300) for x in (r.get("pontos_fortes") or [])[:8]],
        "mudar": mudar, "gancho_sugerido": txt(r.get("gancho_sugerido"), 400),
        "titulos": [txt(x, 150) for x in (r.get("titulos") or [])[:5]], "parecido_com": txt(r.get("parecido_com"), 150),
        "video_id": None, "publicado": None, "real7": None, "real28": None,
        **_vinculo(corpo),
    }


def _vinculo(corpo):
    """Avaliação feita a partir de um vídeo programado já nasce ligada a ele."""
    vid, pub = corpo.get("video_id"), corpo.get("publicado")
    if isinstance(vid, str) and RE_VIDEO.match(vid) and isinstance(pub, str) and RE_DATA.match(pub):
        return {"video_id": vid, "publicado": pub}
    return {}


# ---------------------------------------------------------------- recados
RE_IMG = re.compile(r"^data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=]+)$")


# ---------------------------------------------------------------- agendador de upload
def _token_escrita_env():
    # YT_ESCRITA_REFRESH_TOKEN (autorizar.py --escrita) vale para envio e comentários;
    # YT_UPLOAD_REFRESH_TOKEN é o nome antigo, só de envio.
    return token_escrita() or os.environ.get("YT_UPLOAD_REFRESH_TOKEN")


LIMITE_ENVIOS_DIA = int(os.environ.get("PAINEL_ENVIOS_DIA", 20))  # o Google libera 100 envios/dia; o painel trava antes, contra envio repetido sem querer


def _dia_da_cota():
    """A cota do YouTube renova à meia-noite do horário do Pacífico. Devolve (início do dia atual, próxima renovação) em UTC."""
    try:
        from zoneinfo import ZoneInfo
        fuso = ZoneInfo("America/Los_Angeles")
    except Exception:
        fuso = dt.timezone(dt.timedelta(hours=-8))
    agora = dt.datetime.now(fuso)
    inicio = agora.replace(hour=0, minute=0, second=0, microsecond=0)
    return inicio.astimezone(dt.timezone.utc), (inicio + dt.timedelta(days=1)).astimezone(dt.timezone.utc)


def envios_hoje():
    inicio, renova = _dia_da_cota()
    n = 0
    for x in ler("agendamentos.json", []):
        try:
            quando = dt.datetime.fromisoformat(x["criado_em"])
        except (KeyError, ValueError):
            continue
        if quando >= inicio and not (x.get("status") == "erro" and not x.get("video_id")):
            n += 1
    return n, renova


def upload_configurado():
    return bool(_token_escrita_env())


def comentarios_configurado():
    return bool(token_escrita())


_tok_cache = {"t": None, "exp": 0, "rt": None}


def _token_upload():
    if _tok_cache["t"] and _tok_cache["exp"] > time.time() + 60 and _tok_cache["rt"] == _token_escrita_env():
        return _tok_cache["t"]
    cli = ler_cliente()
    r = post_form("https://oauth2.googleapis.com/token", {
        "client_id": cli["client_id"], "client_secret": cli["client_secret"],
        "refresh_token": _token_escrita_env(), "grant_type": "refresh_token"})
    _tok_cache.update(t=r["access_token"], exp=time.time() + int(r.get("expires_in", 3600)), rt=_token_escrita_env())
    return r["access_token"]


def google_escrita(metodo, caminho, params, corpo=None, bruto=None, tipo=None, base="https://www.googleapis.com/youtube/v3/"):
    """Chamada à YouTube Data API com a permissão de escrita (comentários, vídeos, miniaturas)."""
    url = base + caminho + "?" + urllib.parse.urlencode(params)
    dados = bruto if bruto is not None else (json.dumps(corpo).encode() if corpo is not None else None)
    cab = {"Authorization": f"Bearer {_token_upload()}"}
    if dados is not None:
        cab["Content-Type"] = tipo or "application/json"
    req = urllib.request.Request(url, data=dados, method=metodo, headers=cab)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            txt_ = r.read()
            return json.loads(txt_) if txt_ else {}
    except urllib.error.HTTPError as e:
        corpo_err = e.read().decode(errors="replace")
        try:
            msg = json.loads(corpo_err)["error"]["message"]
        except Exception:
            msg = corpo_err[:300]
        if e.code == 403 and "insufficient" in corpo_err.lower():
            msg = "Falta a permissão de escrita. Rode `python autorizar.py --escrita` (README, seção E)."
        raise ErroHTTP(502, f"YouTube {e.code}: {msg}")


def esquecer_tudo():
    with _cache_lock:
        _cache.clear()


def _video_resumo(v):
    sn, st, cd, est = v.get("snippet", {}), v.get("status", {}), v.get("contentDetails", {}), v.get("statistics", {})
    seg = ferr.segundos_iso(cd.get("duration", ""))
    th = sn.get("thumbnails", {})
    mini = (th.get("medium") or th.get("high") or th.get("default") or {}).get("url")
    return {"id": v["id"], "titulo": sn.get("title", ""), "descricao": sn.get("description", ""), "tags": sn.get("tags", []),
            "categoria": sn.get("categoryId"), "publicado": sn.get("publishedAt"), "duracao_s": seg, "short": seg <= 180,
            "visibilidade": st.get("privacyStatus"), "agendado_para": st.get("publishAt"),
            "processamento": st.get("uploadStatus"), "motivo_falha": st.get("failureReason") or st.get("rejectionReason"),
            "views": int(est.get("viewCount", 0)), "curtidas": int(est.get("likeCount", 0)), "comentarios": int(est.get("commentCount", 0)),
            "miniatura": mini}


def esquecer_comentarios():
    with _cache_lock:
        for k in [k for k in _cache if k.startswith("comentarios_recentes")]:
            _cache.pop(k, None)


def _marcar(id_, **campos):
    def f(lista):
        for x in lista:
            if x["id"] == id_:
                x.update(campos)
    alterar("agendamentos.json", [], f)


def enviar_para_youtube(item, caminho: Path, tipo: str):
    try:
        tok = _token_upload()
        infantil = ferr.yt().feito_para_criancas()  # se o Google não responder, o envio falha em vez de ir com a marca errada
        meta = {
            "snippet": {"title": item["titulo"], "description": item["descricao"], "tags": item["tags"], "categoryId": "27"},
            "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": infantil},
        }
        if item.get("publicar_em"):
            meta["status"]["publishAt"] = item["publicar_em"]
        partes = "snippet,status"
        if item.get("idioma"):
            meta["snippet"].update(defaultLanguage=item["idioma"], defaultAudioLanguage=item["idioma"])
            if item.get("traducoes"):  # título e descrição que o YouTube mostra para quem usa outra língua
                meta["localizations"] = item["traducoes"]
                partes += ",localizations"
        tam = caminho.stat().st_size
        c = http.client.HTTPSConnection("www.googleapis.com", timeout=600)
        c.request("POST", f"/upload/youtube/v3/videos?uploadType=resumable&part={partes}",
                  body=json.dumps(meta).encode(), headers={
                      "Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8",
                      "X-Upload-Content-Length": str(tam), "X-Upload-Content-Type": tipo})
        r = c.getresponse()
        corpo = r.read()
        local = r.getheader("Location")
        c.close()
        if r.status != 200 or not local:
            raise RuntimeError(f"Google recusou o início do envio ({r.status}): {corpo[:300].decode(errors='replace')}")
        u = urllib.parse.urlparse(local)
        c = http.client.HTTPSConnection(u.netloc, timeout=3600)
        with caminho.open("rb") as f:
            c.request("PUT", f"{u.path}?{u.query}", body=f, headers={"Content-Type": tipo, "Content-Length": str(tam)})
            r = c.getresponse()
            corpo = r.read()
        c.close()
        if r.status not in (200, 201):
            raise RuntimeError(f"Google recusou o vídeo ({r.status}): {corpo[:300].decode(errors='replace')}")
        vid = json.loads(corpo).get("id")
        _marcar(item["id"], status="agendado" if item.get("publicar_em") else "enviado", video_id=vid, terminado_em=agora_iso())
    except Exception as e:  # noqa: BLE001 - a mensagem vai para a tela
        _marcar(item["id"], status="erro", erro=str(e)[:500], terminado_em=agora_iso())
    finally:
        try:
            caminho.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- conectar canal pelo site (OAuth web)
NOME_PAINEL = os.environ.get("PAINEL_NOME", "Central Ultra")[:40]


def url_publica() -> str:
    """https://dominio do site; vem do .env (o instalar.sh grava MCP_HOST_PUBLICO)."""
    u = os.environ.get("PAINEL_URL") or ("https://" + os.environ["MCP_HOST_PUBLICO"] if os.environ.get("MCP_HOST_PUBLICO") else "")
    return u.rstrip("/")


# PAINEL_GOOGLE_VOLTA: endereço de volta único (no painel ADM) para todos os clientes. Assim o Google Cloud
# precisa de UMA URI só; o ADM repassa a resposta para o site certo, que vem escrito no começo do "state".
VOLTA_CENTRAL = os.environ.get("PAINEL_GOOGLE_VOLTA", "").strip()


def volta_google() -> str:
    return VOLTA_CENTRAL or url_publica() + "/api/google/volta"


def _meu_host() -> str:
    return urllib.parse.urlparse(url_publica()).hostname or ""


# PAINEL_IG_VOLTA: o mesmo esquema para o botão "Conectar Instagram" (uma URI só no app da Meta).
VOLTA_IG_CENTRAL = os.environ.get("PAINEL_IG_VOLTA", "").strip()


def volta_instagram() -> str:
    return VOLTA_IG_CENTRAL or url_publica() + "/api/instagram/volta"


def estado_assinado(nome: str, central: bool | None = None) -> str:
    corpo = base64.urlsafe_b64encode(json.dumps({"n": nome, "e": int(time.time()) + 900, "r": secrets.token_hex(8)}).encode()).decode()
    estado = corpo + "." + hmac.new(CHAVE, b"google:" + corpo.encode(), hashlib.sha256).hexdigest()
    return f"{_meu_host()}~{estado}" if (bool(VOLTA_CENTRAL) if central is None else central) else estado


def confere_estado(estado: str) -> str | None:
    if "~" in estado:
        host, _, estado = estado.partition("~")
        if host != _meu_host():
            return None
    try:
        corpo, sig = estado.rsplit(".", 1)
        if not hmac.compare_digest(sig, hmac.new(CHAVE, b"google:" + corpo.encode(), hashlib.sha256).hexdigest()):
            return None
        d = json.loads(base64.urlsafe_b64decode(corpo))
        return d["n"] if d["e"] > time.time() else None
    except Exception:
        return None


def info_google() -> dict:
    c = conta_google()
    return {"conectado": bool(token_leitura()), "pelo_site": bool(c.get("refresh_token")), "canal": c.get("canal"),
            "escrita": bool(token_escrita()), "em": c.get("em"), "autor": c.get("autor"), "pode_conectar": bool(url_publica()) and (bool(c.get("refresh_token")) or not os.environ.get("YT_REFRESH_TOKEN"))}


# ---------------------------------------------------------------- plano Agência
# PAINEL_AGENCIA_CHAVE: segredo combinado com o site da agência (clientes.sh agencia-ligar grava no .env).
# Com ele o site da agência pede o resumo deste canal pela rede interna e abre o painel já logado.
AGENCIA_CHAVE = os.environ.get("PAINEL_AGENCIA_CHAVE", "").strip()
NIVEIS_AGENCIA = ("leitura", "conversas", "completo")  # só ver números / números e conversas / tudo
_passes_usados: dict = {}


def _iso(v):
    return v.isoformat(timespec="seconds") if isinstance(v, dt.datetime) else v


def tickets_db(so_id: str | None = None) -> list[dict]:
    """Chamados do canal no banco (a regra RLS só deixa ver os deste canal), mais novos primeiro."""
    if so_id:
        ts = db().todos("SELECT id, assunto, autor, status, criado_em, atualizado_em FROM tickets WHERE id = %s", (so_id,))
    else:
        ts = db().todos("SELECT id, assunto, autor, status, criado_em, atualizado_em FROM tickets ORDER BY atualizado_em DESC LIMIT 100")
    msgs: dict = {}
    if ts:
        for m in db().todos("SELECT ticket, de, autor, texto, em FROM ticket_msgs WHERE ticket = ANY(%s) ORDER BY n", ([t["id"] for t in ts],)):
            msgs.setdefault(m["ticket"], []).append({"de": m["de"], "autor": m["autor"], "texto": m["texto"], "em": _iso(m["em"])})
    return [{"id": t["id"], "assunto": t["assunto"], "autor": t["autor"], "status": t["status"], "criado_em": _iso(t["criado_em"]),
             "atualizado_em": _iso(t["atualizado_em"]), "msgs": msgs.get(t["id"], [])} for t in ts]


def vinculo_agencia() -> dict | None:
    """Situação da agência neste canal (dados/agencia.json): pendente, aprovado, recusado ou removido, e o nível.
    O canal aprova e escolhe o nível; sem o arquivo (ligado antes da aprovação existir) vale aprovado e completo."""
    if not AGENCIA_CHAVE:
        return None
    if BANCO_URL:  # no banco: o canal só enxerga o próprio vínculo (função vinculo_do_canal)
        r = db().um("SELECT * FROM vinculo_do_canal()")
        if not r:
            return None
        return {k: _iso(r[k]) for k in ("agencia_apelido", "agencia", "agencia_dominio", "status", "nivel", "pedido_em", "decidido_por", "decidido_em")}
    v = ler("agencia.json", None)
    if not isinstance(v, dict):
        return {"status": "aprovado", "nivel": "completo", "agencia": "", "antigo": True}
    if v.get("nivel") not in NIVEIS_AGENCIA:
        v["nivel"] = "leitura"
    return v
_passes_lock = threading.Lock()


def confere_passe(t: str) -> dict | None:
    """Passe de uso único (60 s) gerado pelo site da agência e assinado com PAINEL_AGENCIA_CHAVE."""
    if not AGENCIA_CHAVE or not t or len(t) > 6000:
        return None
    try:
        corpo, sig = t.rsplit(".", 1)
        if not hmac.compare_digest(sig, hmac.new(AGENCIA_CHAVE.encode(), b"sso:" + corpo.encode(), hashlib.sha256).hexdigest()):
            return None
        d = json.loads(base64.urlsafe_b64decode(corpo))
        agora = time.time()
        if not isinstance(d, dict) or d.get("e", 0) <= agora or d.get("e", 0) > agora + 300 or not d.get("n") or not d.get("r"):
            return None
        with _passes_lock:
            for k in [k for k, v in _passes_usados.items() if v < agora]:
                _passes_usados.pop(k, None)
            if d["r"] in _passes_usados:
                return None
            _passes_usados[d["r"]] = d["e"]
        return d
    except Exception:
        return None


def _ag_limpo(ag) -> dict:
    """Só o que o painel precisa do passe: nome e endereço da agência, canais, cor e logo."""
    ag = ag if isinstance(ag, dict) else {}
    u = str(ag.get("u") or "")
    if not re.match(r"^https://[a-z0-9.-]+/$", u):
        u = ""
    canais = []
    for c in (ag.get("c") or [])[:40]:
        if isinstance(c, list) and len(c) == 2 and re.match(r"^[a-z0-9][a-z0-9-]{1,23}$", str(c[0])):
            canais.append([str(c[0]), txt(c[1], 60)])
    cor = str(ag.get("cor") or "")
    return {"n": txt(ag.get("n"), 60), "u": u, "c": canais, "cor": cor if cor in ("azul", "roxo", "laranja", "rosa", "grafite", "verde") else "",
            "logo": bool(ag.get("logo")), "a": str(ag.get("a") or "") if re.match(r"^[a-z0-9][a-z0-9-]{1,23}$", str(ag.get("a") or "")) else ""}


def _tenta(fn, erros, rotulo):
    try:
        return fn()
    except (ToolError, ErroHTTP) as e:
        erros[rotulo] = str(getattr(e, "msg", e))[:300]
    except Exception as e:  # noqa: BLE001
        print("agência:", rotulo, repr(e), flush=True)
        erros[rotulo] = "erro interno"
    return None


def resumo_para_agencia() -> dict:
    """Números do card do canal no site da agência (usa o mesmo cache das telas)."""
    v = vinculo_agencia() or {}
    vinc = {"status": v.get("status"), "nivel": v.get("nivel")}
    if v.get("status") != "aprovado":  # sem aprovação do canal, a agência não vê números
        return {"painel": NOME_PAINEL, "vinculo": vinc, "erros": {}}
    erros: dict = {}
    g, i = info_google(), ig.info()
    out = {"painel": NOME_PAINEL, "teste": teste_info(), "google": {"conectado": g["conectado"], "canal": g.get("canal")},
           "instagram": {"conectado": i["conectado"], "usuario": i.get("usuario"), "vence": i.get("vence")}, "erros": erros, "vinculo": vinc}
    t = teste_info()
    if t and t["acabou"]:
        return out
    if g["conectado"]:
        yt = {}
        yt["resumo"] = _tenta(lambda: chamar("canal_resumo", {})[0], erros, "yt")
        if yt["resumo"]:
            yt["comparar"] = _tenta(lambda: chamar("comparar_periodos", {"dias": 28})[0], erros, "yt_comparar")
            dia = _tenta(lambda: chamar("metricas_diarias", {})[0], erros, "yt_diario") or []
            yt["diario"] = [[x.get("day"), x.get("views", 0)] for x in dia][-28:]
            vids = _tenta(lambda: chamar("listar_videos", {"limite": 10})[0], erros, "yt_videos") or []
            pub = [v for v in vids if v.get("visibilidade") == "public" and not v.get("agendado_para")]
            yt["ultimo_video"] = pub[0]["publicado"] if pub else None
            yt["programados"] = sum(1 for v in vids if v.get("agendado_para"))
            if comentarios_configurado():
                com = _tenta(lambda: chamar("comentarios_recentes", {"limite": 50})[0], erros, "yt_comentarios") or []
                yt["sem_resposta"] = sum(1 for c in com if c.get("moderacao") == "publicado" and not c.get("do_canal")
                                         and not c.get("respondido_pelo_canal"))
                yt["em_analise"] = sum(1 for c in com if c.get("moderacao") == "em_analise")
        out["yt"] = yt
    if i["conectado"]:
        igd = {}
        p = _tenta(lambda: chamar("ig_resumo", {})[0], erros, "ig")
        if p:
            igd["perfil"] = {"seguidores": p.get("followers_count"), "posts": p.get("media_count"), "usuario": p.get("username"),
                             "foto": p.get("profile_picture_url")}
            m = _tenta(lambda: chamar("ig_metricas", {})[0], erros, "ig_metricas") or {}
            igd["totais"] = {k: (m.get("totais") or {}).get(k) for k in ("views", "reach", "accounts_engaged", "total_interactions", "seguiram", "deixaram_de_seguir")}
            igd["diario"] = [[x.get("dia"), x.get("alcance", 0)] for x in m.get("por_dia", [])][-28:]
            posts = _tenta(lambda: chamar("ig_posts", {"limite": 5})[0], erros, "ig_posts") or []
            igd["ultimo_post"] = (posts[0].get("publicado") or "")[:10] if posts else None
        out["ig"] = igd
    return out


def relatorio_para_agencia(q: dict) -> dict:
    """Relatório do mês (ou do período) do canal, para o PDF com a marca da agência."""
    if (vinculo_agencia() or {}).get("status") != "aprovado":
        raise ErroHTTP(403, "O canal ainda não aprovou a agência.")
    ini, fim = q.get("inicio", ""), q.get("fim", "")
    if not (RE_DATA.match(ini) and RE_DATA.match(fim)) or ini > fim:
        raise ErroHTTP(400, "Período inválido.")
    erros: dict = {}
    out = {"painel": NOME_PAINEL, "inicio": ini, "fim": fim, "erros": erros}
    if info_google()["conectado"]:
        out["yt"] = {
            "resumo": _tenta(lambda: chamar("canal_resumo", {})[0], erros, "yt"),
            "comparar": _tenta(lambda: chamar("comparar_periodos", {"inicio": ini, "fim": fim})[0], erros, "yt_comparar"),
            "diario": [[x.get("day"), x.get("views", 0)] for x in (_tenta(lambda: chamar("metricas_diarias", {"inicio": ini, "fim": fim})[0], erros, "yt_diario") or [])],
            "melhores": [{k: v.get(k) for k in ("titulo", "views", "averageViewPercentage", "subscribersGained", "nota")}
                         for v in (_tenta(lambda: chamar("melhores_videos", {"inicio": ini, "fim": fim, "top": 5})[0], erros, "yt_melhores") or [])],
            "formatos": _tenta(lambda: chamar("shorts_vs_longos", {"inicio": ini, "fim": fim})[0], erros, "yt_formatos"),
        }
    if ig.info()["conectado"]:
        m = _tenta(lambda: chamar("ig_metricas", {"inicio": ini, "fim": fim})[0], erros, "ig_metricas") or {}
        posts = _tenta(lambda: chamar("ig_posts", {"limite": 40})[0], erros, "ig_posts") or []
        no_mes = [p for p in posts if ini <= (p.get("publicado") or "")[:10] <= fim]
        perfil = _tenta(lambda: chamar("ig_resumo", {})[0], erros, "ig") or {}
        out["ig"] = {"seguidores": perfil.get("followers_count"), "usuario": perfil.get("username"), "totais": m.get("totais") or {},
                     "diario": [[x.get("dia"), x.get("alcance", 0)] for x in m.get("por_dia", [])],
                     "posts_no_periodo": len(no_mes),
                     "melhores": [{k: p.get(k) for k in ("tipo", "legenda", "alcance", "curtidas", "comentarios", "publicado")}
                                  for p in sorted(no_mes, key=lambda p: -(p.get("alcance") or 0))[:5]]}
    return out


# ---------------------------------------------------------------- HTTP
class ErroHTTP(Exception):
    def __init__(self, codigo, msg):
        super().__init__(msg)
        self.codigo, self.msg = codigo, msg


class Painel(BaseHTTPRequestHandler):
    server_version = "painel"
    sys_version = ""

    def log_message(self, fmt, *a):
        pass

    # ---- utilidades
    def ip(self):
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def responder(self, codigo, obj=None, cabecalhos=None, bruto=None, tipo="application/json; charset=utf-8"):
        corpo = bruto if bruto is not None else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        for k, v in (cabecalhos or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(corpo)

    def usuario(self):
        self.sessao = {}
        for parte in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = parte.strip().partition("=")
            if k == COOKIE:
                self.sessao = ler_sessao_completa(v) or {}
                return self.sessao.get("n")
        return None

    def chave_agencia_ok(self) -> bool:
        """Pedido do site da agência: vem direto da VPS (sem passar pelo nginx) e traz a chave combinada."""
        return bool(AGENCIA_CHAVE) and not self.headers.get("X-Real-IP") and self.client_address[0] in ("127.0.0.1", "::1") \
            and hmac.compare_digest((self.headers.get("X-Agencia") or "").encode(), AGENCIA_CHAVE.encode())

    def corpo_json(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0:
            raise ErroHTTP(400, "Tamanho do envio inválido.")
        if n > MAX_JSON:
            raise ErroHTTP(413, "Envio grande demais.")
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except json.JSONDecodeError:
            raise ErroHTTP(400, "JSON inválido.")

    # ---- roteamento
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.rotear("GET")

    def do_POST(self):
        self.rotear("POST")

    def do_PATCH(self):
        self.rotear("PATCH")

    def do_DELETE(self):
        self.rotear("DELETE")

    def rotear(self, metodo):
        url = urllib.parse.urlparse(self.path)
        caminho = url.path
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        try:
            if not caminho.startswith("/api/"):
                if metodo != "GET":
                    raise ErroHTTP(405, "Método não permitido.")
                return self.estatico(caminho)
            if metodo != "GET" and self.headers.get("X-Painel") != "1":
                raise ErroHTTP(403, "Pedido recusado.")  # barra formulários de outros sites (CSRF)
            if caminho == "/api/login" and metodo == "POST":
                return self.login()
            if caminho == "/api/publico" and metodo == "GET":  # tela de entrada: nome do painel e do canal
                return self.responder(200, {"painel": NOME_PAINEL, "canal": conta_google().get("canal") or os.environ.get("PAINEL_CANAL", ""),
                                            "contato": os.environ.get("PAINEL_CONTATO", ""), "teste": teste_info()})
            if caminho.startswith("/api/agencia/"):
                return self.agencia(metodo, caminho, q)
            nome = self.usuario()
            if not nome:
                raise ErroHTTP(401, "Entre com a senha do painel.")
            nome = self.nome = nome_canonico(nome)
            partes = caminho.strip("/").split("/")[1:]
            alvo = partes[0] if partes else ""
            if self.sessao.get("ag"):  # entrou pelo site da agência: vale o que o canal aprovou
                v = vinculo_agencia()
                if not v or v.get("status") != "aprovado":
                    raise ErroHTTP(401, "Este canal não deu (ou tirou) o acesso da agência.")
                nivel = "leitura" if self.sessao.get("ro") else v.get("nivel", "leitura")
                self.nivel_agencia = nivel
                if nivel != "completo":
                    conectar = metodo == "GET" and partes[1:] == ["conectar"] and (
                        (alvo == "google" and not info_google()["conectado"]) or (alvo == "instagram" and not ig.info()["conectado"]))
                    volta = metodo == "GET" and partes[1:] == ["volta"] and alvo in ("google", "instagram")
                    livres = ("sair", "opiniao") + (("recados", "comentarios") if nivel == "conversas" else ())
                    # registro (com IPs), chamados de suporte e, no nível só números, os recados internos ficam só com o canal
                    if alvo in ("registro", "suporte") or (nivel == "leitura" and alvo == "recados"):
                        raise ErroHTTP(403, "Esta parte do painel é só de quem cuida do canal.")
                    ig_coment = nivel == "conversas" and alvo == "instagram" and partes[1:2] == ["comentarios"]
                    if (metodo != "GET" and alvo not in livres and not ig_coment) or alvo == "vinculo" or \
                            (alvo in ("google", "instagram") and partes[1:2] in (["conectar"], ["volta"]) and not (conectar or volta)):
                        raise ErroHTTP(403, "Seu acesso a este canal é só para ver os números." if nivel == "leitura"
                                       else "O canal liberou para a agência só os números e as conversas.")
                elif alvo == "vinculo" and metodo != "GET":
                    raise ErroHTTP(403, "Só o próprio canal muda o acesso da agência.")
            t = teste_info()
            if t and t["acabou"] and alvo not in ("eu", "sair", "opiniao", "senha", "suporte"):
                raise ErroHTTP(402, "O período de teste grátis terminou. Fale com quem te passou o acesso para continuar.")
            if alvo == "opiniao" and metodo == "POST":
                return self.opiniao(nome)
            if alvo == "vinculo":
                return self.vinculo(metodo, nome)
            if alvo == "eu":
                return self.responder(200, self.sobre_mim(nome))
            if alvo == "senha" and metodo == "POST":
                return self.trocar_senha(nome)
            if alvo == "google" and metodo == "GET" and partes[1:] == ["conectar"]:
                return self.google_conectar(nome)
            if alvo == "google" and metodo == "GET" and partes[1:] == ["volta"]:
                return self.google_volta(nome, q)
            if alvo == "instagram":
                return self.instagram(metodo, partes[1:], nome, q)
            if alvo == "registro" and metodo == "GET":
                itens = ler("registro.json", [])[-400:]
                return self.responder(200, {"itens": itens[::-1]})
            if alvo == "sair" and metodo == "POST":
                return self.responder(200, {"ok": True}, {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax"})
            if alvo == "dados" and metodo == "GET" and len(partes) == 2 and partes[1] in FERRAMENTAS:
                res, quando = chamar(partes[1], q, fresco=q.get("fresco") == "1")
                return self.responder(200, {"dados": res, "em": int(quando * 1000)})
            if alvo == "avaliacoes":
                return self.avaliacoes(metodo, partes[1:])
            if alvo == "recados":
                return self.recados(metodo, partes[1:])
            if alvo == "gerenciar":
                return self.gerenciar(metodo, partes[1:])
            if alvo == "comentarios":
                return self.comentarios(metodo, partes[1:])
            if alvo == "agendamentos":
                return self.agendamentos(metodo, partes[1:], q)
            if alvo == "suporte":
                return self.suporte(metodo, partes[1:])
            raise ErroHTTP(404, "Não encontrado.")
        except ErroHTTP as e:
            self.responder(e.codigo, {"erro": e.msg})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001
            print("erro:", repr(e), flush=True)
            self.responder(500, {"erro": "Erro interno no painel."})

    def estatico(self, caminho):
        if caminho in ("", "/"):
            caminho = "/index.html"
        alvo = (PAGINAS / caminho.lstrip("/")).resolve()
        if PAGINAS not in alvo.parents or not alvo.is_file():
            raise ErroHTTP(404, "Página não encontrada.")
        tipo = mimetypes.guess_type(alvo.name)[0] or "application/octet-stream"
        if tipo.startswith("text/") or tipo == "application/javascript":
            tipo += "; charset=utf-8"
        self.responder(200, bruto=alvo.read_bytes(), tipo=tipo)

    def login(self):
        ip, agora = self.ip(), time.time()
        recentes = [t for t in _falhas.get(ip, []) if agora - t < 600]
        if len(recentes) >= 6:
            raise ErroHTTP(429, "Muitas tentativas. Espere 10 minutos.")
        d = self.corpo_json()
        nome = _formatar_nome(txt(d.get("nome"), 30))
        if not nome:
            raise ErroHTTP(400, "Diga seu nome.")
        if not confere_login(nome, str(d.get("senha", ""))):
            _falhas[ip] = recentes + [agora]
            time.sleep(1)
            raise ErroHTTP(401, "Senha errada." if senha_pessoal(nome) or not SO_SENHA_PESSOAL
                           else "Esse nome ainda não tem senha própria. Peça para criarem uma na VPS.")
        _falhas.pop(ip, None)
        nome = nome_canonico(nome)
        registrar(nome, "entrou no painel", "", ip)
        self.responder(200, self.sobre_mim(nome), {"Set-Cookie": self.cookie(nome)})

    def cookie(self, nome):
        return f"{COOKIE}={assinar(nome)}; Path=/; Max-Age={SESSAO_DIAS * 86400}; HttpOnly; Secure; SameSite=Lax"

    def sobre_mim(self, nome):
        s = getattr(self, "sessao", None) or {}
        ag = None
        v = vinculo_agencia()
        if s.get("ag"):
            nivel = "leitura" if s.get("ro") else (v or {}).get("nivel", "leitura")
            ag = {**_ag_limpo(s["ag"]), "so_leitura": nivel == "leitura", "nivel": nivel}
        vinc = None
        if v and not s.get("ag") and not v.get("antigo"):
            vinc = {k: v.get(k) for k in ("status", "nivel", "agencia", "agencia_dominio", "pedido_em", "decidido_por", "decidido_em")}
        return {"nome": nome, "upload": upload_configurado(), "comentarios": comentarios_configurado(),
                "senha_propria": bool(senha_pessoal(nome)), "google": info_google(), "instagram": ig.info(), "painel": NOME_PAINEL,
                "teste": teste_info(), "contato": os.environ.get("PAINEL_CONTATO", ""), "agencia": ag, "vinculo": vinc}

    def vinculo(self, metodo, nome):
        """O canal aprova ou recusa o pedido da agência, muda o nível ou tira o acesso."""
        if metodo == "GET":
            return self.responder(200, {"vinculo": self.sobre_mim(nome)["vinculo"]})
        if metodo != "POST" or self.sessao.get("ag"):
            raise ErroHTTP(403, "Só o próprio canal muda o acesso da agência.")
        d = self.corpo_json()
        acao, nivel = d.get("acao"), d.get("nivel")
        if acao not in ("aprovar", "nivel", "recusar", "remover"):
            raise ErroHTTP(400, "Ação inválida.")
        if acao in ("aprovar", "nivel") and nivel not in NIVEIS_AGENCIA:
            raise ErroHTTP(400, "Escolha o nível de acesso.")
        if not AGENCIA_CHAVE:
            raise ErroHTTP(404, "Nenhuma agência pediu este canal.")

        rot = {"aprovar": "aprovou a agência", "nivel": "mudou o acesso da agência", "recusar": "recusou a agência", "remover": "tirou o acesso da agência"}[acao]
        if BANCO_URL:
            esperados = {"aprovar": ["pendente", "recusado", "removido"], "nivel": ["aprovado"], "recusar": ["pendente"],
                         "remover": ["pendente", "aprovado", "recusado", "removido"]}[acao]
            novo = {"aprovar": "aprovado", "nivel": "aprovado", "recusar": "recusado", "remover": "removido"}[acao]
            atual = vinculo_agencia()
            if not atual:
                raise ErroHTTP(404, "Nenhuma agência pediu este canal.")
            n = db().um("SELECT decidir_vinculo(%s, %s, %s, %s) AS n", (novo, nivel if acao in ("aprovar", "nivel") else None, nome, esperados))["n"]
            if not n:
                raise ErroHTTP(409, "A agência não está com acesso agora." if acao == "nivel" else "Não há pedido esperando aprovação.")
            registrar(nome, rot, (atual.get("agencia") or "") + (f" ({nivel})" if acao in ("aprovar", "nivel") else ""), self.ip())
            return self.responder(200, {"ok": True, "vinculo": self.sobre_mim(nome)["vinculo"]})

        def f(v):
            if not v:
                v.update(status="aprovado", nivel="completo", agencia="")
            st = v.get("status")
            if acao == "aprovar" and st not in ("pendente", "recusado", "removido"):
                raise ErroHTTP(409, "Não há pedido esperando aprovação.")
            if acao == "nivel" and st != "aprovado":
                raise ErroHTTP(409, "A agência não está com acesso agora.")
            if acao == "recusar" and st != "pendente":
                raise ErroHTTP(409, "Não há pedido esperando aprovação.")
            if acao in ("aprovar", "nivel"):
                v.update(status="aprovado", nivel=nivel)
            else:
                v["status"] = "recusado" if acao == "recusar" else "removido"
            v.update(decidido_por=nome, decidido_em=agora_iso())
            return dict(v)
        v = alterar("agencia.json", {}, f)
        registrar(nome, rot, (v.get("agencia") or "") + (f" ({nivel})" if acao in ("aprovar", "nivel") else ""), self.ip())
        return self.responder(200, {"ok": True, "vinculo": self.sobre_mim(nome)["vinculo"]})

    def agencia(self, metodo, caminho, q):
        """/api/agencia/*: resumo e relatório (pedidos do site da agência) e entrada com passe."""
        if caminho == "/api/agencia/entrar" and metodo == "GET":
            d = confere_passe(q.get("t", ""))
            if not d:
                return self.redirecionar("/?agencia=expirou")
            v = vinculo_agencia()
            if not v or v.get("status") != "aprovado":
                return self.redirecionar("/?agencia=" + ("pendente" if v and v.get("status") == "pendente" else "sem_acesso"))
            # "(agência)" no nome: quem entra pela agência nunca vira a mesma pessoa de um login do próprio canal
            nome = nome_canonico((_formatar_nome(txt(d.get("n"), 20)) or "Equipe") + " (agência)")
            extra = {"ag": _ag_limpo(d.get("ag")), "ro": bool(d.get("ro"))}
            ck = f"{COOKIE}={assinar(nome, extra, dias=7)}; Path=/; Max-Age={7 * 86400}; HttpOnly; Secure; SameSite=Lax"
            registrar(nome, "entrou pela agência", extra["ag"]["n"], self.ip())
            ir = {"yt": "/api/google/conectar", "ig": "/api/instagram/conectar"}.get(d.get("ir"), "/")
            self.send_response(302)
            self.send_header("Location", ir)
            self.send_header("Set-Cookie", ck)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        if not self.chave_agencia_ok():
            raise ErroHTTP(404, "Não encontrado.")
        if caminho == "/api/agencia/resumo" and metodo == "GET":
            return self.responder(200, resumo_para_agencia())
        if caminho == "/api/agencia/relatorio" and metodo == "GET":
            return self.responder(200, relatorio_para_agencia(q))
        raise ErroHTTP(404, "Não encontrado.")

    def opiniao(self, nome):
        d = self.corpo_json()
        texto = txt(d.get("texto"), 4000).strip()
        nota = None if d.get("nota") in (None, "") else int(num(d.get("nota"), 0, 10))
        if not texto and nota is None:
            raise ErroHTTP(400, "Escreva sua opinião ou dê uma nota.")
        item = {"id": novo_id(), "autor": nome, "em": agora_iso(), "nota": nota, "texto": texto,
                "aba": txt(d.get("aba"), 30)}

        def f(l):
            l.append(item)
            del l[:-1000]
        alterar("opinioes.json", [], f)
        registrar(nome, "deixou uma opinião", texto[:80], self.ip())
        return self.responder(200, {"ok": True})

    def redirecionar(self, para):
        self.send_response(302)
        self.send_header("Location", para)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def google_conectar(self, nome):
        if not info_google()["pode_conectar"]:
            raise ErroHTTP(409, "Este painel usa a conexão do .env da VPS (README, seção B).")
        if not url_publica():
            raise ErroHTTP(503, "Falta o endereço do site no .env (MCP_HOST_PUBLICO ou PAINEL_URL).")
        cli = ler_cliente()
        self.redirecionar("https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
            "client_id": cli["client_id"], "redirect_uri": volta_google(), "response_type": "code",
            "scope": " ".join(ESCOPOS_SITE), "access_type": "offline", "prompt": "consent",
            "include_granted_scopes": "false", "state": estado_assinado(nome)}))

    def google_volta(self, nome, q):
        if q.get("error"):
            return self.redirecionar("/?google=cancelado")
        quem = confere_estado(q.get("state", ""))
        if not quem or quem.casefold() != nome.casefold() or not q.get("code"):
            return self.redirecionar("/?google=erro")
        cli = ler_cliente()
        try:
            t = post_form("https://oauth2.googleapis.com/token", {
                "code": q["code"], "client_id": cli["client_id"], "client_secret": cli["client_secret"],
                "redirect_uri": volta_google(), "grant_type": "authorization_code"})
        except ToolError as e:
            print("google volta:", e, flush=True)
            return self.redirecionar("/?google=erro")
        if not t.get("refresh_token"):
            return self.redirecionar("/?google=sem_token")
        escopos = set((t.get("scope") or "").split())
        if not {"https://www.googleapis.com/auth/youtube.readonly", "https://www.googleapis.com/auth/yt-analytics.readonly"} <= escopos:
            return self.redirecionar("/?google=faltou_permissao")
        try:
            canal = YouTube(refresh_token=t["refresh_token"]).canal()
        except ToolError:
            return self.redirecionar("/?google=sem_canal")
        gravar(CONTA.name, {"refresh_token": t["refresh_token"], "canal": canal["snippet"].get("title", ""), "canal_id": canal["id"],
                            "escrita": "https://www.googleapis.com/auth/youtube.force-ssl" in escopos
                                       and "https://www.googleapis.com/auth/youtube.upload" in escopos,
                            "autor": nome, "em": agora_iso()})
        os.chmod(CONTA, 0o600)
        esquecer_tudo()
        registrar(nome, "conectou o canal do YouTube", canal["snippet"].get("title", ""), self.ip())
        self.redirecionar("/?google=ok")

    # ---- Suporte: chamados do cliente; quem cuida do painel responde pelo painel ADM (clientes.sh tickets-*)
    # Com PAINEL_BANCO_URL ficam no Postgres (cada canal só vê os próprios); sem ele, em dados/tickets.json.
    def suporte(self, metodo, resto):
        if metodo == "GET" and not resto:
            itens = tickets_db() if BANCO_URL else sorted(ler("tickets.json", []), key=lambda t: t.get("atualizado_em", ""), reverse=True)
            return self.responder(200, {"itens": itens[:100], "contato": os.environ.get("PAINEL_CONTATO", "")})
        if metodo == "POST" and not resto:
            d = self.corpo_json()
            assunto, texto = txt(d.get("assunto"), 120).strip(), txt(d.get("texto"), 4000).strip()
            if not assunto or not texto:
                raise ErroHTTP(400, "Escreva o assunto e a mensagem.")
            agora = agora_iso()
            item = {"id": novo_id(), "assunto": assunto, "autor": self.nome, "criado_em": agora, "atualizado_em": agora,
                    "status": "aberto", "msgs": [{"de": "cliente", "autor": self.nome, "texto": texto, "em": agora}]}
            if BANCO_URL:
                with db().tx() as cur:
                    cur.execute("SELECT count(*) AS n FROM tickets WHERE status <> 'fechado'")
                    if cur.fetchone()["n"] >= 30:
                        raise ErroHTTP(429, "Muitos chamados abertos. Responda ou feche algum antes de abrir outro.")
                    cur.execute("INSERT INTO tickets (id, assunto, autor) VALUES (%s, %s, %s)", (item["id"], assunto, self.nome))
                    cur.execute("INSERT INTO ticket_msgs (ticket, de, autor, texto) VALUES (%s, 'cliente', %s, %s)", (item["id"], self.nome, texto))
            else:
                abertos = [t for t in ler("tickets.json", []) if t.get("status") != "fechado"]
                if len(abertos) >= 30:
                    raise ErroHTTP(429, "Muitos chamados abertos. Responda ou feche algum antes de abrir outro.")
                alterar("tickets.json", [], lambda l: l.append(item))
            registrar(self.nome, "abriu chamado no suporte", assunto, self.ip())
            return self.responder(200, {"ok": True, "item": item})
        if metodo == "POST" and len(resto) in (1, 2) and RE_ID.match(resto[0]):
            id_, acao = resto[0], (resto[1] if len(resto) == 2 else "responder")
            if acao not in ("responder", "fechar", "reabrir"):
                raise ErroHTTP(404, "Não encontrado.")
            texto = txt(self.corpo_json().get("texto"), 4000).strip() if acao == "responder" else ""
            if acao == "responder" and not texto:
                raise ErroHTTP(400, "Escreva a mensagem.")
            agora = agora_iso()
            if BANCO_URL:
                with db().tx() as cur:
                    cur.execute("SELECT 1 FROM tickets WHERE id = %s FOR UPDATE", (id_,))
                    if not cur.fetchone():
                        raise ErroHTTP(404, "Chamado não encontrado.")
                    if acao == "responder":
                        cur.execute("INSERT INTO ticket_msgs (ticket, de, autor, texto) VALUES (%s, 'cliente', %s, %s)", (id_, self.nome, texto))
                    novo = "fechado" if acao == "fechar" else "aberto"
                    cur.execute("UPDATE tickets SET status = %s, atualizado_em = now() WHERE id = %s", (novo, id_))
                item = next((t for t in tickets_db(id_) if t["id"] == id_), None)
            else:
                def f(l):
                    for t in l:
                        if t["id"] == id_:
                            if acao == "responder":
                                t["msgs"].append({"de": "cliente", "autor": self.nome, "texto": texto, "em": agora})
                                t["status"] = "aberto"
                            else:
                                t["status"] = "fechado" if acao == "fechar" else "aberto"
                            t["atualizado_em"] = agora
                            return t
                item = alterar("tickets.json", [], f)
            if not item:
                raise ErroHTTP(404, "Chamado não encontrado.")
            return self.responder(200, {"ok": True, "item": item})
        raise ErroHTTP(404, "Não encontrado.")

    # ---- Instagram (conectar e comentários)
    def instagram(self, metodo, resto, nome, q):
        volta = volta_instagram()
        if metodo == "GET" and resto == ["conectar"]:
            if not ig.info()["pode_conectar"]:
                raise ErroHTTP(409, "Falta IG_APP_ID e IG_APP_SECRET no .env. Por enquanto, cole o token gerado no painel da Meta.")
            if not url_publica():
                raise ErroHTTP(503, "Falta o endereço do site no .env (MCP_HOST_PUBLICO ou PAINEL_URL).")
            return self.redirecionar(ig.url_autorizar(volta, estado_assinado(nome, bool(VOLTA_IG_CENTRAL))))
        if metodo == "GET" and resto == ["volta"]:
            if q.get("error"):
                return self.redirecionar("/?instagram=cancelado")
            quem = confere_estado(q.get("state", ""))
            if not quem or quem.casefold() != nome.casefold() or not q.get("code"):
                return self.redirecionar("/?instagram=erro")
            try:
                p = ig.trocar_codigo(q["code"], volta, nome)
            except (ToolError, KeyError) as e:
                print("instagram volta:", e, flush=True)
                return self.redirecionar("/?" + urllib.parse.urlencode({"instagram": "erro", "motivo": str(e)[:300]}))
            esquecer_tudo()
            registrar(nome, "conectou o Instagram", "@" + str(p.get("username", "")), self.ip())
            return self.redirecionar("/?instagram=ok")
        if metodo == "POST" and resto == ["token"]:
            try:
                d = self.corpo_json()
                p = ig.salvar_token(txt(d.get("token"), 1000), nome, "colado", conta_id=txt(d.get("conta_id"), 30))
            except ToolError as e:
                raise ErroHTTP(400, str(e))
            esquecer_tudo()
            registrar(nome, "conectou o Instagram", "@" + str(p.get("username", "")), self.ip())
            return self.responder(200, {"ok": True, "instagram": ig.info()})
        if metodo == "POST" and resto == ["desconectar"]:
            antes = ig.info().get("usuario") or ""
            ig.desconectar()
            esquecer_tudo()
            registrar(nome, "desconectou o Instagram", "@" + antes, self.ip())
            return self.responder(200, {"ok": True, "instagram": ig.info()})
        if len(resto) >= 2 and resto[0] == "comentarios" and resto[1].isdigit() and len(resto[1]) <= 30:
            cid = resto[1]
            try:
                if metodo == "POST" and resto[2:] == ["responder"]:
                    texto = txt(self.corpo_json().get("texto"), 2200).strip()
                    r = ig.responder(cid, texto)
                    registrar(nome, "respondeu comentário no Instagram", texto[:80], self.ip())
                elif metodo == "POST" and resto[2:] == ["ocultar"]:
                    oculto = bool(self.corpo_json().get("oculto", True))
                    r = ig.ocultar(cid, oculto)
                    registrar(nome, ("ocultou" if oculto else "mostrou") + " comentário no Instagram", cid, self.ip())
                elif metodo == "DELETE" and len(resto) == 2:
                    r = ig.apagar(cid)
                    registrar(nome, "apagou comentário no Instagram", cid, self.ip())
                else:
                    raise ErroHTTP(404, "Não encontrado.")
            except ToolError as e:
                raise ErroHTTP(502, str(e))
            with _cache_lock:
                for k in [k for k in _cache if k.startswith("ig_comentarios")]:
                    _cache.pop(k, None)
            return self.responder(200, {"ok": True, "id": (r or {}).get("id")})
        raise ErroHTTP(404, "Não encontrado.")

    def trocar_senha(self, nome):
        ip, agora = self.ip(), time.time()
        recentes = [t for t in _falhas.get(ip, []) if agora - t < 600]
        if len(recentes) >= 6:
            raise ErroHTTP(429, "Muitas tentativas. Espere 10 minutos.")
        d = self.corpo_json()
        atual, nova = str(d.get("atual", "")), str(d.get("nova", ""))
        if not confere_login(nome, atual):
            _falhas[ip] = recentes + [agora]
            time.sleep(1)
            raise ErroHTTP(400, "A senha atual está errada.")
        if len(nova) < 8 or len(nova) > 200:
            raise ErroHTTP(400, "A senha nova precisa ter pelo menos 8 caracteres.")
        if hmac.compare_digest(nova.encode(), SENHA.encode()):
            raise ErroHTTP(400, "Escolha uma senha diferente da senha comum do painel.")
        chave = nome.casefold()

        def f(tab):
            v = int((tab.get(chave) or {}).get("v", 0)) + 1
            tab[chave] = {"hash": _hash_senha(nova), "v": v, "em": agora_iso()}
        alterar("senhas.json", {}, f)
        registrar(nome, "trocou a própria senha", "", ip)
        # sessão nova para este aparelho; as outras sessões desta pessoa saem
        self.responder(200, {"ok": True}, {"Set-Cookie": self.cookie(nome)})

    # ---- avaliações
    def avaliacoes(self, metodo, resto):
        if metodo == "GET" and not resto:
            threading.Thread(target=medir_avaliacoes, daemon=True).start()
            return self.responder(200, {"itens": sorted(ler("avaliacoes.json", []), key=lambda a: a["criado_em"], reverse=True)})
        if metodo == "POST" and not resto:
            item = limpar_avaliacao(self.corpo_json(), self.nome)
            alterar("avaliacoes.json", [], lambda l: l.append(item))
            return self.responder(200, item)
        if len(resto) == 1 and RE_ID.match(resto[0]):
            id_ = resto[0]
            if metodo == "DELETE":
                tirada = next((x for x in ler("avaliacoes.json", []) if x.get("id") == id_), None)
                alterar("avaliacoes.json", [], lambda l: l.__setitem__(slice(None), [x for x in l if x.get("id") != id_]))
                if tirada:
                    registrar(self.nome, "apagou avaliação", tirada.get("titulo", ""), self.ip())
                return self.responder(200, {"ok": True})
            if metodo == "PATCH":
                d = self.corpo_json()
                vid = d.get("video_id")
                if not isinstance(vid, str) or not RE_VIDEO.match(vid):
                    raise ErroHTTP(400, "Vídeo inválido.")
                vids, _ = chamar("listar_videos", {"limite": "200"})
                v = next((x for x in vids if x["id"] == vid), None)
                if not v:
                    raise ErroHTTP(404, "Esse vídeo não está entre os publicados do canal.")
                alterar("avaliacoes.json", [], lambda l: [x.update(video_id=vid, publicado=v["publicado"]) for x in l if x.get("id") == id_])
                threading.Thread(target=medir_avaliacoes, daemon=True).start()
                return self.responder(200, {"ok": True})
        raise ErroHTTP(404, "Não encontrado.")

    # ---- recados
    def recados(self, metodo, resto):
        pasta = DADOS / "recados_img"
        if metodo == "GET" and not resto:
            itens = ler("recados.json", [])[-300:]
            return self.responder(200, {"itens": itens, "eu": self.nome})
        if metodo == "GET" and len(resto) == 2 and resto[0] == "img" and re.fullmatch(r"[a-f0-9]{16}\.(jpg|png|webp)", resto[1]):
            p = pasta / resto[1]
            if not p.is_file():
                raise ErroHTTP(404, "Imagem não encontrada.")
            tipo = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[resto[1].rsplit(".", 1)[1]]
            return self.responder(200, bruto=p.read_bytes(), tipo=tipo, cabecalhos={"Cache-Control": "private, max-age=86400"})
        if metodo == "POST" and not resto:
            d = self.corpo_json()
            texto = txt(d.get("texto"), 4000).strip()
            img = d.get("imagem")
            item = {"id": novo_id(), "autor": self.nome, "texto": texto, "imagem": None, "criado_em": agora_iso()}
            if img:
                m = RE_IMG.match(str(img))
                if not m:
                    raise ErroHTTP(400, "Imagem inválida.")
                dados = base64.b64decode(m.group(2))
                if len(dados) > 5 * 1024 * 1024:
                    raise ErroHTTP(413, "Imagem grande demais.")
                ext = {"jpeg": "jpg", "png": "png", "webp": "webp"}[m.group(1)]
                pasta.mkdir(exist_ok=True)
                (pasta / f"{item['id']}.{ext}").write_bytes(dados)
                item["imagem"] = f"/api/recados/img/{item['id']}.{ext}"
            if not texto and not item["imagem"]:
                raise ErroHTTP(400, "Recado vazio.")
            alterar("recados.json", [], lambda l: l.append(item))
            return self.responder(200, item)
        if metodo == "DELETE" and len(resto) == 1 and RE_ID.match(resto[0]):
            id_ = resto[0]

            def tirar(l):
                alvo = next((x for x in l if x.get("id") == id_), None)
                if not alvo:
                    return "sumiu"
                if str(alvo.get("autor", "")).casefold() != self.nome.casefold():
                    return "outro"
                l.remove(alvo)
                return alvo
            r = alterar("recados.json", [], tirar)
            if r == "outro":
                raise ErroHTTP(403, "Só quem escreveu pode apagar.")
            if isinstance(r, dict) and r.get("imagem"):
                try:
                    (pasta / r["imagem"].rsplit("/", 1)[1]).unlink()
                except OSError:
                    pass
            return self.responder(200, {"ok": True})
        raise ErroHTTP(404, "Não encontrado.")

    # ---- comentários (responder e ocultar exigem YT_ESCRITA_REFRESH_TOKEN)
    def comentarios(self, metodo, resto):
        if metodo != "POST" or len(resto) != 1 or resto[0] not in ("responder", "remover", "moderar"):
            raise ErroHTTP(404, "Não encontrado.")
        if not comentarios_configurado():
            raise ErroHTTP(503, "Responder e apagar comentários ainda não foi liberado na VPS (README, seção E).")
        d = self.corpo_json()
        cid = d.get("parent_id") if resto[0] == "responder" else d.get("id")
        if not isinstance(cid, str) or not RE_COMENT.match(cid):
            raise ErroHTTP(400, "Comentário inválido.")
        if resto[0] == "responder":
            texto = txt(d.get("texto"), 9000).strip()
            if not texto:
                raise ErroHTTP(400, "Escreva a resposta.")
            r = google_escrita("POST", "comments", {"part": "snippet"}, {"snippet": {"parentId": cid, "textOriginal": texto}})
            registrar(self.nome, "respondeu comentário", texto[:120], self.ip())
            esquecer_comentarios()
            return self.responder(200, {"ok": True, "id": r.get("id")})
        if resto[0] == "moderar":
            acao = {"aprovar": "published", "rejeitar": "rejected"}.get(d.get("acao"))
            if not acao:
                raise ErroHTTP(400, "Ação inválida.")
            google_escrita("POST", "comments/setModerationStatus", {"id": cid, "moderationStatus": acao})
            registrar(self.nome, "aprovou comentário" if acao == "published" else "rejeitou comentário", cid, self.ip())
            esquecer_comentarios()
            return self.responder(200, {"ok": True})
        if d.get("do_canal"):
            google_escrita("DELETE", "comments", {"id": cid})  # comentário do próprio canal: apaga de vez
        else:
            google_escrita("POST", "comments/setModerationStatus", {"id": cid, "moderationStatus": "rejected"})  # de outra pessoa: some do vídeo
        registrar(self.nome, "apagou comentário do canal" if d.get("do_canal") else "ocultou comentário", cid, self.ip())
        esquecer_comentarios()
        return self.responder(200, {"ok": True})

    # ---- gerenciador de vídeos (editar, visibilidade, programar, miniatura, excluir)
    def gerenciar(self, metodo, resto):
        if metodo == "GET" and not resto:
            vids = ferr.yt().videos_recentes(200)
            return self.responder(200, {"itens": [_video_resumo(v) for v in vids], "pode_editar": upload_configurado() and comentarios_configurado()})
        if not resto or not RE_VIDEO.match(resto[0]):
            raise ErroHTTP(404, "Não encontrado.")
        vid = resto[0]
        if not comentarios_configurado():
            raise ErroHTTP(503, "Editar e excluir vídeos precisa da permissão de escrita na VPS (README, seção E).")
        if metodo == "DELETE" and len(resto) == 1:
            try:
                antes = google_escrita("GET", "videos", {"part": "snippet", "id": vid}).get("items") or []
                titulo_antes = antes[0]["snippet"].get("title", "") if antes else ""
            except ErroHTTP:
                titulo_antes = ""
            google_escrita("DELETE", "videos", {"id": vid})
            registrar(self.nome, "excluiu vídeo do YouTube", f"{titulo_antes} ({vid})".strip(), self.ip())
            alterar("agendamentos.json", [], lambda l: [x.update(status="excluido") for x in l if x.get("video_id") == vid])
            esquecer_tudo()
            return self.responder(200, {"ok": True})
        if metodo == "POST" and resto[1:] == ["editar"]:
            d = self.corpo_json()
            atual = google_escrita("GET", "videos", {"part": "snippet,status", "id": vid}).get("items") or []
            if not atual:
                raise ErroHTTP(404, "Vídeo não encontrado no canal.")
            sn, st = atual[0]["snippet"], atual[0]["status"]
            titulo = txt(d.get("titulo"), 100).strip()
            if not titulo or "<" in titulo or ">" in titulo:
                raise ErroHTTP(400, "O título não pode ficar vazio nem ter < ou >.")
            descricao = txt(d.get("descricao"), 5000)
            if "<" in descricao or ">" in descricao:
                raise ErroHTTP(400, "A descrição não pode ter < ou >.")
            tags = [txt(t, 30).strip() for t in (d.get("tags") or []) if str(t).strip()][:30]
            vis = d.get("visibilidade")
            if vis not in ("public", "unlisted", "private", "agendado"):
                raise ErroHTTP(400, "Visibilidade inválida.")
            novo_sn = {"title": titulo, "description": descricao, "tags": tags, "categoryId": sn.get("categoryId") or "27"}
            for k in ("defaultLanguage", "defaultAudioLanguage"):
                if sn.get(k):
                    novo_sn[k] = sn[k]
            novo_st = {"privacyStatus": "private" if vis == "agendado" else vis,
                       "selfDeclaredMadeForKids": st.get("selfDeclaredMadeForKids", st.get("madeForKids", False))}
            for k in ("embeddable", "license", "publicStatsViewable"):
                if k in st:
                    novo_st[k] = st[k]
            if vis == "agendado":
                try:
                    quando = dt.datetime.fromisoformat(str(d.get("publicar_em", "")).replace("Z", "+00:00"))
                except ValueError:
                    raise ErroHTTP(400, "Data de publicação inválida.")
                if quando.tzinfo is None or quando < dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=15):
                    raise ErroHTTP(400, "Escolha uma data pelo menos 15 minutos no futuro.")
                novo_st["publishAt"] = quando.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
            r = google_escrita("PUT", "videos", {"part": "snippet,status"}, {"id": vid, "snippet": novo_sn, "status": novo_st})
            mudou = [n for n, a, b in (("título", sn.get("title"), titulo), ("descrição", sn.get("description", ""), descricao),
                                        ("tags", sn.get("tags", []), tags), ("visibilidade", st.get("privacyStatus"), novo_st["privacyStatus"]),
                                        ("agendamento", st.get("publishAt"), novo_st.get("publishAt"))) if a != b]
            registrar(self.nome, "editou vídeo", f"{titulo} ({vid})" + (f": {', '.join(mudou)}" if mudou else ""), self.ip())
            esquecer_tudo()
            sn2, st2 = r.get("snippet") or novo_sn, r.get("status") or novo_st
            # devolve o que o YouTube gravou: a listagem logo depois ainda pode vir com os dados antigos por alguns segundos
            return self.responder(200, {"ok": True, "salvo": {"titulo": sn2.get("title", ""), "descricao": sn2.get("description", ""),
                                        "tags": sn2.get("tags", []), "visibilidade": st2.get("privacyStatus"), "agendado_para": st2.get("publishAt")}})
        if metodo == "POST" and resto[1:] == ["miniatura"]:
            tipo = self.headers.get("Content-Type", "")
            tam = int(self.headers.get("Content-Length") or 0)
            if tipo not in ("image/jpeg", "image/png"):
                raise ErroHTTP(400, "A miniatura precisa ser JPG ou PNG.")
            if not 0 < tam <= 2 * 1024 * 1024:
                raise ErroHTTP(413, "A miniatura precisa ter até 2 MB.")
            img = self.rfile.read(tam)
            if not (img[:3] == b"\xff\xd8\xff" or img[:8] == b"\x89PNG\r\n\x1a\n"):
                raise ErroHTTP(400, "Esse arquivo não é uma imagem JPG ou PNG.")
            google_escrita("POST", "thumbnails/set", {"videoId": vid}, bruto=img, tipo=tipo, base="https://www.googleapis.com/upload/youtube/v3/")
            registrar(self.nome, "trocou miniatura", vid, self.ip())
            esquecer_tudo()
            return self.responder(200, {"ok": True})
        raise ErroHTTP(404, "Não encontrado.")

    # ---- agendador
    def agendamentos(self, metodo, resto, q):
        if metodo == "GET" and not resto:
            usados, renova = envios_hoje()
            return self.responder(200, {"configurado": upload_configurado(), "limite": LIMITE_ENVIOS_DIA, "usados_hoje": usados,
                                        "renova_em": renova.isoformat().replace("+00:00", "Z"),
                                        "itens": sorted(ler("agendamentos.json", []), key=lambda a: a["criado_em"], reverse=True)[:50]})
        if metodo == "POST" and not resto:
            if not upload_configurado():
                raise ErroHTTP(503, "O agendador ainda não foi configurado na VPS (veja o README).")
            usados, renova = envios_hoje()
            if usados >= LIMITE_ENVIOS_DIA:
                hora = renova.astimezone(dt.timezone(dt.timedelta(hours=-3))).strftime("%H:%M")
                raise ErroHTTP(429, f"Limite de {LIMITE_ENVIOS_DIA} envios por dia atingido. Libera de novo às {hora} (horário de Brasília). "
                                    "Dá para enviar pelo YouTube Studio, que não conta no limite.")
            tam = int(self.headers.get("Content-Length") or 0)
            tipo = self.headers.get("Content-Type", "")
            if not tipo.startswith("video/") or not txt(q.get("arquivo"), 120).lower().endswith(EXT_VIDEO):
                raise ErroHTTP(400, "Envie um arquivo de vídeo (MP4, MOV, WebM…).")
            if not 0 < tam <= MAX_VIDEO:
                raise ErroHTTP(413, "O vídeo precisa ter até 4 GB.")
            titulo = txt(q.get("titulo"), 100).strip()
            if not titulo:
                raise ErroHTTP(400, "Falta o título.")
            publicar = q.get("publicar_em") or None
            if publicar:
                try:
                    quando = dt.datetime.fromisoformat(publicar.replace("Z", "+00:00"))
                except ValueError:
                    raise ErroHTTP(400, "Data de publicação inválida.")
                if quando.tzinfo is None or quando < dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=15):
                    raise ErroHTTP(400, "Escolha uma data pelo menos 15 minutos no futuro.")
                publicar = quando.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
            tags = [t.strip()[:30] for t in txt(q.get("tags"), 400).split(",") if t.strip()][:15]
            item = {"id": novo_id(), "autor": self.nome, "criado_em": agora_iso(), "titulo": titulo,
                    "descricao": txt(q.get("descricao"), 4800), "tags": tags, "publicar_em": publicar,
                    "arquivo": txt(q.get("arquivo"), 120), "tamanho": tam, "status": "recebendo", "video_id": None}
            tmp = DADOS / "envios"
            tmp.mkdir(exist_ok=True)
            caminho = tmp / f"{item['id']}.bin"
            alterar("agendamentos.json", [], lambda l: l.append(item))
            falta = tam
            with caminho.open("wb") as f:
                while falta:
                    bloco = self.rfile.read(min(1 << 20, falta))
                    if not bloco:
                        break
                    if falta == tam and not parece_video(bloco[:16]):
                        f.close()
                        caminho.unlink(missing_ok=True)
                        _marcar(item["id"], status="erro", erro="O arquivo não é um vídeo.")
                        self.close_connection = True
                        raise ErroHTTP(400, "Esse arquivo não é um vídeo. Nada foi enviado ao YouTube.")
                    f.write(bloco)
                    falta -= len(bloco)
            if falta:
                caminho.unlink(missing_ok=True)
                _marcar(item["id"], status="erro", erro="O envio foi interrompido.")
                raise ErroHTTP(400, "O envio foi interrompido.")
            _marcar(item["id"], status="enviando")
            registrar(self.nome, "enviou vídeo", titulo + (f" (programado para {publicar})" if publicar else ""), self.ip())
            threading.Thread(target=enviar_para_youtube, args=(item, caminho, tipo), daemon=True).start()
            return self.responder(200, {"ok": True, "id": item["id"]})
        if metodo == "DELETE" and len(resto) == 1 and RE_ID.match(resto[0]):
            id_ = resto[0]
            alterar("agendamentos.json", [], lambda l: l.__setitem__(slice(None), [x for x in l if not (x["id"] == id_ and x["status"] in ("erro", "agendado", "enviado", "excluido"))]))
            return self.responder(200, {"ok": True})
        raise ErroHTTP(404, "Não encontrado.")


def main():
    if len(SENHA) < 8:
        raise SystemExit("Defina PAINEL_SENHA com pelo menos 8 caracteres.")
    if len(CHAVE) < 32:
        raise SystemExit("Defina PAINEL_CHAVE com pelo menos 32 caracteres aleatórios.")
    DADOS.mkdir(parents=True, exist_ok=True)
    # se o serviço reiniciou no meio de um envio, marca como erro
    alterar("agendamentos.json", [], lambda l: [x.update(status="erro", erro="O servidor reiniciou durante o envio.")
                                                  for x in l if x.get("status") in ("recebendo", "enviando") and x.get("origem") != "mcp"])
    for p in (DADOS / "envios").glob("*.bin") if (DADOS / "envios").exists() else []:
        p.unlink(missing_ok=True)
    srv = ThreadingHTTPServer((HOST, PORTA), Painel)
    srv.daemon_threads = True
    print(f"Painel em http://{HOST}:{PORTA}", flush=True)
    srv.serve_forever()


def cli_zerar_senha(nome):
    """python painel_servidor.py zerar-senha "Nome": apaga a senha própria (a pessoa volta a entrar com a senha comum)."""
    DADOS.mkdir(parents=True, exist_ok=True)
    chave = _formatar_nome(nome).casefold()
    def f(t):
        s = t.get(chave)
        if not s or not s.get("hash"):
            return False
        t[chave] = {"v": int(s.get("v", 0)) + 1}  # sem senha, e todas as sessões dessa pessoa saem
        return True
    r = alterar("senhas.json", {}, f)
    print("Senha própria apagada." if r else "Esse nome não tinha senha própria.")
    if r:
        registrar("(VPS)", "zerou a senha de", _formatar_nome(nome))


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "zerar-senha":
        cli_zerar_senha(sys.argv[2])
    else:
        main()
