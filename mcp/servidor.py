"""MCP do YouTube (só leitura) para acompanhar métricas de um canal.

Uso local (Claude Desktop / Claude Code):   python servidor.py
Uso remoto (conector personalizado no claude.ai):
    MCP_TRANSPORTE=http MCP_SEGREDO=<texto-longo-aleatório> MCP_HOST_PUBLICO=meu-mcp.exemplo.com python servidor.py
    -> URL do conector: https://meu-mcp.exemplo.com/<MCP_SEGREDO>/mcp
"""
import datetime as dt
import ipaddress
import os
import re
import socket
import statistics
import threading
import urllib.error
import urllib.parse
import urllib.request

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from comum import ToolError, YouTube, conferir_teste, segundos_iso, token_escrita, token_leitura

mcp = MCPServer(
    name="youtube-metricas",
    instructions=(
        "Ferramentas para o canal do YouTube autorizado. Quase todas só leem; enviar_video, agendar_video e editar_video ALTERAM o canal: "
        "antes de chamar, confirme com o usuário o vídeo (título) e o que vai mudar. Para enviar vídeo: ache o arquivo com "
        "videos_no_drive (pasta do Drive da conta do canal) e passe o drive_id ao enviar_video; ou passe um link público em url. Datas no formato AAAA-MM-DD; horários de Brasília. "
        "Impressões e CTR de miniatura NÃO existem na YouTube Analytics API: para isso use o CSV do Studio. "
        "Resultados de testes A/B (Testar e comparar) também só aparecem no Studio. "
        "Instagram: ferramentas ig_* (conta profissional conectada no site). ig_responder_comentario, ig_ocultar_comentario e "
        "ig_apagar_comentario ALTERAM a conta: mostre o comentário e o texto e confirme antes."
    ),
)
_yt: YouTube | None = None
_yt_coment: YouTube | None = None


_yt_tok: str | None = None
_yt_coment_tok: str | None = None


def yt() -> YouTube:
    global _yt, _yt_tok
    conferir_teste()
    tok = token_leitura()
    if _yt is None or tok != _yt_tok:  # reconectou pelo site: troca o token sem reiniciar
        _yt, _yt_tok = YouTube(refresh_token=tok), tok
    return _yt


def yt_escrita() -> YouTube:
    """Mesmo token de escrita dos comentários e do painel (YT_ESCRITA_REFRESH_TOKEN)."""
    if not token_escrita():
        raise ToolError("Agendar e editar vídeos precisa da permissão de escrita: no site do painel, clique em "
                        "\"Conectar canal do YouTube\" (ou veja o README, seção E).")
    return yt_comentarios()


def yt_comentarios() -> YouTube:
    conferir_teste()
    """A API de comentários exige a permissão youtube.force-ssl, até para ler: usa o token de escrita."""
    global _yt_coment, _yt_coment_tok
    tok = token_escrita()
    if not tok:
        raise ToolError("Ler comentários precisa da permissão de comentários do Google: no site do painel, clique em "
                        "\"Conectar canal do YouTube\" (ou veja o README, seção E).")
    if _yt_coment is None or tok != _yt_coment_tok:
        _yt_coment, _yt_coment_tok = YouTube(refresh_token=tok), tok
    return _yt_coment


def _periodo(inicio: str | None, fim: str | None, dias: int = 28) -> tuple[str, str]:
    try:
        f = dt.date.fromisoformat(fim) if fim else dt.date.today() - dt.timedelta(days=1)
        i = dt.date.fromisoformat(inicio) if inicio else f - dt.timedelta(days=dias - 1)
    except ValueError:
        raise ToolError("Datas devem estar no formato AAAA-MM-DD.") from None
    if i > f:
        raise ToolError("A data de início precisa ser antes da data de fim.")
    return i.isoformat(), f.isoformat()


_CIDADES_BR: dict | None = None


def _norm(t: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFD", t.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn").replace("'", " ").replace("-", " ").strip()


def _cidades_com_estado(linhas: list[dict] | None) -> tuple[list[dict] | None, list[dict] | None]:
    """Liga cada cidade ao seu estado e coordenadas (tabela do IBGE em cidades_br.json) e soma as views por estado.
    O YouTube só manda o nome da cidade: em nomes repetidos (ex.: Santa Maria) vale a capital ou a primeira da lista."""
    global _CIDADES_BR
    if linhas is None:
        return None, None
    if _CIDADES_BR is None:
        import json
        from pathlib import Path
        arq = Path(__file__).with_name("cidades_br.json")
        _CIDADES_BR = json.loads(arq.read_text(encoding="utf-8")) if arq.exists() else {"ufs": {}, "cidades": {}}
    estados: dict[str, dict] = {}
    out = []
    for l in linhas:
        nome = str(l.get("city", "")).split(",")[0]
        achou = _CIDADES_BR["cidades"].get(_norm(nome))
        l = dict(l)
        if achou:
            _, uf, lat, lon, _cap = achou[0]
            l.update(uf=uf, lat=lat, lon=lon, nome_repetido=len(achou) > 1)
            e = estados.setdefault(uf, {"uf": uf, "estado": _CIDADES_BR["ufs"].get(uf, uf), "views": 0, "cidades": 0})
            e["views"] += l.get("views", 0) or 0
            e["cidades"] += 1
        out.append(l)
    return out, sorted(estados.values(), key=lambda e: -e["views"])


def _titulos(ids: list[str]) -> dict[str, dict]:
    out = {}
    for v in yt().detalhes(ids):
        seg = segundos_iso(v["contentDetails"].get("duration", ""))
        out[v["id"]] = {"titulo": v["snippet"]["title"], "publicado": v["snippet"]["publishedAt"][:10], "duracao_s": seg}
    return out


@mcp.tool(description="Dados gerais do canal: nome, data de criação, inscritos, views totais, número de vídeos e se o canal está marcado como feito para crianças.")
def canal_resumo() -> dict:
    c = yt().canal()
    s, st = c["statistics"], c.get("status") or {}
    return {"feito_para_criancas": bool(st.get("selfDeclaredMadeForKids", st.get("madeForKids", False))),
            "canal": c["snippet"]["title"], "id": c["id"], "criado_em": c["snippet"].get("publishedAt", "")[:10], "inscritos": int(s.get("subscriberCount", 0)),
            "views_totais": int(s.get("viewCount", 0)), "videos": int(s.get("videoCount", 0))}


def _agendado(v: dict) -> str | None:
    """Data/hora (UTC, ISO) em que um vídeo privado vai ficar público, se estiver programado no Studio."""
    stt = v.get("status", {})
    quando = stt.get("publishAt")
    if stt.get("privacyStatus") == "private" and quando:
        try:
            if dt.datetime.fromisoformat(quando.replace("Z", "+00:00")) > dt.datetime.now(dt.timezone.utc):
                return quando
        except ValueError:
            pass
    return None


