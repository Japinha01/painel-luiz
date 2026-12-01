"""Comandos do banco usados pelo clientes.sh (só root). Conecta como superusuário.

    python3 central_banco.py <comando> [argumentos]

O endereço do superusuário vem de CENTRAL_BANCO_SU ou do arquivo /opt/central/postgres/postgres.env.
Saída: texto simples para o shell (ou JSON nos comandos *-json). Erro: mensagem na última linha e código 1.
"""
import base64
import datetime as dt
import json
import os
import secrets
import sys
from pathlib import Path

import banco

ARQ_SU = Path(os.environ.get("CENTRAL_BANCO_ENV", "/opt/central/postgres/postgres.env"))
CAMPOS_AG = ("nome", "dominio", "limite", "dominio_canais", "contato", "cortesia", "teste_ate")


class Falha(Exception):
    pass


def url_super() -> str:
    u = os.environ.get("CENTRAL_BANCO_SU", "")
    if not u and ARQ_SU.is_file():
        for linha in ARQ_SU.read_text().splitlines():
            k, _, v = linha.partition("=")
            if k.strip() == "CENTRAL_BANCO_SU":
                u = v.strip()
    if not u:
        raise Falha("O banco ainda não está instalado (bash clientes.sh banco-instalar).")
    return u


_b = None


def b() -> banco.Banco:
    global _b
    if _b is None:
        _b = banco.Banco(url_super())
    return _b


def agora():
    return dt.datetime.now(dt.timezone.utc)


def quando(v):
    """Texto ISO, número (segundos) ou nada -> datetime com fuso (ou None)."""
    if v in (None, ""):
        return None
    try:
        if isinstance(v, (int, float)):
            return dt.datetime.fromtimestamp(v, dt.timezone.utc)
        d = dt.datetime.fromisoformat(str(v))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except Exception:
        return None


def iso(v):
    return v.isoformat(timespec="seconds") if isinstance(v, dt.datetime) else (v.isoformat() if isinstance(v, dt.date) else v)


def ag_existe(ag):
    if not banco.RE_APELIDO.match(ag or ""):
        raise Falha("Apelido da agência inválido.")
    if not b().um("SELECT 1 AS x FROM agencias WHERE apelido = %s", (ag,)):
        raise Falha(f"Agência '{ag}' não existe.")


def canal_ok(ap):
    if not banco.RE_APELIDO.match(ap or ""):
        raise Falha("Apelido do cliente inválido.")


# ---------------------------------------------------------------- instalação
def c_preparar():
    banco.preparar(url_super())


def c_papel_servico(nome):
    if nome not in ("central_agencia", "central_adm"):
        raise Falha("Papel inválido.")
    senha = secrets.token_urlsafe(24)
    with b().tx() as cur:
        banco.criar_ou_trocar_senha(cur, nome, senha)
    print(banco.url_com(url_super(), nome, senha))


def c_papel_canal(ap):
    canal_ok(ap)
    senha = secrets.token_urlsafe(24)
    with b().tx() as cur:
        banco.criar_ou_trocar_senha(cur, "canal_" + ap, senha, "canais")
    print(banco.url_com(url_super(), "canal_" + ap, senha))


def c_projeto_novo(nome):
    """Banco separado para outro projeto (não enxerga o banco da Central)."""
    if not banco.RE_PROJETO.match(nome or "") or nome in banco.NOMES_RESERVADOS or nome.startswith(("canal_", "pg_")):
        raise Falha("Nome inválido: 2 a 31 letras minúsculas, números ou _, começando com letra (e não pode ser central/postgres).")
    import psycopg
    from psycopg import sql
    senha = secrets.token_urlsafe(24)
    with psycopg.connect(banco.trocar_banco(url_super(), "postgres"), autocommit=True) as c:
        cur = c.cursor()
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (nome,))
        if cur.fetchone():
            raise Falha(f"Já existe um banco '{nome}'. Para trocar a senha: bash clientes.sh banco-senha {nome}")
        banco.criar_ou_trocar_senha(cur, nome, senha)
        cur.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(nome), sql.Identifier(nome)))
        cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(nome)))
        cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(nome), sql.Identifier(nome)))
    print(banco.url_com(url_super(), nome, senha, nome))


