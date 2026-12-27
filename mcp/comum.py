"""Partes compartilhadas: credenciais OAuth e chamadas às APIs do YouTube (só leitura)."""
import json, os, time
from pathlib import Path
import urllib.error, urllib.parse, urllib.request

try:  # mensagens de erro chegam ao Claude (em vez de "Error executing tool")
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # usado pelo autorizar.py sem o pacote mcp
    ToolError = RuntimeError

PASTA = Path(os.environ.get("YT_MCP_PASTA", Path(__file__).parent))
CLIENTE = PASTA / "client_secret.json"   # baixado do Google Cloud Console
TOKEN = PASTA / "token.json"             # criado pelo autorizar.py
ESCOPOS = [
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
# Conexão feita pelo botão "Conectar canal" do site: um só token com leitura + escrita.
ESCOPOS_SITE = ESCOPOS + [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]
CONTA = Path(os.environ.get("PAINEL_DADOS", PASTA / "dados")) / "conta_google.json"
_conta_cache: dict = {"mtime": None, "dados": {}}


def conta_google() -> dict:
    """{"refresh_token", "canal", "canal_id", "escrita", "autor", "em"} gravado pelo site; {} se não conectou pelo site."""
    try:
        m = CONTA.stat().st_mtime
    except OSError:
        return {}
    if _conta_cache["mtime"] != m:
        try:
            _conta_cache.update(mtime=m, dados=json.loads(CONTA.read_text("utf-8")))
        except (OSError, ValueError):
            return {}
    return _conta_cache["dados"]


def token_leitura() -> str | None:
    """A conexão feita pelo site vale mais que o .env (é a mais nova)."""
    return conta_google().get("refresh_token") or os.environ.get("YT_REFRESH_TOKEN")


def token_escrita() -> str | None:
    c = conta_google()
    if c.get("refresh_token") and c.get("escrita"):
        return c["refresh_token"]
    return os.environ.get("YT_ESCRITA_REFRESH_TOKEN")


def teste_info() -> dict | None:
    """Período de teste grátis do cliente (PAINEL_TESTE_ATE=AAAA-MM-DD, último dia incluso, horário de Brasília).
    None quando não há teste (cliente pagante ou painel do Ultra)."""
    import datetime as _dt
    v = os.environ.get("PAINEL_TESTE_ATE", "").strip()
    if not v:
        return None
    try:
        ate = _dt.date.fromisoformat(v)
    except ValueError:
        return None
    hoje = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=-3))).date()
    return {"ate": ate.isoformat(), "dias": (ate - hoje).days + 1, "acabou": hoje > ate}


def conferir_teste():
    t = teste_info()
    if t and t["acabou"]:
        raise ToolError("O período de teste grátis deste painel terminou. Fale com quem te passou o acesso para continuar.")


DATA_API = "https://www.googleapis.com/youtube/v3"
ANALYTICS_API = "https://youtubeanalytics.googleapis.com/v2/reports"


def ler_cliente() -> dict:
    # No servidor (VPS) as credenciais vêm de variáveis de ambiente (arquivo .env)
    if os.environ.get("GOOGLE_CLIENT_ID") and os.environ.get("GOOGLE_CLIENT_SECRET"):
        return {"client_id": os.environ["GOOGLE_CLIENT_ID"], "client_secret": os.environ["GOOGLE_CLIENT_SECRET"]}
    if not CLIENTE.exists():
        raise ToolError(f"Falta {CLIENTE.name}. Veja o passo 1 do README.")
    dados = json.loads(CLIENTE.read_text())
    return dados.get("installed") or dados.get("web") or dados