@mcp.tool(description="Lista os vídeos mais recentes com views, curtidas, comentários, duração, se parece Short (≤ 3 min), visibilidade (public/unlisted/private), se é feito para crianças e, se estiver programado, a data em que vai ao ar.")
def listar_videos(limite: int = 30) -> list[dict]:
    limite = max(1, min(limite, 200))
    out = []
    for v in yt().videos_recentes(limite):
        st, seg = v.get("statistics", {}), segundos_iso(v["contentDetails"].get("duration", ""))
        out.append({"id": v["id"], "titulo": v["snippet"]["title"], "publicado": v["snippet"]["publishedAt"][:10],
                    "duracao_s": seg, "short": seg <= 180, "views": int(st.get("viewCount", 0)),
                    "curtidas": int(st.get("likeCount", 0)), "comentarios": int(st.get("commentCount", 0)),
                    "visibilidade": v.get("status", {}).get("privacyStatus", "public"), "agendado_para": _agendado(v),
                    "feito_para_criancas": bool((v.get("status") or {}).get("madeForKids", False))})
    return out


@mcp.tool(description="Vídeos programados no YouTube Studio que ainda não foram ao ar: título, descrição, tags, duração, se é Short e a data e hora (UTC) de publicação, do mais próximo para o mais distante. Útil para avaliar os vídeos antes de irem ao ar.")
def videos_agendados(limite: int = 100) -> list[dict]:
    out = []
    for v in yt().videos_recentes(max(1, min(limite, 200))):
        quando = _agendado(v)
        if not quando:
            continue
        sn, seg = v["snippet"], segundos_iso(v["contentDetails"].get("duration", ""))
        out.append({"id": v["id"], "titulo": sn["title"], "descricao": (sn.get("description") or "")[:1500],
                    "tags": (sn.get("tags") or [])[:20], "duracao_s": seg, "short": seg <= 180, "agendado_para": quando})
    return sorted(out, key=lambda v: v["agendado_para"])


def _coment(c: dict) -> dict:
    s = c["snippet"]
    return {"id": c["id"], "autor": s.get("authorDisplayName", ""), "autor_canal_id": (s.get("authorChannelId") or {}).get("value"),
            "autor_foto": s.get("authorProfileImageUrl"), "texto": s.get("textDisplay", ""), "curtidas": s.get("likeCount", 0),
            "publicado": s.get("publishedAt")}


@mcp.tool(description="Comentários mais recentes do canal (ou de um vídeo, com video_id), cada um com as respostas, o vídeo, se o canal já respondeu e a situação na moderação (publicado, em análise ou possível spam). Só leitura.")
def comentarios_recentes(limite: int = 50, video_id: str | None = None) -> list[dict]:
    canal_id = yt().canal()["id"]
    limite = max(1, min(limite, 500))
    threads = []
    for situacao, rotulo in (("published", "publicado"), ("heldForReview", "em_analise"), ("likelySpam", "possivel_spam")):
        try:
            lote = yt_comentarios().comentarios(video_id, limite if situacao == "published" else 100, situacao)
        except ToolError:
            if situacao == "published":
                raise
            continue  # moderação indisponível: segue só com os públicos
        for t in lote:
            t["_moderacao"] = rotulo
        threads += lote
    titulos = _titulos(list({t["snippet"].get("videoId") for t in threads if t["snippet"].get("videoId")}))
    out = []
    for t in threads:
        sn = t["snippet"]
        top = _coment(sn["topLevelComment"])
        resp = [_coment(r) for r in reversed((t.get("replies") or {}).get("comments", []))]
        vid = sn.get("videoId")
        out.append({**top, "video_id": vid, "video_titulo": titulos.get(vid, {}).get("titulo", ""),
                    "respostas_total": sn.get("totalReplyCount", 0), "respostas": resp, "pode_responder": sn.get("canReply", False),
                    "do_canal": top["autor_canal_id"] == canal_id, "moderacao": t.get("_moderacao", "publicado"),
                    "respondido_pelo_canal": any(r["autor_canal_id"] == canal_id for r in resp)})
    return sorted(out, key=lambda c: c.get("publicado") or "", reverse=True)


TIPOS = {"shorts": "shorts", "longos": "videoOnDemand", "lives": "liveStream"}
TIPO_DESC = " tipo: shorts, longos ou lives filtra só esse formato (vazio = todos)."


def _ft(filtros: str | None, tipo: str | None) -> str | None:
    """Junta o filtro de formato (Shorts, longos, lives) a outros filtros da Analytics API."""
    if not tipo:
        return filtros
    if tipo not in TIPOS:
        raise ToolError("tipo deve ser shorts, longos ou lives.")
    f = f"creatorContentType=={TIPOS[tipo]}"
    return f"{filtros};{f}" if filtros else f


@mcp.tool(description="Métricas do canal dia a dia: views, minutos assistidos, duração média, inscritos ganhos e perdidos, curtidas e compartilhamentos. Padrão: últimos 28 dias." + TIPO_DESC)
def metricas_diarias(inicio: str | None = None, fim: str | None = None, tipo: str | None = None) -> list[dict]:
    i, f = _periodo(inicio, fim)
    return yt().relatorio(i, f, "views,estimatedMinutesWatched,averageViewDuration,subscribersGained,subscribersLost,likes,shares",
                          dimensoes="day", ordenar="day", filtros=_ft(None, tipo))


@mcp.tool(description="Métricas por vídeo no período (views, minutos, duração média, % média assistida, inscritos, curtidas, comentários, compartilhamentos), com título. Padrão: últimos 28 dias." + TIPO_DESC)
def metricas_por_video(inicio: str | None = None, fim: str | None = None, limite: int = 50, tipo: str | None = None) -> list[dict]:
    i, f = _periodo(inicio, fim)
    linhas = yt().relatorio(i, f, "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained,likes,comments,shares",
                            dimensoes="video", ordenar="-views", limite=max(1, min(limite, 200)), filtros=_ft(None, tipo))
    info = _titulos([l["video"] for l in linhas])
    return [{**info.get(l["video"], {}), **l} for l in linhas]


