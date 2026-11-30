"""Instagram (API oficial da Meta, "Instagram API com login do Instagram"): métricas e comentários de uma conta profissional.

Conexão guardada em PAINEL_DADOS/conta_instagram.json (pelo site: botão "Conectar Instagram" ou colando o token
gerado no painel de desenvolvedor da Meta). Também aceita IG_TOKEN no .env.
O token vale 60 dias; este módulo renova sozinho uma vez por dia (a Meta só deixa renovar token com mais de 24 h).
"""
import datetime as dt
import json
import os
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from comum import ToolError, _abrir

VERSAO = os.environ.get("IG_VERSAO", "v23.0")
GRAPH = os.environ.get("IG_GRAPH", f"https://graph.instagram.com/{VERSAO}")  # token "IG..." (login do Instagram)
GRAPH_FB = os.environ.get("IG_GRAPH_FB", f"https://graph.facebook.com/{VERSAO}")  # token "EAA..." (login unificado / Facebook)
ESCOPOS = "instagram_business_basic,instagram_business_manage_comments,instagram_business_manage_insights,instagram_business_content_publish"
ARQ = Path(os.environ.get("PAINEL_DADOS", Path(__file__).parent / "dados")) / "conta_instagram.json"
FUSO_BR = dt.timezone(dt.timedelta(hours=-3))
_lock = threading.Lock()
_falhou_renovar: dict = {}


# ---------------------------------------------------------------- conexão e token
ESCOPOS_FB = ("instagram_basic,instagram_manage_insights,instagram_manage_comments,instagram_content_publish,"
              "pages_show_list,pages_read_engagement,business_management")


def app_meta() -> dict:
    """ID e chave do app da Meta (só para o botão Conectar). Sem eles, dá para colar o token.
    IG_LOGIN=fb: entra pelo Facebook (login unificado; a conta do Instagram precisa estar ligada a uma Página).
    IG_LOGIN=ig (padrão): entra direto pelo Instagram (sem Página do Facebook).
    IG_CONFIG_ID: ID da configuração do "Login do Facebook para Empresas" (se o app pedir configuração em vez de permissões)."""
    modo = os.environ.get("IG_LOGIN", "ig").strip().lower()
    return {"id": os.environ.get("IG_APP_ID", "").strip(), "segredo": os.environ.get("IG_APP_SECRET", "").strip(),
            "modo": "ig" if modo == "ig" else "fb", "config": os.environ.get("IG_CONFIG_ID", "").strip()}


def conta() -> dict:
    tok_env = os.environ.get("IG_TOKEN", "").strip()
    try:
        c = json.loads(ARQ.read_text("utf-8"))
        # token do .env renovado fica no arquivo; se alguém pôs outro IG_TOKEN no .env, vale o novo
        if not (c.get("origem") == "env-renovado" and tok_env and c.get("env_token") != tok_env):
            return c
    except (OSError, ValueError):
        pass
    return {"token": tok_env, "origem": "env", "env_token": tok_env} if tok_env else {}


def _gravar(d: dict):
    ARQ.parent.mkdir(parents=True, exist_ok=True)
    tmp = ARQ.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(ARQ)


def conectado() -> bool:
    return bool(conta().get("token"))


def _token() -> str:
    c = conta()
    if not c.get("token"):
        raise ToolError("O Instagram ainda não está conectado. No site, abra a aba Instagram e clique em Conectar.")
    agora = time.time()
    # renova uma vez por dia; a Meta exige token com mais de 24 h e ainda válido
    ultimo = max(c.get("renovado_em", c.get("criado_em", 0)), _falhou_renovar.get(c["token"], 0))
    if c.get("api") != "fb" and agora - ultimo > 86400 and c.get("expira_em", agora + 1) > agora:
        with _lock:
            try:
                r = _get_bruto("https://graph.instagram.com/refresh_access_token",
                               {"grant_type": "ig_refresh_token", "access_token": c["token"]})
                c.update(token=r["access_token"], renovado_em=agora, expira_em=agora + int(r.get("expires_in", 5184000)))
                if c.get("origem") == "env":
                    c.update(origem="env-renovado", criado_em=agora)
                _gravar(c)
            except (ToolError, OSError, KeyError) as e:
                print("instagram: não renovou o token:", e, flush=True)
                _falhou_renovar[c["token"]] = agora  # tenta de novo amanhã; não trava a leitura
                if c.get("origem") != "env":
                    c["renovado_em"] = agora
                    try:
                        _gravar(c)
                    except OSError:
                        pass
    # login pela Meta sem Página: token de usuário de 60 dias; tenta trocar por um novo uma vez por dia
    app = app_meta()
    if (c.get("api") == "fb" and c.get("expira_em") and c["expira_em"] > agora and agora - ultimo > 86400
            and app["id"] and app["segredo"]):
        with _lock:
            try:
                r = _get_bruto(f"{GRAPH_FB}/oauth/access_token", {"grant_type": "fb_exchange_token", "client_id": app["id"],
                                                                   "client_secret": app["segredo"], "fb_exchange_token": c["token"]})
                c.update(token=r["access_token"], renovado_em=agora, expira_em=max(c["expira_em"], agora + int(r.get("expires_in") or 0)))
            except (ToolError, OSError, KeyError) as e:
                print("instagram: não renovou o token da Meta:", e, flush=True)
                c["renovado_em"] = agora
            try:
                _gravar(c)
            except OSError:
                pass
    return c["token"]