class YouTube:
    def __init__(self, refresh_token: str | None = None):
        self.salvar = False
        if refresh_token:
            self.tok = {"refresh_token": refresh_token}
        elif token_leitura():
            self.tok = {"refresh_token": token_leitura()}
        elif TOKEN.exists():
            self.tok = json.loads(TOKEN.read_text())
            self.salvar = True
        else:
            raise ToolError("O canal do YouTube ainda não foi conectado. Entre no site do painel e clique em \"Conectar canal do YouTube\".")

    # ---------- autenticação ----------
    def _access_token(self) -> str:
        if self.tok.get("access_token") and self.tok.get("expira_em", 0) > time.time() + 60:
            return self.tok["access_token"]
        cli = ler_cliente()
        novo = post_form("https://oauth2.googleapis.com/token", {
            "client_id": cli["client_id"], "client_secret": cli["client_secret"],
            "refresh_token": self.tok["refresh_token"], "grant_type": "refresh_token",
        })
        self.tok["access_token"] = novo["access_token"]
        self.tok["expira_em"] = time.time() + int(novo.get("expires_in", 3600))
        if self.salvar:
            TOKEN.write_text(json.dumps(self.tok, indent=2))
        return self.tok["access_token"]

    def _get(self, url: str, params: dict) -> dict:
        params = {k: v for k, v in params.items() if v not in (None, "")}
        req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}",
                                     headers={"Authorization": f"Bearer {self._access_token()}"})
        return _abrir(req)

    def _enviar(self, metodo: str, url: str, params: dict, corpo: dict) -> dict:
        """Escrita na Data API (precisa do token de escrita, autorizar.py --escrita)."""
        req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}", data=json.dumps(corpo).encode(), method=metodo,
                                     headers={"Authorization": f"Bearer {self._access_token()}", "Content-Type": "application/json"})
        return _abrir(req)

    def video_para_editar(self, video_id: str) -> dict:
        d = self._get(f"{DATA_API}/videos", {"part": "snippet,status,localizations", "id": video_id})
        if not d.get("items"):
            raise ToolError(f"Vídeo {video_id} não encontrado neste canal.")
        return d["items"][0]

    def salvar_video(self, video_id: str, snippet: dict, status: dict, traducoes: dict | None = None) -> dict:
        """traducoes = "localizations" do YouTube, o conjunto inteiro. None não mexe nas que o vídeo já tem."""
        partes, corpo = "snippet,status", {"id": video_id, "snippet": snippet, "status": status}
        if traducoes is not None:
            partes, corpo["localizations"] = partes + ",localizations", traducoes
        return self._enviar("PUT", f"{DATA_API}/videos", {"part": partes}, corpo)

    # ---------- Data API ----------
    def canal(self) -> dict:
        d = self._get(f"{DATA_API}/channels", {"part": "snippet,statistics,contentDetails,status", "mine": "true"})
        if not d.get("items"):
            raise ToolError("Nenhum canal nesta conta Google.")
        return d["items"][0]

    def feito_para_criancas(self) -> bool:
        """True se o canal está marcado como "feito para crianças" no Studio (Configurações > Canal > Configurações avançadas).
        Quem envia vídeo precisa repetir essa marca: no YouTube, a do vídeo vale mais que a do canal."""
        st = self.canal().get("status") or {}
        return bool(st.get("selfDeclaredMadeForKids", st.get("madeForKids", False)))

    def videos_recentes(self, limite: int = 50) -> list[dict]:
        uploads = self.canal()["contentDetails"]["relatedPlaylists"]["uploads"]
        ids, token = [], None
        while len(ids) < limite:
            d = self._get(f"{DATA_API}/playlistItems", {"part": "contentDetails", "playlistId": uploads,
                                                        "maxResults": 50, "pageToken": token})
            ids += [i["contentDetails"]["videoId"] for i in d.get("items", [])]
            token = d.get("nextPageToken")
            if not token:
                break
        return self.detalhes(ids[:limite])

    def detalhes(self, ids: list[str]) -> list[dict]:
        out = []
        for i in range(0, len(ids), 50):
            d = self._get(f"{DATA_API}/videos", {"part": "snippet,contentDetails,statistics,status", "id": ",".join(ids[i:i + 50])})
            out += d.get("items", [])
        return out

    def comentarios(self, video_id: str | None = None, limite: int = 100, moderacao: str = "published") -> list[dict]:
        """Conversas de comentários (comentário + respostas), das mais novas para as mais antigas.
        moderacao: published (públicos), heldForReview (em análise) ou likelySpam (possível spam)."""
        p = {"part": "snippet,replies", "maxResults": 100, "order": "time", "textFormat": "plainText"}
        if moderacao != "published":
            p["moderationStatus"] = moderacao
        if video_id:
            p["videoId"] = video_id
        else:
            p["allThreadsRelatedToChannelId"] = self.canal()["id"]
        out, token = [], None
        while len(out) < limite:
            d = self._get(f"{DATA_API}/commentThreads", {**p, "pageToken": token})
            out += d.get("items", [])
            token = d.get("nextPageToken")
            if not token:
                break
        return out[:limite]

    # ---------- Analytics API ----------
    def relatorio(self, inicio: str, fim: str, metricas: str, dimensoes: str | None = None,
                  filtros: str | None = None, ordenar: str | None = None, limite: int | None = None) -> list[dict]:
        d = self._get(ANALYTICS_API, {"ids": "channel==MINE", "startDate": inicio, "endDate": fim,
                                      "metrics": metricas, "dimensions": dimensoes, "filters": filtros,
                                      "sort": ordenar, "maxResults": limite})
        cols = [c["name"] for c in d.get("columnHeaders", [])]
        return [dict(zip(cols, linha)) for linha in d.get("rows", [])]


def _abrir(req) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        corpo = e.read().decode(errors="replace")
        try:
            msg = json.loads(corpo)["error"]
            msg = msg.get("message", msg) if isinstance(msg, dict) else msg
        except Exception:
            msg = corpo[:300]
        raise ToolError(f"Google API {e.code}: {msg}") from None
    except urllib.error.URLError as e:
        raise ToolError(f"Sem conexão com o Google: {e.reason}") from None


def post_form(url: str, dados: dict) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(dados).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    return _abrir(req)


def segundos_iso(dur: str) -> int:
    """PT1M5S -> 65"""
    import re
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", dur or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s