def c_banco_senha(nome):
    if not banco.RE_PROJETO.match(nome or "") or nome in banco.NOMES_RESERVADOS:
        raise Falha("Nome inválido.")
    import psycopg
    senha = secrets.token_urlsafe(24)
    with psycopg.connect(banco.trocar_banco(url_super(), "postgres"), autocommit=True) as c:
        cur = c.cursor()
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (nome,))
        if not cur.fetchone():
            raise Falha(f"Não existe banco '{nome}'.")
        banco.criar_ou_trocar_senha(cur, nome, senha)
    print(banco.url_com(url_super(), nome, senha, nome))


def c_bancos():
    import psycopg
    with psycopg.connect(banco.trocar_banco(url_super(), "postgres"), autocommit=True) as c:
        cur = c.cursor()
        cur.execute("SELECT datname, pg_size_pretty(pg_database_size(datname)) FROM pg_database WHERE NOT datistemplate AND datname <> 'postgres' ORDER BY 1")
        for nome, tam in cur.fetchall():
            print(f"{nome}  {tam}")


# ---------------------------------------------------------------- migração dos arquivos JSON
def _lj(p: Path, padrao):
    try:
        return json.loads(p.read_text("utf-8"))
    except Exception:
        return padrao


def _guardar(p: Path):
    """Arquivo já importado: fica como .migrado (cópia de segurança), e o código novo não lê mais."""
    if p.exists():
        os.replace(p, p.with_name(p.name + ".migrado"))