def _abrir_ig(req) -> dict:
    try:
        return _abrir(req)
    except ToolError as e:  # comum._abrir fala em "Google"; aqui é a Meta
        raise ToolError(str(e).replace("Google API", "Instagram").replace("Sem conexão com o Google", "Sem conexão com o Instagram")) from None


def _get_bruto(url: str, params: dict) -> dict:
    return _abrir_ig(urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}"))


def _erro_amigavel(e: ToolError) -> ToolError:
    m = str(e)
    if any(x in m for x in ("Error validating access token", "Session has expired", "Invalid OAuth access token", "Cannot parse access token")):
        return ToolError("O acesso ao Instagram venceu ou foi revogado. No site, aba Instagram, conecte de novo.")
    if ("permission" in m.lower() and ("insights" in m.lower() or "comments" in m.lower())) or "(#10)" in m or "(#200)" in m:
        return ToolError("Falta permissão no app da Meta: instagram_manage_insights (métricas), instagram_manage_comments (comentários) "
                         "e instagram_content_publish (publicar). "
                         "Adicione em Editar permissões, gere o token de novo e cole no site.")
    return e


def _api(token: str) -> str:
    """Token do login do Instagram começa com IG; o do login unificado (Facebook / usuário do sistema) com EAA."""
    return "ig" if token.startswith("IG") else "fb"


def _base() -> str:
    c = conta()
    return GRAPH_FB if (c.get("api") or _api(c.get("token", ""))) == "fb" else GRAPH


def _eu() -> str:
    """No login do Instagram a conta é "me"; no login unificado é o ID da conta do Instagram."""
    c = conta()
    if (c.get("api") or _api(c.get("token", ""))) == "fb":
        if not c.get("user_id"):
            raise ToolError("Falta o ID da conta do Instagram. No site, aba Instagram, conecte de novo informando o ID.")
        return str(c["user_id"])
    return "me"


def get(caminho: str, params: dict | None = None) -> dict:
    p = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    p["access_token"] = _token()
    caminho = caminho.lstrip("/")
    if caminho == "me" or caminho.startswith("me/"):
        caminho = _eu() + caminho[2:]
    try:
        return _get_bruto(f"{_base()}/{caminho}", p)
    except ToolError as e:
        raise _erro_amigavel(e) from None