@mcp.tool(description="Ranking dos melhores vídeos do período por uma nota 0–100 (35% views, 30% % assistida, 20% inscritos por mil views, 15% compartilhamentos por mil views). Padrão: últimos 90 dias." + TIPO_DESC)
def melhores_videos(inicio: str | None = None, fim: str | None = None, top: int = 10, tipo: str | None = None) -> list[dict]:
    i, f = _periodo(inicio, fim, dias=90)
    vs = metricas_por_video(i, f, limite=200, tipo=tipo)
    for v in vs:
        mil = (v["views"] or 0) / 1000 or 1
        v["inscritos_por_mil"] = round(v["subscribersGained"] / mil, 2)
        v["compart_por_mil"] = round(v["shares"] / mil, 2)

    def pos(chave):
        vals = sorted(v[chave] for v in vs)
        return lambda x: 0.5 if len(vals) < 2 else sum(y < x for y in vals) / (len(vals) - 1)

    pv, pp, pi, pc = pos("views"), pos("averageViewPercentage"), pos("inscritos_por_mil"), pos("compart_por_mil")
    for v in vs:
        v["nota"] = round(100 * (0.35 * pv(v["views"]) + 0.30 * pp(v["averageViewPercentage"])
                                 + 0.20 * pi(v["inscritos_por_mil"]) + 0.15 * pc(v["compart_por_mil"])))
    return sorted(vs, key=lambda v: -v["nota"])[:max(1, top)]


@mcp.tool(description="Curva de retenção de um vídeo: para cada ponto da duração (0 a 1), a fração da audiência ainda assistindo e o desempenho relativo a vídeos parecidos (0,5 = na média). Mostra onde o público sai.")
def curva_retencao(video_id: str, inicio: str | None = None, fim: str | None = None) -> dict:
    i, f = _periodo(inicio, fim, dias=365)
    pts = yt().relatorio(i, f, "audienceWatchRatio,relativeRetentionPerformance", dimensoes="elapsedVideoTimeRatio",
                         filtros=f"video=={video_id}", ordenar="elapsedVideoTimeRatio")
    queda = None
    for a, b in zip(pts, pts[1:]):
        d = a["audienceWatchRatio"] - b["audienceWatchRatio"]
        if queda is None or d > queda["queda"]:
            queda = {"no_ponto": b["elapsedVideoTimeRatio"], "queda": round(d, 4)}
    return {"video": video_id, "pontos": pts, "maior_queda": queda}


@mcp.tool(description="De onde vieram as views (feed de Shorts, busca, sugeridos, externo...). Com video_id, só daquele vídeo. Padrão: últimos 28 dias." + TIPO_DESC)
def fontes_de_trafego(inicio: str | None = None, fim: str | None = None, video_id: str | None = None, tipo: str | None = None) -> list[dict]:
    i, f = _periodo(inicio, fim)
    return yt().relatorio(i, f, "views,estimatedMinutesWatched", dimensoes="insightTrafficSourceType",
                          filtros=_ft(f"video=={video_id}" if video_id else None, tipo), ordenar="-views")


@mcp.tool(description="Perfil do público no período: idade e gênero (% dos espectadores com login), países, cidades, aparelhos, "
                      "sistemas, onde o vídeo foi assistido (feed de Shorts, página do vídeo...), termos buscados no YouTube que "
                      "levaram ao canal e sites externos. Com video_id, só daquele vídeo. Cidades vêm com estado (UF) e coordenadas, e há a soma por estado "
                      "feita a partir das cidades. Idade, gênero e cidades só aparecem quando o YouTube tem público suficiente. Padrão: últimos 28 dias." + TIPO_DESC)
def perfil_do_publico(inicio: str | None = None, fim: str | None = None, video_id: str | None = None, tipo: str | None = None) -> dict:
    i, f = _periodo(inicio, fim)
    filtro = _ft(f"video=={video_id}" if video_id else None, tipo)

    def rel(met, dim, filtros=filtro, ordenar=None, limite=None):
        try:
            return yt().relatorio(i, f, met, dimensoes=dim, filtros=filtros, ordenar=ordenar, limite=limite)
        except ToolError:
            return None  # um pedaço que o YouTube não entrega não derruba o resto

    def com(extra):
        return f"{filtro};{extra}" if filtro else extra

    pedidos = {
        "idade_genero": dict(met="viewerPercentage", dim="ageGroup,gender", ordenar="gender,ageGroup"),
        "genero": dict(met="viewerPercentage", dim="gender"),
        "idade": dict(met="viewerPercentage", dim="ageGroup", ordenar="ageGroup"),
        "paises": dict(met="views,estimatedMinutesWatched,averageViewPercentage", dim="country", ordenar="-views", limite=25),
        # só cidades do Brasil: sem o filtro, "Santiago" (Chile) caía em Santiago/RS e entravam cidades de outros países
        "cidades": dict(met="views,estimatedMinutesWatched", dim="city", filtros=com("country==BR"), ordenar="-views", limite=200),
        "dispositivos": dict(met="views,estimatedMinutesWatched", dim="deviceType", ordenar="-views"),
        "sistemas": dict(met="views", dim="operatingSystem", ordenar="-views", limite=10),
        "onde_assistiu": dict(met="views,estimatedMinutesWatched", dim="insightPlaybackLocationType", ordenar="-views"),
        "termos_busca": dict(met="views", dim="insightTrafficSourceDetail", filtros=com("insightTrafficSourceType==YT_SEARCH"), ordenar="-views", limite=25),
        "sites_externos": dict(met="views", dim="insightTrafficSourceDetail", filtros=com("insightTrafficSourceType==EXT_URL"), ordenar="-views", limite=15),
    }
    yt()._access_token()  # renova o acesso uma vez antes de pedir tudo em paralelo
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=5) as ex:
        res = dict(zip(pedidos, ex.map(lambda kw: rel(**kw), pedidos.values())))
    if res["cidades"] is None:  # se o YouTube recusar o filtro de país, pega sem filtro e fica só com o que está na tabela do IBGE
        _cidades_com_estado([])  # carrega a tabela do IBGE
        res["cidades"] = [l for l in (rel(met="views,estimatedMinutesWatched", dim="city", ordenar="-views", limite=200) or [])
                          if not str(l.get("city") or "").strip() or _CIDADES_BR["cidades"].get(_norm(str(l.get("city", "")).split(",")[0]))]
    # linha sem nome = views em que o YouTube não sabe a cidade: vira um total à parte, fora da lista e do mapa
    sem = [l for l in (res["cidades"] or []) if not str(l.get("city") or "").strip()]
    if res["cidades"] is not None:
        res["cidades"] = [l for l in res["cidades"] if str(l.get("city") or "").strip()]
    res["cidades_sem_nome_views"] = sum(int(l.get("views") or 0) for l in sem)
    res["cidades"], res["estados_pelas_cidades"] = _cidades_com_estado(res["cidades"])
    return {"periodo": {"de": i, "ate": f}, **res}