def c_migrar(base):
    base = Path(base)
    feitos = []
    for pc in sorted((base / "agencias").glob("*/config.json")):
        ag = pc.parent.name
        if not banco.RE_APELIDO.match(ag):
            continue
        c, d = _lj(pc, {}), _lj(pc.parent / "dados.json", {})
        marca = d.get("marca") or {}
        logo_p = pc.parent / "logo"
        logo = logo_p.read_bytes() if marca.get("logo") and logo_p.is_file() and logo_p.stat().st_size <= 3_000_000 else None
        with b().tx() as cur:
            cur.execute("""INSERT INTO agencias (apelido, nome, dominio, limite, dominio_canais, teste_ate, cortesia, contato, cor, logo, logo_tipo, criado_em)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, COALESCE(%s, now())) ON CONFLICT (apelido) DO NOTHING""",
                        (ag, c.get("nome") or ag, (c.get("dominio") or f"{ag}.invalido").lower(), int(c.get("limite") or 5),
                         c.get("dominio_canais") or "", c.get("teste_ate") or None, bool(c.get("cortesia")), c.get("contato") or "",
                         marca.get("cor") if marca.get("cor") in ("verde", "azul", "roxo", "laranja", "rosa", "grafite") else "",
                         logo, marca.get("logo") if logo else None, quando(c.get("criado_em"))))
            for ap, info in (c.get("canais") or {}).items():
                if not banco.RE_APELIDO.match(ap):
                    continue
                v = _lj(base / ap / "dados" / "agencia.json", None)
                if not isinstance(v, dict):  # ligado antes da aprovação existir: vale aprovado e completo
                    v = {"status": "aprovado", "nivel": "completo", "decidido_por": "(antes da aprovação)"}
                cur.execute("""INSERT INTO agencia_canais (agencia, canal, nome, dominio, porta, chave, status, nivel, pedido_em, decidido_por, decidido_em)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s, COALESCE(%s, now()), %s, %s) ON CONFLICT DO NOTHING""",
                            (ag, ap, info.get("nome") or "", info.get("dominio") or "", info.get("porta"), info.get("chave") or secrets.token_urlsafe(32),
                             v.get("status") if v.get("status") in ("pendente", "aprovado", "recusado", "removido") else "pendente",
                             v.get("nivel") if v.get("nivel") in ("leitura", "conversas", "completo") else "leitura",
                             quando(v.get("pedido_em")), v.get("decidido_por"), quando(v.get("decidido_em"))))
            for m in d.get("membros") or []:
                if not banco.RE_APELIDO.match(ag) or not isinstance(m, dict) or not str(m.get("id", "")).isalnum():
                    continue
                cur.execute("""INSERT INTO membros (id, agencia, nome, email, papel, todos_canais, hash, v, convite, convite_ate, criado_em, ultimo_acesso)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, COALESCE(%s, now()), %s) ON CONFLICT (id) DO NOTHING RETURNING id""",
                            (m["id"], ag, m.get("nome") or "", (m.get("email") or "").lower(), m.get("papel") or "leitura",
                             m.get("papel") == "dono" or m.get("canais") == "todos", m.get("hash"), int(m.get("v") or 0),
                             m.get("convite"), quando(m.get("convite_ate")), quando(m.get("criado_em")), quando(m.get("ultimo_acesso"))))
                if cur.fetchone() and isinstance(m.get("canais"), list):
                    for ap in m["canais"]:
                        cur.execute("""INSERT INTO membro_canais (membro, agencia, canal)
                                       SELECT %s, %s, %s WHERE EXISTS (SELECT 1 FROM agencia_canais WHERE agencia = %s AND canal = %s)
                                       ON CONFLICT DO NOTHING""", (m["id"], ag, ap, ag, ap))
        for nome in ("config.json", "dados.json", "logo"):
            _guardar(pc.parent / nome)
        # dados/agencia.json de cada canal fica onde está: o painel com banco não lê mais, e o painel antigo
        # (nos segundos antes de reiniciar) continua vendo a decisão certa do canal
        feitos.append(f"agência {ag}")
    for pt in sorted(base.glob("*/dados/tickets.json")):
        ap = pt.parent.parent.name
        if not banco.RE_APELIDO.match(ap):
            continue
        n = 0
        with b().tx() as cur:
            for t in _lj(pt, []):
                if not isinstance(t, dict) or not str(t.get("id", "")):
                    continue
                cur.execute("""INSERT INTO tickets (canal, id, assunto, autor, status, criado_em, atualizado_em)
                               VALUES (%s,%s,%s,%s,%s, COALESCE(%s, now()), COALESCE(%s, now())) ON CONFLICT DO NOTHING RETURNING id""",
                            (ap, t["id"], t.get("assunto") or "(sem assunto)", t.get("autor") or "",
                             t.get("status") if t.get("status") in ("aberto", "respondido", "fechado") else "aberto",
                             quando(t.get("criado_em")), quando(t.get("atualizado_em"))))
                if cur.fetchone():
                    n += 1
                    for msg in t.get("msgs") or []:
                        cur.execute("INSERT INTO ticket_msgs (canal, ticket, de, autor, texto, em) VALUES (%s,%s,%s,%s,%s, COALESCE(%s, now()))",
                                    (ap, t["id"], "suporte" if msg.get("de") == "suporte" else "cliente", msg.get("autor") or "",
                                     str(msg.get("texto") or ""), quando(msg.get("em"))))
        _guardar(pt)
        feitos.append(f"{n} chamado(s) de {ap}")
    pr = base / "adm-dados" / "registro.json"
    if pr.is_file():
        l = _lj(pr, [])
        with b().tx() as cur:
            for x in l if isinstance(l, list) else []:
                cur.execute("INSERT INTO registro_adm (em, acao, alvo, ip) VALUES (COALESCE(%s, now()), %s, %s, %s)",
                            (quando(x.get("em")), str(x.get("acao") or ""), str(x.get("alvo") or ""), str(x.get("ip") or "")))
        _guardar(pr)
        feitos.append("registro do ADM")
    print("Migrado: " + ", ".join(feitos) if feitos else "Nada para migrar.")