def enviar(metodo: str, caminho: str, params: dict | None = None) -> dict:
    p = dict(params or {})
    p["access_token"] = _token()
    dados = urllib.parse.urlencode(p).encode()
    url = f"{_base()}/{caminho.lstrip('/')}"
    if metodo == "DELETE":
        req = urllib.request.Request(f"{url}?{dados.decode()}", method="DELETE")
    else:
        req = urllib.request.Request(url, data=dados, method=metodo, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        return _abrir_ig(req)
    except ToolError as e:
        raise _erro_amigavel(e) from None


def _achar_conta_fb(token: str) -> str | None:
    """Login unificado: acha a conta do Instagram ligada às páginas/ativos que o token enxerga."""
    try:
        d = _get_bruto(f"{GRAPH_FB}/me/accounts", {"fields": "instagram_business_account{id,username}", "limit": 100, "access_token": token})
        for pg in d.get("data", []):
            ig_ = pg.get("instagram_business_account")
            if ig_ and ig_.get("id"):
                return ig_["id"]
    except ToolError:
        pass
    return None


def salvar_token(token: str, autor: str, origem: str, expira_em: float | None = None, conta_id: str | None = None) -> dict:
    """Confere o token na Meta, troca por um de 60 dias quando dá, e grava. Devolve o perfil."""
    token = token.strip()
    if not token or len(token) > 1000 or any(c.isspace() for c in token):
        raise ToolError("Token inválido.")
    conta_id = (conta_id or "").strip()
    if conta_id and not (conta_id.isdigit() and len(conta_id) <= 30):
        raise ToolError("O ID da conta do Instagram tem só números (ex.: 17841400000000000).")
    agora = time.time()
    if _api(token) == "fb":
        uid = conta_id or _achar_conta_fb(token)
        if not uid:
            raise ToolError("Token aceito, mas não achei a conta do Instagram dele. Informe também o ID da conta do Instagram "
                            "(Meta Business Suite → Configurações → Contas do Instagram).")
        try:
            perfil = _get_bruto(f"{GRAPH_FB}/{uid}", {"fields": "id,username,name", "access_token": token})
        except ToolError as e:
            raise ToolError(f"A Meta não aceitou esse token para a conta {uid}: {e}") from None
        _gravar({"token": token, "api": "fb", "user_id": perfil.get("id") or uid, "username": perfil.get("username"),
                 "nome": perfil.get("name"), "origem": origem, "autor": autor, "criado_em": agora, "renovado_em": agora,
                 "expira_em": expira_em,  # token de usuário do sistema não vence
                 "em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")})
        return perfil
    app = app_meta()
    if expira_em is None and app["segredo"]:
        try:  # token curto (1 h) vira longo (60 dias); se já for longo, a Meta recusa e seguimos com ele
            r = _get_bruto("https://graph.instagram.com/access_token",
                           {"grant_type": "ig_exchange_token", "client_secret": app["segredo"], "access_token": token})
            token, expira_em = r["access_token"], agora + int(r.get("expires_in", 5184000))
        except (ToolError, KeyError):
            pass
    try:
        perfil = _get_bruto(f"{GRAPH}/me", {"fields": "user_id,username,name,account_type", "access_token": token})
    except ToolError as e:
        raise ToolError(f"A Meta não aceitou esse token: {e}") from None
    if perfil.get("account_type") not in (None, "BUSINESS", "MEDIA_CREATOR", "CREATOR"):
        raise ToolError("A conta precisa ser profissional (Empresa ou Criador de conteúdo) no app do Instagram.")
    _gravar({"token": token, "api": "ig", "user_id": perfil.get("user_id") or perfil.get("id"), "username": perfil.get("username"),
             "nome": perfil.get("name"), "origem": origem, "autor": autor, "criado_em": agora, "renovado_em": agora,
             "expira_em": expira_em or agora + 5184000,
             "em": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")})
    return perfil


def desconectar():
    try:
        ARQ.unlink()
    except OSError:
        pass


def info() -> dict:
    c = conta()
    exp = c.get("expira_em")
    return {"conectado": bool(c.get("token")), "usuario": c.get("username"), "autor": c.get("autor"), "em": c.get("em"),
            "origem": c.get("origem"), "api": c.get("api") or _api(c.get("token", "")), "pode_conectar": bool(app_meta()["id"] and app_meta()["segredo"]), "login": app_meta()["modo"],
            "vence": dt.datetime.fromtimestamp(exp, FUSO_BR).strftime("%d/%m/%Y") if exp else None}


def url_autorizar(volta: str, estado: str) -> str:
    app = app_meta()
    if app["modo"] == "fb":
        p = {"client_id": app["id"], "redirect_uri": volta, "response_type": "code", "state": estado}
        # igual ao "URL de login" que a Meta mostra na configuração; prompt=login abre a tela que deixa entrar com o Instagram
        p.update({"config_id": app["config"], "display": "popup", "override_default_response_type": "true", "prompt": "login"}
                 if app["config"] else {"scope": ESCOPOS_FB})
        return f"https://www.facebook.com/{VERSAO}/dialog/oauth?" + urllib.parse.urlencode(p)
    return "https://www.instagram.com/oauth/authorize?" + urllib.parse.urlencode({
        "client_id": app["id"], "redirect_uri": volta, "response_type": "code", "scope": ESCOPOS,
        "state": estado, "enable_fb_login": "0", "force_reauth": "true"})


def _paginas_com_instagram(token_usuario: str) -> list[dict]:
    d = _get_bruto(f"{GRAPH_FB}/me/accounts", {"fields": "name,access_token,instagram_business_account{id,username}",
                                               "limit": 100, "access_token": token_usuario})
    return [pg for pg in d.get("data", []) if (pg.get("instagram_business_account") or {}).get("id") and pg.get("access_token")]


def _contas_ig_sem_pagina(token: str) -> list[str]:
    """Login "compatível com o Instagram": a pessoa entra com o Instagram e escolhe a conta no portfólio da empresa.
    Tenta, em ordem: o próprio "me" (quando o login foi pela conta do Instagram), as contas do portfólio e as ligadas ao usuário."""
    achados, diag = [], []

    def tenta(rotulo, url, params):
        try:
            d = _get_bruto(url, {**params, "access_token": token})
            diag.append(f"{rotulo}: {json.dumps(d)[:300]}")
            return d
        except ToolError as e:
            diag.append(f"{rotulo}: erro {e}")
            return {}
    me = tenta("me", f"{GRAPH_FB}/me", {"fields": "id,name"})
    eu_ig = tenta("me-ig", f"{GRAPH_FB}/{me.get('id', 'me')}", {"fields": "id,username"}) if me.get("id") else {}
    if eu_ig.get("username"):
        achados.append(eu_ig["id"])
    for rota in ("instagram_accounts", "assigned_instagram_accounts"):
        for c in tenta(rota, f"{GRAPH_FB}/me/{rota}", {"fields": "id,username"}).get("data", []):
            achados.append(c.get("id"))
    for b in tenta("businesses", f"{GRAPH_FB}/me/businesses", {"fields": "id,name"}).get("data", [])[:10]:
        for rota in ("owned_instagram_accounts", "instagram_accounts", "client_instagram_assets"):
            for c in tenta(f"{b.get('id')}/{rota}", f"{GRAPH_FB}/{b.get('id')}/{rota}", {"fields": "id,username"}).get("data", []):
                achados.append(c.get("id"))
    print("instagram: procurando conta sem Página:", " | ".join(diag), flush=True)
    return [str(x) for x in achados if x and str(x).isdigit()]


def trocar_codigo(codigo: str, volta: str, autor: str) -> dict:
    app = app_meta()
    codigo = codigo.split("#")[0]
    if app["modo"] == "fb":
        # código -> token curto do usuário -> token longo (60 dias) -> token da Página (não vence) ligada ao Instagram
        r = _get_bruto(f"{GRAPH_FB}/oauth/access_token", {"client_id": app["id"], "client_secret": app["segredo"],
                                                          "redirect_uri": volta, "code": codigo})
        curto, expira = r["access_token"], time.time() + int(r.get("expires_in") or 3600)
        longo = curto
        try:
            t = _get_bruto(f"{GRAPH_FB}/oauth/access_token", {"grant_type": "fb_exchange_token", "client_id": app["id"],
                                                               "client_secret": app["segredo"], "fb_exchange_token": curto})
            longo, expira = t["access_token"], time.time() + int(t.get("expires_in") or 5184000)
        except (ToolError, KeyError):
            pass
        # 1) Páginas com Instagram (token da Página não vence)
        try:
            pgs = _paginas_com_instagram(longo)
        except ToolError:
            pgs = []
        # 2) O que a pessoa marcou na tela da Meta (Páginas e contas do Instagram escolhidas)
        escopos = []
        if not pgs:
            try:
                escopos = _get_bruto(f"{GRAPH_FB}/debug_token", {"input_token": longo, "access_token": f"{app['id']}|{app['segredo']}"}
                                     ).get("data", {}).get("granular_scopes", [])
            except ToolError:
                pass
            print("instagram: permissões do login:", json.dumps(escopos)[:800], flush=True)
            ids_pg = {t for e in escopos if e.get("scope", "").startswith("pages_") for t in e.get("target_ids") or []}
            for pid in list(ids_pg)[:20]:
                try:
                    pg = _get_bruto(f"{GRAPH_FB}/{pid}", {"fields": "name,access_token,instagram_business_account{id,username}", "access_token": longo})
                except ToolError:
                    continue
                if (pg.get("instagram_business_account") or {}).get("id") and pg.get("access_token"):
                    pgs.append(pg)
        if pgs:
            pg = pgs[0]
            return salvar_token(pg["access_token"], autor, "site", conta_id=str(pg["instagram_business_account"]["id"]))
        # 3) Conta do Instagram escolhida direto (sem Página): usa o token do usuário (vale 60 dias)
        ids_ig = [t for e in escopos if e.get("scope", "").startswith("instagram_") for t in e.get("target_ids") or []]
        ids_ig += _contas_ig_sem_pagina(longo)
        for igid in dict.fromkeys(str(x) for x in ids_ig):
            try:
                return salvar_token(longo, autor, "site", expira_em=expira, conta_id=igid)
            except ToolError as e:
                print("instagram: conta", igid, "não serviu:", e, flush=True)
        marcados = ", ".join(sorted({e.get("scope", "") for e in escopos})) or "nenhuma"
        raise ToolError("Não achei nenhuma conta do Instagram. A conta precisa ser profissional e, na tela da Meta, é preciso marcar "
                        f"a conta do Instagram (e a Página do Facebook ligada a ela). Permissões que vieram: {marcados}.")
    r = _abrir_ig(urllib.request.Request("https://api.instagram.com/oauth/access_token", method="POST", data=urllib.parse.urlencode({
        "client_id": app["id"], "client_secret": app["segredo"], "grant_type": "authorization_code",
        "redirect_uri": volta, "code": codigo}).encode()))
    if not r.get("access_token") and isinstance(r.get("data"), list) and r["data"]:
        r = r["data"][0]  # algumas versões devolvem {"data": [{...}]}
    return salvar_token(r["access_token"], autor, "site")


# ---------------------------------------------------------------- leitura
def _dia(s: str | None, padrao: dt.date) -> dt.date:
    try:
        return dt.date.fromisoformat(s) if s else padrao
    except ValueError:
        raise ToolError("Datas devem estar no formato AAAA-MM-DD.") from None


def periodo(inicio: str | None, fim: str | None, dias: int = 28) -> tuple[dt.date, dt.date]:
    f = _dia(fim, dt.date.today() - dt.timedelta(days=1))
    i = _dia(inicio, f - dt.timedelta(days=dias - 1))
    if i > f:
        raise ToolError("A data de início precisa ser antes da data de fim.")
    # a Meta guarda as métricas da conta por cerca de 2 anos
    return max(i, dt.date.today() - dt.timedelta(days=730)), f


def _ts(d: dt.date, fim=False) -> int:
    base = dt.datetime.combine(d + dt.timedelta(days=1) if fim else d, dt.time(), FUSO_BR)
    return int(base.timestamp())


def perfil() -> dict:
    campos = "username,name,profile_picture_url,followers_count,follows_count,media_count,biography,website"
    return get("me", {"fields": campos if _base() == GRAPH_FB else "user_id,account_type," + campos})


CAMPOS_POST = "id,caption,media_type,media_product_type,permalink,thumbnail_url,media_url,timestamp,like_count,comments_count"


def posts(limite: int = 30) -> list[dict]:
    out, url, params = [], "me/media", {"fields": CAMPOS_POST, "limit": min(50, limite)}
    while len(out) < limite:
        d = get(url, params)
        out += d.get("data", [])
        prox = (d.get("paging") or {}).get("cursors", {}).get("after")
        if not prox or not d.get("paging", {}).get("next"):
            break
        params = {**params, "after": prox}
    return out[:limite]


def _tipo(p: dict) -> str:
    if p.get("media_product_type") == "REELS":
        return "reel"
    if p.get("media_product_type") == "STORY":
        return "story"
    return {"CAROUSEL_ALBUM": "carrossel", "VIDEO": "vídeo", "IMAGE": "foto"}.get(p.get("media_type"), "post")


METRICAS_POST = {
    "reel": ["reach", "views", "likes", "comments", "saved", "shares", "total_interactions", "ig_reels_avg_watch_time", "ig_reels_video_view_total_time"],
    "story": ["reach", "views", "replies", "shares", "total_interactions", "navigation"],
    "outro": ["reach", "views", "likes", "comments", "saved", "shares", "total_interactions", "follows", "profile_visits"],
}


def metricas_post(p: dict) -> dict:
    tipo = _tipo(p)
    lista = METRICAS_POST.get(tipo, METRICAS_POST["outro"])
    for tentativa in (lista, ["reach", "likes", "comments", "saved", "shares"], ["reach"]):
        try:
            d = get(f"{p['id']}/insights", {"metric": ",".join(tentativa)})
            out = {}
            for m in d.get("data", []):
                v = (m.get("values") or [{}])[0].get("value", m.get("total_value", {}).get("value"))
                out[m["name"]] = v
            return out
        except ToolError as e:
            if "venceu" in str(e) or "Falta permissão" in str(e):
                raise
            continue  # métrica que não vale para esse tipo/época: tenta um conjunto menor
    return {}


def resumo_post(p: dict, com_metricas: bool = True) -> dict:
    r = {"id": p["id"], "tipo": _tipo(p), "legenda": (p.get("caption") or "")[:300], "link": p.get("permalink"),
         "miniatura": p.get("thumbnail_url") or (p.get("media_url") if p.get("media_type") != "VIDEO" else None),
         "publicado": p.get("timestamp"), "curtidas": p.get("like_count", 0), "comentarios": p.get("comments_count", 0)}
    if com_metricas:
        m = metricas_post(p)
        r.update(alcance=m.get("reach"), visualizacoes=m.get("views"), salvamentos=m.get("saved"),
                 compartilhamentos=m.get("shares"), interacoes=m.get("total_interactions"),
                 seguiram=m.get("follows"), visitas_perfil=m.get("profile_visits"))
        if m.get("ig_reels_avg_watch_time") is not None:
            r["tempo_medio_s"] = round(m["ig_reels_avg_watch_time"] / 1000, 1)
        if m.get("likes") is not None:
            r["curtidas"] = m["likes"]
        if m.get("comments") is not None:
            r["comentarios"] = m["comments"]
    return r


def posts_com_metricas(limite: int = 30) -> list[dict]:
    from concurrent.futures import ThreadPoolExecutor
    lista = posts(limite)
    _token()  # renova antes de abrir várias conexões ao mesmo tempo
    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(resumo_post, lista))


def _janelas(i: dt.date, f: dt.date, tam: int = 30):
    while i <= f:
        j = min(f, i + dt.timedelta(days=tam - 1))
        yield i, j
        i = j + dt.timedelta(days=1)


TOTAIS = ["views", "reach", "accounts_engaged", "total_interactions", "likes", "comments", "saves", "shares", "replies",
          "profile_links_taps"]


FORMATOS = {"feed": "FEED", "reels": "REELS", "stories": "STORY"}
POR_FORMATO = ["views", "reach", "total_interactions", "likes", "comments", "saves", "shares"]  # aceitam breakdown=media_product_type


def _metricas_formato(i: dt.date, f: dt.date, tipo: str) -> dict:
    alvo, tot = FORMATOS[tipo], {}
    for a, b in _janelas(i, f):
        for grupo in (POR_FORMATO, *[[m] for m in POR_FORMATO]):  # se o grupo falhar, tenta uma métrica por vez
            try:
                dados = get("me/insights", {"metric": ",".join(grupo), "period": "day", "metric_type": "total_value",
                                            "breakdown": "media_product_type", "since": _ts(a), "until": _ts(b, fim=True)}).get("data", [])
            except ToolError as e:
                if "venceu" in str(e) or "Falta permissão" in str(e):
                    raise
                if len(grupo) > 1:
                    continue
                dados = []
            for m in dados:
                for br in (m.get("total_value") or {}).get("breakdowns", []) or []:
                    for r in br.get("results", []):
                        if alvo in (r.get("dimension_values") or []):
                            tot[m["name"]] = tot.get(m["name"], 0) + (r.get("value") or 0)
                tot.setdefault(m["name"], tot.get(m["name"], 0))
            if len(grupo) > 1:
                break
    return tot


def metricas_conta(inicio: str | None = None, fim: str | None = None, tipo: str | None = None) -> dict:
    """Totais do período + alcance e seguidores por dia. A Meta aceita no máximo 30 dias por pedido: soma janelas.
    tipo (feed, reels, stories) filtra os totais que a Meta separa por formato; o alcance por dia é sempre da conta toda."""
    i, f = periodo(inicio, fim)
    if tipo and tipo not in FORMATOS:
        raise ToolError("tipo deve ser feed, reels ou stories.")
    janelas = list(_janelas(i, f))
    tot: dict = {}
    seguiu = deixou = 0
    for a, b in janelas:
        dados = []
        for grupo in (TOTAIS, ["views", "reach", "accounts_engaged", "total_interactions", "likes", "comments", "saves", "shares"]):
            try:
                dados = get("me/insights", {"metric": ",".join(grupo), "period": "day", "metric_type": "total_value",
                                            "since": _ts(a), "until": _ts(b, fim=True)}).get("data", [])
                break
            except ToolError as e:
                if "venceu" in str(e) or "Falta permissão" in str(e):
                    raise
        try:  # seguiu x deixou de seguir (só para contas com 100+ seguidores)
            dados += get("me/insights", {"metric": "follows_and_unfollows", "period": "day", "metric_type": "total_value",
                                         "breakdown": "follow_type", "since": _ts(a), "until": _ts(b, fim=True)}).get("data", [])
        except ToolError as e:
            if "venceu" in str(e):
                raise
        for m in dados:
            tv = m.get("total_value") or {}
            if m["name"] == "follows_and_unfollows":
                for br in tv.get("breakdowns", []) or []:
                    for r in br.get("results", []):
                        if "FOLLOWER" in r.get("dimension_values", []):
                            seguiu += r.get("value", 0)
                        elif "NON_FOLLOWER" in r.get("dimension_values", []):
                            deixou += r.get("value", 0)
                continue
            tot[m["name"]] = tot.get(m["name"], 0) + (tv.get("value") or 0)
    if seguiu or deixou:
        tot["seguiram"], tot["deixaram_de_seguir"] = seguiu, deixou
    por_dia: dict[str, dict] = {}
    for a, b in janelas:
        for metrica in ("reach", "follower_count"):
            try:
                d = get("me/insights", {"metric": metrica, "period": "day", "since": _ts(a), "until": _ts(b, fim=True)})
            except ToolError as e:
                if "venceu" in str(e):
                    raise
                continue  # follower_count só existe com 100+ seguidores e nos últimos 30 dias
            for m in d.get("data", []):
                for v in m.get("values", []):
                    dia = str(v.get("end_time", ""))[:10]
                    if dia:
                        dia = (dt.date.fromisoformat(dia) - dt.timedelta(days=1)).isoformat()  # end_time é o fim do dia
                        por_dia.setdefault(dia, {"dia": dia})[{"reach": "alcance", "follower_count": "novos_seguidores"}[metrica]] = v.get("value", 0)
    if tipo:
        tot = _metricas_formato(i, f, tipo)
    return {"periodo": {"de": i.isoformat(), "ate": f.isoformat()}, "totais": tot, "tipo": tipo,
            "alcance_somado_de_janelas": len(janelas) > 1,
            "por_dia": [por_dia[k] for k in sorted(por_dia) if i.isoformat() <= k <= f.isoformat()]}


def publico(quem: str = "seguidores", periodo_: str = "this_month") -> dict:
    """Idade, gênero, cidades e países. quem: seguidores | engajados | alcancados. Precisa de 100+ seguidores."""
    metrica = {"seguidores": "follower_demographics", "engajados": "engaged_audience_demographics",
               "alcancados": "reached_audience_demographics"}.get(quem, "follower_demographics")
    out: dict = {"quem": quem, "periodo": periodo_}
    for corte in ("age", "gender", "city", "country"):
        try:
            d = get("me/insights", {"metric": metrica, "period": "lifetime", "metric_type": "total_value",
                                    "breakdown": corte, "timeframe": periodo_})
        except ToolError as e:
            if "venceu" in str(e):
                raise
            out[corte] = None
            out.setdefault("aviso", "A Meta só mostra o público de contas com 100 ou mais seguidores (e com atividade no período).")
            continue
        linhas = []
        for m in d.get("data", []):
            for br in (m.get("total_value") or {}).get("breakdowns", []) or []:
                for r in br.get("results", []):
                    linhas.append({"valor": (r.get("dimension_values") or [""])[0], "contas": r.get("value", 0)})
        out[corte] = sorted(linhas, key=lambda x: -x["contas"])
    if out.get("city"):
        out["city"] = _cidades(out["city"])
    return out


def _cidades(linhas: list[dict]) -> list[dict]:
    """A Meta manda "Cidade, Estado". Acha UF e coordenadas na tabela do IBGE (cidades_br.json)."""
    try:
        tab = json.loads(Path(__file__).with_name("cidades_br.json").read_text("utf-8"))
    except (OSError, ValueError):
        return linhas
    import unicodedata

    def norm(t):
        t = unicodedata.normalize("NFD", t.lower())
        return "".join(c for c in t if unicodedata.category(c) != "Mn").replace("'", " ").replace("-", " ").strip()
    nome_uf = {norm(v): k for k, v in tab["ufs"].items()}
    out = []
    for l in linhas:
        cidade, _, estado = l["valor"].partition(",")
        achou = tab["cidades"].get(norm(cidade)) or []
        uf_dito = nome_uf.get(norm(estado.replace("(state)", "")))
        escolha = next((c for c in achou if c[1] == uf_dito), achou[0] if achou and not uf_dito else None)
        l = {**l, "cidade": cidade.strip()}
        if escolha:
            l.update(uf=escolha[1], lat=escolha[2], lon=escolha[3])
        out.append(l)
    return out


def _coment(c: dict) -> dict:
    return {"id": c["id"], "texto": c.get("text", ""), "autor": c.get("username") or (c.get("from") or {}).get("username"),
            "quando": c.get("timestamp"), "curtidas": c.get("like_count", 0), "oculto": c.get("hidden", False)}


def comentarios(limite: int = 50, post_id: str | None = None, posts_olhados: int = 15) -> list[dict]:
    """Comentários mais novos (de um post ou dos posts recentes), com respostas e se a conta já respondeu."""
    eu = (conta().get("username") or "").lower()
    alvos = [{"id": post_id}] if post_id else [p for p in posts(posts_olhados) if p.get("comments_count")]
    if not post_id:
        alvos_info = {p["id"]: p for p in alvos}
    else:
        alvos_info = {}
    out = []
    campos = "id,text,username,timestamp,like_count,hidden,from,replies{id,text,username,timestamp,hidden}"
    for p in alvos:
        try:
            d = get(f"{p['id']}/comments", {"fields": campos, "limit": 50})
        except ToolError as e:
            if post_id or "venceu" in str(e) or "Falta permissão" in str(e):
                raise
            continue
        info_p = alvos_info.get(p["id"], {})
        for c in d.get("data", []):
            respostas = [_coment(r) for r in (c.get("replies") or {}).get("data", [])]
            out.append({**_coment(c), "post_id": p["id"], "post_link": info_p.get("permalink"),
                        "post_legenda": (info_p.get("caption") or "")[:80], "post_miniatura": info_p.get("thumbnail_url") or info_p.get("media_url"),
                        "respostas": respostas, "respondido": any((r["autor"] or "").lower() == eu for r in respostas),
                        "meu": (c.get("username") or "").lower() == eu})
    out.sort(key=lambda c: c.get("quando") or "", reverse=True)
    return out[:limite]


# ---------------------------------------------------------------- escrita (comentários)
def _id_ok(cid: str) -> str:
    if not cid or not cid.isdigit() or len(cid) > 30:
        raise ToolError("ID de comentário inválido.")
    return cid


def responder(comentario_id: str, texto: str) -> dict:
    texto = (texto or "").strip()
    if not texto or len(texto) > 2200:
        raise ToolError("A resposta precisa ter de 1 a 2.200 caracteres.")
    return enviar("POST", f"{_id_ok(comentario_id)}/replies", {"message": texto})


def ocultar(comentario_id: str, oculto: bool = True) -> dict:
    return enviar("POST", _id_ok(comentario_id), {"hide": "true" if oculto else "false"})


def apagar(comentario_id: str) -> dict:
    return enviar("DELETE", _id_ok(comentario_id))


# ---------------------------------------------------------------- publicar
# A Meta busca cada arquivo por um link público (https). Foto: só JPEG. Vídeo: MP4/MOV (H.264).
# Agendar não existe na API: quem agenda é o painel, que chama publicar() na hora marcada.
TIPOS_POST = ("foto", "carrossel", "reel", "story")


def _conta_id() -> str:
    c = conta()
    return str(c.get("user_id") or _eu())


def _esperar_pronto(cid: str, limite_s: int = 900):
    """Vídeo precisa ser processado pela Meta antes de publicar (status_code FINISHED)."""
    t0 = time.time()
    while True:
        d = get(cid, {"fields": "status_code,status"})
        sc = d.get("status_code")
        if sc in (None, "FINISHED", "PUBLISHED"):
            return
        if sc in ("ERROR", "EXPIRED"):
            raise ToolError("A Meta recusou o arquivo (" + str(d.get("status") or sc) + "). Confira o formato: foto JPEG; "
                            "vídeo MP4 ou MOV em H.264, de 3 s a 15 min (reels) ou até 60 s (story).")
        if time.time() - t0 > limite_s:
            raise ToolError("A Meta demorou demais para processar o vídeo. Tente de novo.")
        time.sleep(5)


def _container(url: str, video: bool, extra: dict) -> str:
    p = dict(extra)
    p["video_url" if video else "image_url"] = url
    return enviar("POST", f"{_conta_id()}/media", p)["id"]


def publicar(tipo: str, legenda: str, midias: list[dict]) -> dict:
    """midias: [{"url": "https://...", "video": bool}]. Devolve {"id", "link"} do post publicado."""
    if tipo not in TIPOS_POST:
        raise ToolError("Tipo de post inválido.")
    if not midias:
        raise ToolError("Falta a foto ou o vídeo.")
    leg = {"caption": legenda[:2200]} if legenda else {}
    if tipo == "carrossel":
        if not 2 <= len(midias) <= 10:
            raise ToolError("Carrossel precisa de 2 a 10 fotos ou vídeos.")
        filhos = [_container(m["url"], m["video"], {"is_carousel_item": "true", **({"media_type": "VIDEO"} if m["video"] else {})}) for m in midias]
        for f in filhos:
            _esperar_pronto(f)
        cid = enviar("POST", f"{_conta_id()}/media", {"media_type": "CAROUSEL", "children": ",".join(filhos), **leg})["id"]
    elif tipo == "reel":
        if not midias[0]["video"]:
            raise ToolError("Reels precisa de um vídeo.")
        cid = _container(midias[0]["url"], True, {"media_type": "REELS", "share_to_feed": "true", **leg})
    elif tipo == "story":
        cid = _container(midias[0]["url"], midias[0]["video"], {"media_type": "STORIES"})
    else:
        if midias[0]["video"]:
            raise ToolError("Para vídeo, use Reels.")
        cid = _container(midias[0]["url"], False, leg)
    _esperar_pronto(cid)
    mid = enviar("POST", f"{_conta_id()}/media_publish", {"creation_id": cid})["id"]
    link = None
    try:
        link = get(str(mid), {"fields": "permalink"}).get("permalink")
    except ToolError:
        pass
    return {"id": str(mid), "link": link}