@mcp.tool(description="Compara Shorts, vídeos longos e lives no período: views, minutos, % assistida e inscritos ganhos. Padrão: últimos 28 dias.")
def shorts_vs_longos(inicio: str | None = None, fim: str | None = None) -> list[dict]:
    i, f = _periodo(inicio, fim)
    return yt().relatorio(i, f, "views,estimatedMinutesWatched,averageViewPercentage,subscribersGained",
                          dimensoes="creatorContentType")


@mcp.tool(description="Compara um período com o anterior de mesmo tamanho: views, minutos, inscritos líquidos, com variação %. Padrão: últimos 28 dias vs 28 anteriores. Ou passe inicio e fim (AAAA-MM-DD) para comparar esse intervalo com o de mesmo tamanho logo antes." + TIPO_DESC)
def comparar_periodos(dias: int = 28, inicio: str | None = None, fim: str | None = None, tipo: str | None = None) -> dict:
    if inicio and fim:
        i, f = (dt.date.fromisoformat(x) for x in _periodo(inicio, fim))
        dias = (f - i).days + 1
    else:
        dias = max(1, min(dias, 365))
        f = dt.date.today() - dt.timedelta(days=1)
        i = f - dt.timedelta(days=dias - 1)
    fa, ia = i - dt.timedelta(days=1), i - dt.timedelta(days=dias)
    met = "views,estimatedMinutesWatched,subscribersGained,subscribersLost"

    def tot(a, b):
        r = yt().relatorio(a.isoformat(), b.isoformat(), met, filtros=_ft(None, tipo))
        r = r[0] if r else {}
        return {"views": r.get("views", 0), "minutos": r.get("estimatedMinutesWatched", 0),
                "inscritos_liquidos": r.get("subscribersGained", 0) - r.get("subscribersLost", 0)}

    atual, ant = tot(i, f), tot(ia, fa)
    var = {k: (round((atual[k] / ant[k] - 1) * 100, 1) if ant[k] else None) for k in atual}
    return {"atual": {"de": i.isoformat(), "ate": f.isoformat(), **atual},
            "anterior": {"de": ia.isoformat(), "ate": fa.isoformat(), **ant}, "variacao_pct": var}


@mcp.tool(description="Melhor dia da semana para publicar: mediana das views no dia de publicação e nos 7 dias seguintes, por dia da semana, a partir dos vídeos recentes.")
def melhor_dia_para_postar(limite: int = 60) -> list[dict]:
    vids = [v for v in listar_videos(limite) if v["visibilidade"] == "public"]
    nomes = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
    grupos: dict[int, list[int]] = {}
    for v in vids:
        pub = dt.date.fromisoformat(v["publicado"])
        fim = min(pub + dt.timedelta(days=7), dt.date.today() - dt.timedelta(days=1))
        if fim < pub:
            continue
        r = yt().relatorio(pub.isoformat(), fim.isoformat(), "views", filtros=f"video=={v['id']}")
        grupos.setdefault(pub.weekday(), []).append(r[0]["views"] if r else 0)
    return [{"dia": nomes[d], "videos": len(g), "mediana_views_7d": statistics.median(g)} for d, g in sorted(grupos.items())]


# ---------------------------------------------------------------- escrita (altera o canal)
FUSO_BR = dt.timezone(dt.timedelta(hours=-3))  # Brasília não tem mais horário de verão
_ESCRITA = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True)


def _status_mantido(st: dict) -> dict:
    novo = {"privacyStatus": st.get("privacyStatus"), "selfDeclaredMadeForKids": st.get("selfDeclaredMadeForKids", st.get("madeForKids", False))}
    for k in ("embeddable", "license", "publicStatsViewable", "publishAt"):
        if k in st:
            novo[k] = st[k]
    return novo


def _snippet_mantido(sn: dict) -> dict:
    novo = {"title": sn.get("title", ""), "description": sn.get("description", ""), "tags": sn.get("tags", []),
            "categoryId": sn.get("categoryId") or "27"}
    for k in ("defaultLanguage", "defaultAudioLanguage"):
        if sn.get(k):
            novo[k] = sn[k]
    return novo


def _resposta(r: dict, antes: dict) -> dict:
    sn, st = r.get("snippet", {}), r.get("status", {})
    quando = st.get("publishAt")
    br = dt.datetime.fromisoformat(quando.replace("Z", "+00:00")).astimezone(FUSO_BR).strftime("%d/%m/%Y %H:%M") if quando else None
    return {"ok": True, "video_id": r.get("id"), "titulo": sn.get("title"), "descricao": sn.get("description"), "tags": sn.get("tags", []),
            "visibilidade": st.get("privacyStatus"), "vai_ao_ar_brasilia": br, "titulo_antes": antes.get("title"),
            "studio": f"https://studio.youtube.com/video/{r.get('id')}/edit",
            **({"idioma": sn["defaultLanguage"]} if sn.get("defaultLanguage") else {}),
            **({"titulos_traduzidos": {k: t.get("title") for k, t in r["localizations"].items() if k != sn.get("defaultLanguage")}}
               if r.get("localizations") else {})}


def _data_hora(data_hora: str) -> dt.datetime:
    try:
        quando = dt.datetime.fromisoformat(data_hora.strip().replace("T", " ").replace("/", "-"))
    except ValueError:
        raise ToolError("Use data_hora no formato AAAA-MM-DD HH:MM (horário de Brasília), ex.: 2026-12-05 18:30.") from None
    if quando.tzinfo is None:
        quando = quando.replace(tzinfo=FUSO_BR)
    if quando < dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=15):
        raise ToolError("Escolha um horário pelo menos 15 minutos no futuro.")
    if quando > dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=365 * 2):
        raise ToolError("Data longe demais: o YouTube aceita no máximo uns 2 anos à frente.")
    return quando


def _titulo_ok(titulo: str) -> str:
    titulo = titulo.strip()
    if not titulo or len(titulo) > 100 or "<" in titulo or ">" in titulo:
        raise ToolError("O título precisa ter de 1 a 100 caracteres e não pode ter < ou >.")
    return titulo


def _descricao_ok(descricao: str) -> str:
    if len(descricao) > 5000 or "<" in descricao or ">" in descricao:
        raise ToolError("A descrição pode ter até 5000 caracteres e não pode ter < ou >.")
    return descricao


def _tags_ok(tags: list[str]) -> list[str]:
    tags = [t.strip().lstrip("#") for t in tags if t and t.strip()][:30]
    if sum(len(t) + 2 for t in tags) > 500:
        raise ToolError("As tags somadas passam de 500 caracteres: tire algumas.")
    return tags


_RE_IDIOMA = re.compile(r"^[a-z]{2,3}(-([A-Z]{2}|[A-Z][a-z]{3}|419))?$")