# ---------------------------------------------------------------- dados de cada canal (etapa 2)
def c_migrar_canal(base, ap):
    """Passa dados/<nome>.json do canal para canal_docs (rode com o painel e o MCP do canal parados)."""
    canal_ok(ap)
    pasta = Path(base) / ap / "dados"
    feitos = []
    with b().tx() as cur:
        for nome in banco.DOCS_CANAL:
            p = pasta / nome
            if not p.is_file():
                continue
            try:
                dados = json.loads(p.read_text("utf-8"))
            except Exception:
                raise Falha(f"{p} não é um JSON válido; conserte ou mova o arquivo e rode de novo.")
            cur.execute("INSERT INTO canal_docs (canal, nome, dados) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING RETURNING nome",
                        (ap, nome, banco.Json(dados)))
            if cur.fetchone():
                feitos.append(nome.removesuffix(".json"))
    for nome in banco.DOCS_CANAL:  # só depois da transação gravada
        if banco.RE_APELIDO.match(ap) and (pasta / nome).is_file():
            _guardar(pasta / nome)
    if feitos:
        print(f"{ap}: " + ", ".join(feitos))


def c_docs_exportar(ap, pasta):
    """Escreve os dados do canal de volta em arquivos JSON (para desfazer-migracao do Ultra)."""
    canal_ok(ap)
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    for r in b().todos("SELECT nome, dados FROM canal_docs WHERE canal = %s", (ap,)):
        (pasta / r["nome"]).write_text(json.dumps(r["dados"], ensure_ascii=False), "utf-8")


def _docs(nome):
    return {r["canal"]: r["dados"] for r in b().todos("SELECT canal, dados FROM canal_docs WHERE nome = %s", (nome,))}


def c_adm_resumo():
    """Por canal: último acesso, nº de usuários e de opiniões (o 'json' do ADM usa)."""
    reg, us, op = _docs("registro.json"), _docs("usuarios.json"), _docs("opinioes.json")
    out = {}
    for ap in set(reg) | set(us) | set(op):
        l = reg.get(ap) if isinstance(reg.get(ap), list) else []
        ultimo = next((x for x in reversed(l) if isinstance(x, dict) and x.get("acao") == "entrou no painel"), None)
        out[ap] = {"ultimo_acesso": ultimo and {"em": ultimo.get("em"), "autor": ultimo.get("autor")},
                   "usuarios": len(us.get(ap) or []), "opinioes": len(op.get(ap) or [])}
    print(json.dumps(out, ensure_ascii=False))


def c_opinioes_json():
    out = [{**o, "cliente": ap} for ap, l in _docs("opinioes.json").items() for o in (l or []) if isinstance(o, dict)]
    out.sort(key=lambda o: o.get("em", ""), reverse=True)
    print(json.dumps(out[:500], ensure_ascii=False))


def c_opinioes_texto(so=""):
    for ap, l in sorted(_docs("opinioes.json").items()):
        if (so and ap != so) or not l:
            continue
        print(f"===== {ap}")
        for o in l:
            nota = "-" if o.get("nota") is None else o["nota"]
            print(f"{o.get('em', '')[:16].replace('T', ' ')}  {o.get('autor', '?')}  nota {nota}  (aba {o.get('aba') or '-'})")
            if o.get("texto"):
                print("   " + o["texto"].replace("\n", "\n   "))


# ---------------------------------------------------------------- agências
def c_ag_existe(ag):
    ag_existe(ag)