def _idioma_ok(idioma: str) -> str:
    """Código de idioma como o YouTube usa: en, pt-BR, es-419, zh-Hans..."""
    base, _, resto = idioma.strip().replace("_", "-").partition("-")
    i = base.lower() + (("-" + (resto.upper() if len(resto) == 2 else resto.title())) if resto else "")
    if not _RE_IDIOMA.match(i):
        raise ToolError(f"“{idioma}” não é um código de idioma. Exemplos: en, pt-BR, es-419, fr, zh-Hans.")
    return i


def _traducoes_ok(traducoes: dict, original: str) -> dict:
    """{"es-419": {"titulo": "...", "descricao": "..."}} -> formato "localizations" do YouTube, com as mesmas regras do original."""
    novo = {}
    for idioma, t in traducoes.items():
        i = _idioma_ok(idioma)
        if i == original:
            raise ToolError(f"{i} é o idioma original do vídeo: o texto dele vai em titulo e descricao, não em traducoes.")
        try:
            novo[i] = {"title": _titulo_ok(t.get("titulo") or ""), "description": _descricao_ok(t.get("descricao") or "")}
        except ToolError as e:
            raise ToolError(f"Tradução {i}: {e}") from None
    return novo


@mcp.tool(annotations=_ESCRITA, description=(
    "AGENDA a publicação de um vídeo do canal: ele fica privado e o YouTube o deixa público sozinho na data e hora "
    "(horário de Brasília). data_hora no formato AAAA-MM-DD HH:MM, pelo menos 15 minutos no futuro. Só funciona em vídeo "
    "que ainda não foi publicado (privado ou já programado; serve também para mudar a data de um programado). "
    "Use listar_videos ou videos_agendados para achar o video_id e confirme com o usuário antes de chamar."))
def agendar_video(video_id: str, data_hora: str) -> dict:
    quando = _data_hora(data_hora)
    y = yt_escrita()
    v = y.video_para_editar(video_id)
    sn, st = v["snippet"], v["status"]
    if st.get("privacyStatus") in ("public", "unlisted") and not st.get("publishAt"):
        raise ToolError(f"“{sn.get('title')}” já está {'público' if st['privacyStatus'] == 'public' else 'não listado'}. "
                        "O YouTube só agenda vídeos que ainda não foram ao ar (privados).")
    novo_st = _status_mantido(st)
    novo_st.update(privacyStatus="private", publishAt=quando.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    return _resposta(y.salvar_video(video_id, _snippet_mantido(sn), novo_st), sn)


@mcp.tool(annotations=_ESCRITA, description=(
    "EDITA título, descrição, tags, idioma e/ou títulos traduzidos de um vídeo do canal. Só muda o que for passado; o resto "
    "fica igual. tags substitui a lista inteira (lista de textos). Título até 100 caracteres, descrição até 5000, sem < ou >. "
    "idioma é a língua do título e do áudio originais (en, pt-BR, es-419...). traducoes = {\"es-419\": {\"titulo\": \"...\", "
    "\"descricao\": \"...\"}}: o YouTube mostra o texto na língua de quem assiste; só as línguas passadas mudam. "
    "Mostre ao usuário o texto final e confirme antes de chamar."))
def editar_video(video_id: str, titulo: str | None = None, descricao: str | None = None, tags: list[str] | None = None,
                 idioma: str | None = None, traducoes: dict[str, dict[str, str]] | None = None) -> dict:
    if titulo is None and descricao is None and tags is None and idioma is None and not traducoes:
        raise ToolError("Diga o que mudar: titulo, descricao, tags, idioma ou traducoes.")
    y = yt_escrita()
    v = y.video_para_editar(video_id)
    sn = _snippet_mantido(v["snippet"])
    if titulo is not None:
        sn["title"] = _titulo_ok(titulo)
    if descricao is not None:
        sn["description"] = _descricao_ok(descricao)
    if tags is not None:
        sn["tags"] = _tags_ok(tags)
    if idioma is not None:
        sn["defaultLanguage"] = sn["defaultAudioLanguage"] = _idioma_ok(idioma)
    loc = None
    if traducoes:
        original = sn.get("defaultLanguage")
        if not original:
            raise ToolError("Este vídeo não tem idioma original definido: passe também idioma (o do título de hoje).")
        loc = {**(v.get("localizations") or {}), **_traducoes_ok(traducoes, original)}
        if original in loc:  # o YouTube repete o original aqui: acompanha o título novo
            loc[original] = {"title": sn["title"], "description": sn["description"]}
    return _resposta(y.salvar_video(video_id, sn, _status_mantido(v["status"]), loc), v["snippet"])


@mcp.tool(annotations=_ESCRITA, description=(
    "TROCA a miniatura (capa) de um vídeo do canal por uma imagem de um LINK público: JPG ou PNG de até 2 MB, de preferência "
    "1280x720. O YouTube só aceita se o canal tiver o telefone confirmado, e Shorts não usam miniatura própria. "
    "Mostre a imagem ao usuário e confirme antes de chamar."))
def trocar_miniatura(video_id: str, url: str) -> dict:
    link = _link_direto(url)
    _endereco_publico(link)
    try:
        with _baixador.open(urllib.request.Request(link, headers={"User-Agent": "Mozilla/5.0 (youtube-mcp)"}), timeout=60) as r:
            img = r.read(2 * 1024 * 1024 + 1)
    except urllib.error.URLError as e:
        raise ToolError(f"Não consegui baixar a imagem: {getattr(e, 'code', None) or e.reason}. O link está aberto para todos?") from None
    if len(img) > 2 * 1024 * 1024:
        raise ToolError("A miniatura precisa ter até 2 MB.")
    tipo = "image/jpeg" if img[:3] == b"\xff\xd8\xff" else "image/png" if img[:8] == b"\x89PNG\r\n\x1a\n" else None
    if not tipo:
        raise ToolError("O link não é uma imagem JPG ou PNG.")
    p = _painel()
    try:
        p.google_escrita("POST", "thumbnails/set", {"videoId": video_id}, bruto=img, tipo=tipo,
                         base="https://www.googleapis.com/upload/youtube/v3/")
    except p.ErroHTTP as e:
        raise ToolError(f"O YouTube não aceitou a miniatura: {e}") from None
    p.registrar("Claude (conector)", "trocou miniatura", video_id)
    return {"ok": True, "video_id": video_id, "studio": f"https://studio.youtube.com/video/{video_id}/edit"}


# ---------------------------------------------------------------- envio de vídeo (altera o canal)
# O Claude não consegue mandar o arquivo pelo conector: enviar_video baixa o vídeo de um LINK e manda ao YouTube
# com o mesmo código do "Enviar vídeo" do site (mesma lista agendamentos.json e mesmo limite por dia).
_ENVIO = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True)
MAX_BAIXAR = 4 * 1024 * 1024 * 1024  # 4 GB, igual ao site
_ESPERA_SEG = 90  # quanto a ferramenta espera o envio terminar antes de responder "ainda enviando"