def c_ag_criar(ag, dom, nome, limite, dcan, ate, contato):
    if not banco.RE_APELIDO.match(ag):
        raise Falha("Apelido da agência inválido.")
    if b().um("SELECT 1 AS x FROM agencias WHERE apelido = %s", (ag,)):
        raise Falha(f"Já existe uma agência '{ag}'.")
    if b().um("SELECT 1 AS x FROM agencias WHERE dominio = %s", (dom.lower(),)):
        raise Falha(f"O endereço {dom} já é de outra agência.")
    tok = secrets.token_urlsafe(24)
    with b().tx() as cur:
        cur.execute("INSERT INTO agencias (apelido, nome, dominio, limite, dominio_canais, teste_ate, contato) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (ag, nome, dom.lower(), int(limite), dcan, ate or None, contato))
        cur.execute("INSERT INTO membros (id, agencia, papel, todos_canais, convite, convite_ate) VALUES (%s,%s,'dono',true,%s, now() + interval '14 days')",
                    (secrets.token_hex(8), ag, tok))
    print(tok)


def c_ag_campo(ag, campo):
    ag_existe(ag)
    if campo == "usados":
        print(b().um("SELECT count(*) AS n FROM agencia_canais WHERE agencia = %s", (ag,))["n"])
        return
    if campo not in CAMPOS_AG:
        raise Falha("Campo inválido.")
    v = b().um("SELECT nome, dominio, limite, dominio_canais, contato, cortesia, teste_ate FROM agencias WHERE apelido = %s", (ag,))[campo]
    print("1" if v is True else ("" if v in (None, False) else iso(v)))


def c_ag_de_canal(ap):
    canal_ok(ap)
    r = b().um("SELECT agencia FROM agencia_canais WHERE canal = %s", (ap,))
    print(r["agencia"] if r else "")


def c_ag_canais(ag):
    ag_existe(ag)
    print(" ".join(r["canal"] for r in b().todos("SELECT canal FROM agencia_canais WHERE agencia = %s ORDER BY canal", (ag,))))


def c_ag_ligar(ag, ap, porta, chave, dominio, nome, modo):
    ag_existe(ag)
    canal_ok(ap)
    if modo not in ("pendente", "aprovado"):
        raise Falha("Modo inválido.")
    with b().tx() as cur:
        cur.execute("SELECT agencia, status FROM agencia_canais WHERE canal = %s FOR UPDATE", (ap,))
        atual = cur.fetchone()
        if atual and atual["agencia"] != ag:
            raise Falha(f"O cliente '{ap}' já está na agência '{atual['agencia']}'.")
        porta = int(porta) if str(porta).isdigit() else None
        if not atual:
            cur.execute("""INSERT INTO agencia_canais (agencia, canal, nome, dominio, porta, chave, status, nivel, decidido_por, decidido_em)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (ag, ap, nome, dominio, porta, chave, modo, "completo" if modo == "aprovado" else "leitura",
                         "(criado pela agência)" if modo == "aprovado" else None, agora() if modo == "aprovado" else None))
            print(modo)
            return
        cur.execute("UPDATE agencia_canais SET nome = %s, dominio = %s, porta = %s, chave = %s WHERE canal = %s", (nome, dominio, porta, chave, ap))
        if modo == "aprovado":
            cur.execute("""UPDATE agencia_canais SET status = 'aprovado', nivel = 'completo', decidido_por = '(criado pela agência)', decidido_em = now()
                           WHERE canal = %s""", (ap,))
        elif atual["status"] != "aprovado":  # já aprovado: não pede de novo; recusado/removido: vira pedido novo
            cur.execute("""UPDATE agencia_canais SET status = 'pendente', nivel = 'leitura', pedido_em = now(), decidido_por = NULL, decidido_em = NULL
                           WHERE canal = %s""", (ap,))
        cur.execute("SELECT status FROM agencia_canais WHERE canal = %s", (ap,))
        print(cur.fetchone()["status"])


def c_ag_desligar(ag, ap):
    ag_existe(ag)
    canal_ok(ap)
    b().executar("DELETE FROM agencia_canais WHERE agencia = %s AND canal = %s", (ag, ap))


def c_ag_limite(ag, n):
    ag_existe(ag)
    b().executar("UPDATE agencias SET limite = %s WHERE apelido = %s", (int(n), ag))


def c_ag_dominio_canais(ag, d):
    ag_existe(ag)
    b().executar("UPDATE agencias SET dominio_canais = %s WHERE apelido = %s", (d, ag))


def c_ag_plano(ag, modo, ate=""):
    ag_existe(ag)
    if modo == "teste":
        b().executar("UPDATE agencias SET teste_ate = %s, cortesia = false WHERE apelido = %s", (ate, ag))
    elif modo == "cortesia":
        b().executar("UPDATE agencias SET teste_ate = NULL, cortesia = true WHERE apelido = %s", (ag,))
    elif modo == "liberar":
        b().executar("UPDATE agencias SET teste_ate = NULL, cortesia = false WHERE apelido = %s", (ag,))
    else:
        raise Falha("Plano inválido.")


def c_ag_convite(ag):
    ag_existe(ag)
    tok = secrets.token_urlsafe(24)
    with b().tx() as cur:
        cur.execute("SELECT id FROM membros WHERE agencia = %s AND papel = 'dono' ORDER BY criado_em LIMIT 1", (ag,))
        dono = cur.fetchone()
        if dono:
            cur.execute("UPDATE membros SET convite = %s, convite_ate = now() + interval '7 days' WHERE id = %s", (tok, dono["id"]))
        else:
            cur.execute("INSERT INTO membros (id, agencia, papel, todos_canais, convite, convite_ate) VALUES (%s,%s,'dono',true,%s, now() + interval '7 days')",
                        (secrets.token_hex(8), ag, tok))
        cur.execute("SELECT dominio FROM agencias WHERE apelido = %s", (ag,))
        print(f"https://{cur.fetchone()['dominio']}/convite/{tok}")


def _agencias():
    out = []
    for a in b().todos("SELECT apelido, nome, dominio, limite, dominio_canais, teste_ate, cortesia, criado_em FROM agencias ORDER BY apelido"):
        canais = b().todos("SELECT canal, nome, dominio, status, nivel FROM agencia_canais WHERE agencia = %s ORDER BY canal", (a["apelido"],))
        ms = b().todos("SELECT papel, email, hash IS NOT NULL AS ativo FROM membros WHERE agencia = %s ORDER BY criado_em", (a["apelido"],))
        out.append({"apelido": a["apelido"], "nome": a["nome"], "dominio": a["dominio"], "limite": a["limite"],
                    "dominio_canais": a["dominio_canais"], "teste_ate": iso(a["teste_ate"]), "cortesia": a["cortesia"],
                    "canais": [{"apelido": c["canal"], "nome": c["nome"], "dominio": c["dominio"],
                                "situacao": c["status"] + (":" + c["nivel"] if c["status"] == "aprovado" else "")} for c in canais],
                    "pessoas": len(ms), "dono_ativo": any(m["papel"] == "dono" and m["ativo"] for m in ms),
                    "dono": next((m["email"] for m in ms if m["papel"] == "dono" and m["email"]), ""), "criado_em": iso(a["criado_em"])})
    return out


def c_ag_json():
    print(json.dumps({"agencias": _agencias()}, ensure_ascii=False))


def c_ag_listar():
    for a in _agencias():
        pl = "cortesia" if a["cortesia"] else ("teste até " + a["teste_ate"] if a["teste_ate"] else "pagante")
        print(f'{a["apelido"]}  https://{a["dominio"]}/  {len(a["canais"])}/{a["limite"]} canais  {pl}')
        for c in a["canais"]:
            print(f'   - {c["apelido"]}  {c["nome"]}  https://{c["dominio"]}/  ({c["situacao"]})')


# ---------------------------------------------------------------- chamados (ADM)
def _ticket_dict(t, msgs):
    return {"id": t["id"], "cliente": t["canal"], "assunto": t["assunto"], "autor": t["autor"], "status": t["status"],
            "criado_em": iso(t["criado_em"]), "atualizado_em": iso(t["atualizado_em"]),
            "msgs": [{"de": m["de"], "autor": m["autor"], "texto": m["texto"], "em": iso(m["em"])} for m in msgs]}


def c_tickets_json():
    ts = b().todos("""(SELECT * FROM tickets WHERE status <> 'fechado' ORDER BY atualizado_em DESC)
                      UNION ALL (SELECT * FROM (SELECT * FROM tickets WHERE status = 'fechado' ORDER BY atualizado_em DESC LIMIT 200) f)""")
    msgs = {}
    for m in b().todos("SELECT canal, ticket, de, autor, texto, em FROM ticket_msgs ORDER BY n"):
        msgs.setdefault((m["canal"], m["ticket"]), []).append(m)
    print(json.dumps([_ticket_dict(t, msgs.get((t["canal"], t["id"]), [])) for t in ts], ensure_ascii=False))


def c_ticket(ap, id_, acao, b64=""):
    canal_ok(ap)
    if acao not in ("responder", "fechar", "reabrir"):
        raise Falha("Ação inválida.")
    texto = base64.b64decode(b64.encode()).decode("utf-8").strip()[:4000] if b64 else ""
    if acao == "responder" and not texto:
        raise Falha("Escreva a resposta.")
    with b().tx() as cur:
        cur.execute("SELECT 1 FROM tickets WHERE canal = %s AND id = %s FOR UPDATE", (ap, id_))
        if not cur.fetchone():
            raise Falha("Chamado não encontrado.")
        if acao == "responder":
            cur.execute("INSERT INTO ticket_msgs (canal, ticket, de, autor, texto) VALUES (%s,%s,'suporte','Suporte',%s)", (ap, id_, texto))
            novo = "respondido"
        else:
            novo = "fechado" if acao == "fechar" else "aberto"
        cur.execute("UPDATE tickets SET status = %s, atualizado_em = now() WHERE canal = %s AND id = %s RETURNING *", (novo, ap, id_))
        t = cur.fetchone()
        cur.execute("SELECT de, autor, texto, em FROM ticket_msgs WHERE canal = %s AND ticket = %s ORDER BY n", (ap, id_))
        msgs = cur.fetchall()
    print(json.dumps({"ok": True, "item": _ticket_dict(t, msgs)}, ensure_ascii=False))


COMANDOS = {
    "preparar": c_preparar, "papel-servico": c_papel_servico, "papel-canal": c_papel_canal, "migrar": c_migrar,
    "projeto-novo": c_projeto_novo, "banco-senha": c_banco_senha, "bancos": c_bancos,
    "ag-existe": c_ag_existe, "ag-criar": c_ag_criar, "ag-campo": c_ag_campo, "ag-de-canal": c_ag_de_canal, "ag-canais": c_ag_canais,
    "ag-ligar": c_ag_ligar, "ag-desligar": c_ag_desligar, "ag-limite": c_ag_limite, "ag-dominio-canais": c_ag_dominio_canais,
    "ag-plano": c_ag_plano, "ag-convite": c_ag_convite, "ag-json": c_ag_json, "ag-listar": c_ag_listar,
    "tickets-json": c_tickets_json, "ticket": c_ticket,
    "migrar-canal": c_migrar_canal, "docs-exportar": c_docs_exportar, "adm-resumo": c_adm_resumo,
    "opinioes-json": c_opinioes_json, "opinioes-texto": c_opinioes_texto,
}


def main(argv):
    if not argv or argv[0] not in COMANDOS:
        print("Comandos: " + ", ".join(COMANDOS))
        return 1
    try:
        COMANDOS[argv[0]](*argv[1:])
        return 0
    except Falha as e:
        print(e)
        return 1
    except TypeError as e:
        print(f"Argumentos errados para {argv[0]}: {e}")
        return 1
    except banco.SemBanco as e:
        print(e)
        return 1
    except Exception as e:  # noqa: BLE001  (erro do banco: mostra só o tipo e a mensagem curta)
        print(f"Erro no banco: {type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