def _painel():
    """Funções do site (import tardio: o painel_servidor importa este arquivo)."""
    import painel_servidor
    return painel_servidor


def _link_direto(url: str) -> str:
    """Troca links de compartilhamento do Google Drive e do Dropbox pelo link de download."""
    u = urllib.parse.urlparse(url.strip())
    host = (u.hostname or "").lower()
    if host in ("drive.google.com", "docs.google.com"):
        m = re.search(r"/d/([A-Za-z0-9_-]{10,})", u.path)
        fid = m.group(1) if m else (urllib.parse.parse_qs(u.query).get("id") or [None])[0]
        if fid:
            return f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t"
    if host.endswith("dropbox.com"):
        q = dict(urllib.parse.parse_qsl(u.query))
        q.pop("dl", None)
        q["raw"] = "1"
        return urllib.parse.urlunparse(u._replace(query=urllib.parse.urlencode(q)))
    return url.strip()


def _endereco_publico(url: str) -> None:
    """Só baixa de endereço público da internet (nunca da própria VPS ou da rede interna)."""
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ToolError("O link precisa começar com https:// (ou http://).")
    try:
        ips = {i[4][0] for i in socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))}
    except socket.gaierror:
        raise ToolError(f"Não achei o endereço {u.hostname}.") from None
    for ip in ips:
        if not ipaddress.ip_address(ip.split("%")[0]).is_global:
            raise ToolError("Esse link aponta para um endereço interno. Use um link público (Drive, Dropbox...).")


class _Redirecionar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _endereco_publico(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_baixador = urllib.request.build_opener(_Redirecionar)


def _baixar(url: str, destino, cab: dict | None = None) -> tuple[str, int]:
    """Baixa o vídeo para destino. Devolve (tipo, tamanho)."""
    _endereco_publico(url)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (youtube-mcp)", **(cab or {})})
    try:
        r = _baixador.open(req, timeout=60)
    except urllib.error.HTTPError as e:
        if cab:
            raise ToolError(f"O Google Drive respondeu {e.code} ao baixar o arquivo.") from None
        raise ToolError(f"O link respondeu {e.code}. Confira se ele está aberto para qualquer pessoa.") from None
    except urllib.error.URLError as e:
        raise ToolError(f"Não consegui abrir o link: {e.reason}") from None
    with r:
        tipo = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        tam = int(r.headers.get("Content-Length") or 0)
        if tam > MAX_BAIXAR:
            raise ToolError("O vídeo passa de 4 GB.")
        total, primeiro = 0, True
        with open(destino, "wb") as f:
            while True:
                bloco = r.read(1 << 20)
                if not bloco:
                    break
                if primeiro:
                    primeiro = False
                    if not _painel().parece_video(bloco[:16]):
                        if "html" in tipo:
                            raise ToolError("O link abriu uma página, não o arquivo. No Google Drive, compartilhe como "
                                            "'Qualquer pessoa com o link'; arquivos muito grandes do Drive às vezes pedem "
                                            "confirmação e não baixam sozinhos (use Dropbox ou link direto).")
                        raise ToolError("O arquivo do link não é um vídeo (MP4, MOV, WebM...). Nada foi enviado ao YouTube.")
                total += len(bloco)
                if total > MAX_BAIXAR:
                    raise ToolError("O vídeo passa de 4 GB.")
                f.write(bloco)
    if not total:
        raise ToolError("O link veio vazio.")
    if not tipo.startswith("video/"):
        tipo = "video/mp4" if tipo in ("", "application/octet-stream", "binary/octet-stream") else "video/*"
    return tipo, total


DRIVE_API = "https://www.googleapis.com/drive/v3"
_RE_DRIVE_ID = re.compile(r"^[A-Za-z0-9_-]{10,200}$")


def _drive_id(texto: str) -> str | None:
    """Aceita o ID ou um link do Drive (arquivo ou pasta)."""
    texto = (texto or "").strip()
    if _RE_DRIVE_ID.match(texto):
        return texto
    u = urllib.parse.urlparse(texto)
    if (u.hostname or "").lower() in ("drive.google.com", "docs.google.com", "drive.usercontent.google.com"):
        m = re.search(r"/(?:d|folders)/([A-Za-z0-9_-]{10,})", u.path)
        if m:
            return m.group(1)
        return (urllib.parse.parse_qs(u.query).get("id") or [None])[0]
    return None


_yt_drive: YouTube | None = None


def yt_drive() -> YouTube:
    """Drive só vem no token do autorizar.py --escrita (.env): o botão "Conectar canal" do site não pede o Drive."""
    global _yt_drive
    tok = os.environ.get("YT_ESCRITA_REFRESH_TOKEN")
    if not tok:
        return yt_escrita()
    if _yt_drive is None:
        _yt_drive = YouTube(refresh_token=tok)
    return _yt_drive


def _drive(caminho: str, params: dict) -> dict:
    try:
        return yt_drive()._get(f"{DRIVE_API}/{caminho}", {"supportsAllDrives": "true", **params})
    except ToolError as e:
        msg = str(e)
        if "403" in msg and ("insufficient" in msg.lower() or "scope" in msg.lower()):
            raise ToolError("Falta a permissão de ler o Drive: rode de novo `python autorizar.py --escrita`, troque "
                            "YT_ESCRITA_REFRESH_TOKEN no .env da VPS e reinicie (README, seção E).") from None
        if "has not been used" in msg or "is disabled" in msg:
            raise ToolError("A Google Drive API está desligada no projeto do Google Cloud: ative em APIs e serviços → "
                            "Biblioteca → Google Drive API (README, seção E).") from None
        if "404" in msg:
            raise ToolError("Arquivo ou pasta do Drive não encontrado nesta conta Google (o canal precisa ter acesso).") from None
        raise


_CAMPOS_DRIVE = "id,name,mimeType,size,modifiedTime,videoMediaMetadata(durationMillis,width,height),webViewLink"


def _arquivo_drive(f: dict) -> dict:
    meta = f.get("videoMediaMetadata") or {}
    dur = int(meta.get("durationMillis") or 0) // 1000
    out = {"drive_id": f["id"], "nome": f.get("name"), "tamanho_mb": round(int(f.get("size") or 0) / 1048576, 1),
           "modificado_em": f.get("modifiedTime"), "link": f.get("webViewLink")}
    if dur:
        out["duracao_s"] = dur
        out["parece_short"] = dur <= 180 and int(meta.get("height") or 0) >= int(meta.get("width") or 0)
    return out


@mcp.tool(description=(
    "Lista os vídeos de uma pasta do Google Drive da conta do canal (pasta = link ou ID da pasta; sem pasta, os vídeos "
    "mais recentes do Drive todo; busca = trecho do nome). Devolve drive_id, nome, tamanho, duração e se parece Short. "
    "Use o drive_id no enviar_video. Só leitura."))
def videos_no_drive(pasta: str | None = None, busca: str | None = None, limite: int = 30) -> list[dict]:
    filtro = ["mimeType contains 'video/'", "trashed = false"]
    if pasta:
        pid = _drive_id(pasta)
        if not pid:
            raise ToolError("Não reconheci a pasta: mande o link da pasta do Drive ou o ID dela.")
        filtro.append(f"'{pid}' in parents")
    if busca:
        filtro.append("name contains '" + busca.replace("\\", "").replace("'", "\\'")[:100] + "'")
    d = _drive("files", {"q": " and ".join(filtro), "orderBy": "modifiedTime desc", "pageSize": max(1, min(limite, 100)),
                         "includeItemsFromAllDrives": "true", "corpora": "allDrives",
                         "fields": f"files({_CAMPOS_DRIVE})"})
    return [_arquivo_drive(f) for f in d.get("files", [])]


def _envio_resumo(x: dict) -> dict:
    quando = x.get("publicar_em")
    br = dt.datetime.fromisoformat(quando.replace("Z", "+00:00")).astimezone(FUSO_BR).strftime("%d/%m/%Y %H:%M") if quando else None
    out = {"id": x["id"], "titulo": x.get("titulo"), "situacao": x.get("status"), "por": x.get("autor"),
           "criado_em": x.get("criado_em"), "vai_ao_ar_brasilia": br, "tamanho_mb": round((x.get("tamanho") or 0) / 1048576, 1),
           "video_id": x.get("video_id"), "erro": x.get("erro")}
    if x.get("video_id"):
        out["studio"] = f"https://studio.youtube.com/video/{x['video_id']}/edit"
    return {k: v for k, v in out.items() if v is not None}


def _trabalho_envio(item: dict, url: str, caminho, cab: dict | None = None) -> None:
    p = _painel()
    try:
        tipo, tam = _baixar(url, caminho, cab)
    except Exception as e:  # noqa: BLE001 - a mensagem vai para quem pediu
        p._marcar(item["id"], status="erro", erro=str(e)[:500], terminado_em=p.agora_iso())
        caminho.unlink(missing_ok=True)
        return
    p._marcar(item["id"], status="enviando", tamanho=tam)
    p.enviar_para_youtube(item, caminho, tipo)  # marca "enviado"/"agendado" ou "erro" e apaga o arquivo


@mcp.tool(annotations=_ENVIO, description=(
    "ENVIA (sobe) um vídeo novo para o canal. De onde vem o arquivo: drive_id (de videos_no_drive, ou link do arquivo "
    "no Drive da conta do canal; não precisa compartilhar) OU url (link público: Drive com 'Qualquer pessoa com o link', "
    "Dropbox ou link direto para o .mp4/.mov). O vídeo entra PRIVADO; com data_hora (AAAA-MM-DD HH:MM, Brasília, pelo "
    "menos 15 min no futuro) ele fica programado e vai ao ar sozinho. Título até 100 caracteres, descrição até 5000, "
    "sem < ou >; tags é uma lista de textos. idioma é a língua do título e do áudio (en, pt-BR, es-419...); com ele dá para "
    "passar traducoes = {\"es-419\": {\"titulo\": \"...\", \"descricao\": \"...\"}}, e o YouTube mostra o texto na língua de quem "
    "assiste. Usa a mesma fila e o mesmo limite diário do 'Enviar vídeo' do site. "
    "Confirme com o usuário o arquivo, título, descrição, tags, traduções e data antes de chamar. "
    "Se a resposta vier com situacao 'baixando' ou 'enviando', acompanhe com envios_recentes."))
def enviar_video(titulo: str, drive_id: str | None = None, url: str | None = None, descricao: str = "",
                 tags: list[str] | None = None, data_hora: str | None = None, idioma: str | None = None,
                 traducoes: dict[str, dict[str, str]] | None = None) -> dict:
    if bool(drive_id) == bool(url):
        raise ToolError("Passe drive_id (arquivo do Drive) ou url (link público), um dos dois.")
    titulo = _titulo_ok(titulo)
    descricao = _descricao_ok(descricao or "")
    tags = _tags_ok(tags or [])
    if traducoes and not idioma:
        raise ToolError("Para usar traducoes, diga também o idioma original do título (idioma): o YouTube exige.")
    idioma = _idioma_ok(idioma) if idioma else None
    traducoes = _traducoes_ok(traducoes, idioma) if traducoes else None
    publicar = _data_hora(data_hora).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if data_hora else None
    p = _painel()
    if not p.upload_configurado():
        raise ToolError("Enviar vídeos precisa da permissão de escrita: no site do painel, clique em "
                        "\"Conectar canal do YouTube\" (ou veja o README, seção E).")
    usados, renova = p.envios_hoje()
    if usados >= p.LIMITE_ENVIOS_DIA:
        raise ToolError(f"Limite de {p.LIMITE_ENVIOS_DIA} envios por dia atingido. Libera de novo às "
                        f"{renova.astimezone(FUSO_BR):%H:%M} (Brasília). Dá para enviar pelo YouTube Studio.")
    cab = None
    if drive_id:
        fid = _drive_id(drive_id)
        if not fid:
            raise ToolError("Não reconheci o arquivo do Drive: use o drive_id do videos_no_drive ou o link do arquivo.")
        f = _drive(f"files/{fid}", {"fields": _CAMPOS_DRIVE})
        if not (f.get("mimeType") or "").startswith("video/"):
            raise ToolError(f"“{f.get('name')}” não é um vídeo no Drive ({f.get('mimeType')}).")
        if int(f.get("size") or 0) > MAX_BAIXAR:
            raise ToolError("O vídeo passa de 4 GB.")
        link = f"{DRIVE_API}/files/{fid}?alt=media&supportsAllDrives=true"
        cab = {"Authorization": f"Bearer {yt_drive()._access_token()}"}
        nome_arq = (f.get("name") or "drive")[:120]
    else:
        link = _link_direto(url)
        _endereco_publico(link)
        nome_arq = urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])[:120] or "link"
    item = {"id": p.novo_id(), "autor": "Claude (conector)", "origem": "mcp", "criado_em": p.agora_iso(), "titulo": titulo,
            "descricao": descricao, "tags": tags, "publicar_em": publicar, "arquivo": nome_arq, "tamanho": 0,
            "status": "baixando", "video_id": None, **({"idioma": idioma} if idioma else {}), **({"traducoes": traducoes} if traducoes else {})}
    pasta = p.DADOS / "envios-mcp"  # separada da do site: o site apaga envios/ quando reinicia
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / f"{item['id']}.bin"
    p.alterar("agendamentos.json", [], lambda l: l.append(item))
    p.registrar("Claude (conector)", "enviou vídeo", titulo + (f" (programado para {publicar})" if publicar else ""))
    t = threading.Thread(target=_trabalho_envio, args=(item, link, caminho, cab), daemon=True)
    t.start()
    t.join(_ESPERA_SEG)
    atual = next((x for x in p.ler("agendamentos.json", []) if x["id"] == item["id"]), item)
    if atual.get("status") == "erro":
        raise ToolError(f"O envio falhou: {atual.get('erro') or 'erro desconhecido'}")
    r = _envio_resumo(atual)
    if atual.get("status") in ("baixando", "enviando"):
        r["aviso"] = "Ainda em andamento. Consulte envios_recentes daqui a pouco."
    elif atual.get("status") in ("enviado", "agendado"):
        r["aviso"] = ("O YouTube ainda processa o vídeo por alguns minutos. Vídeos enviados por app não verificado "
                      "podem ficar travados como privados: confira no Studio.")
    return r


@mcp.tool(description="Últimos envios de vídeo (pelo site ou pelo enviar_video): título, situação (baixando, enviando, "
                      "enviado, agendado, erro), quem enviou, data programada, link do Studio e o erro, se houve. "
                      "Mostra também quantos envios ainda cabem hoje. Só leitura.")
def envios_recentes(limite: int = 10) -> dict:
    p = _painel()
    usados, renova = p.envios_hoje()
    itens = sorted(p.ler("agendamentos.json", []), key=lambda a: a.get("criado_em", ""), reverse=True)[:max(1, min(limite, 50))]
    return {"limite_dia": p.LIMITE_ENVIOS_DIA, "usados_hoje": usados, "renova_brasilia": f"{renova.astimezone(FUSO_BR):%d/%m %H:%M}",
            "envios": [_envio_resumo(x) for x in itens]}


def _limpar_envios_parados():
    """Se o MCP reiniciou no meio de um envio feito por ele, marca como erro e apaga o arquivo baixado."""
    try:
        p = _painel()
        p.alterar("agendamentos.json", [], lambda l: [x.update(status="erro", erro="O servidor reiniciou durante o envio.")
                                                       for x in l if x.get("origem") == "mcp" and x.get("status") in ("baixando", "enviando")])
        for arq in (p.DADOS / "envios-mcp").glob("*.bin"):
            arq.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        print("limpeza de envios:", repr(e), flush=True)


# ---------------------------------------------------------------- Instagram (API oficial da Meta)
import instagram as ig  # noqa: E402

_IG_ESCRITA = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True)


@mcp.tool(description="Instagram: dados da conta conectada (usuário, nome, seguidores, seguindo, nº de posts, bio).")
def ig_resumo() -> dict:
    return ig.perfil()


@mcp.tool(description="Instagram: posts e reels recentes com alcance, visualizações, curtidas, comentários, salvamentos, "
                      "compartilhamentos, interações, quem seguiu a partir do post e, em reels, o tempo médio assistido.")
def ig_posts(limite: int = 20) -> list[dict]:
    return ig.posts_com_metricas(max(1, min(limite, 60)))


@mcp.tool(description="Instagram: métricas da conta no período (visualizações, alcance, contas engajadas, interações, curtidas, "
                      "comentários, salvamentos, compartilhamentos, seguiu/deixou de seguir, toques em links) e alcance por dia. "
                      "Padrão: últimos 28 dias. A Meta guarda até ~2 anos. tipo: feed, reels ou stories filtra os totais por formato.")
def ig_metricas(inicio: str | None = None, fim: str | None = None, tipo: str | None = None) -> dict:
    return ig.metricas_conta(inicio, fim, tipo or None)


@mcp.tool(description="Instagram: público por idade, gênero, cidade (com estado) e país. quem: seguidores, engajados ou alcancados; "
                      "periodo: this_week ou this_month. Só aparece em contas com 100+ seguidores.")
def ig_publico(quem: str = "seguidores", periodo: str = "this_month") -> dict:
    if periodo not in ("this_week", "this_month"):
        periodo = "this_month"
    return ig.publico(quem, periodo)


@mcp.tool(description="Instagram: comentários mais novos dos posts recentes (ou de um post, com post_id), com respostas, "
                      "se está oculto e se a conta já respondeu. Só leitura.")
def ig_comentarios(limite: int = 50, post_id: str | None = None) -> list[dict]:
    return ig.comentarios(max(1, min(limite, 300)), post_id)


@mcp.tool(annotations=_IG_ESCRITA, description="Instagram: RESPONDE um comentário em nome da conta (aparece publicamente). "
                                               "Mostre o texto ao usuário e confirme antes.")
def ig_responder_comentario(comentario_id: str, texto: str) -> dict:
    r = ig.responder(comentario_id, texto)
    return {"ok": True, "resposta_id": r.get("id")}


@mcp.tool(annotations=_IG_ESCRITA, description="Instagram: OCULTA (ou mostra de novo, com oculto=false) um comentário. "
                                               "Oculto, só quem escreveu continua vendo. Confirme antes.")
def ig_ocultar_comentario(comentario_id: str, oculto: bool = True) -> dict:
    ig.ocultar(comentario_id, oculto)
    return {"ok": True, "oculto": oculto}


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=True),
          description="Instagram: APAGA um comentário de vez (não dá para desfazer). Confirme com o usuário antes.")
def ig_apagar_comentario(comentario_id: str) -> dict:
    ig.apagar(comentario_id)
    return {"ok": True}


if __name__ == "__main__":
    _limpar_envios_parados()
    if os.environ.get("MCP_TRANSPORTE", "stdio") == "http":
        from mcp.server.transport_security import TransportSecuritySettings

        segredo = os.environ.get("MCP_SEGREDO", "")
        if len(segredo) < 24:
            raise SystemExit("Defina MCP_SEGREDO com pelo menos 24 caracteres aleatórios: ele protege a URL do conector.")
        host_publico = os.environ.get("MCP_HOST_PUBLICO")
        seg = TransportSecuritySettings(
            enable_dns_rebinding_protection=bool(host_publico),
            allowed_hosts=[host_publico, f"{host_publico}:*"] if host_publico else [],
            allowed_origins=["https://claude.ai", "https://claude.com"],
        )
        mcp.run("streamable-http", host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", 8000)),
                streamable_http_path=f"/{segredo}/mcp", transport_security=seg, stateless_http=True)
    else:
        mcp.run()
