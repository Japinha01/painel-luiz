"""Postgres da Central (roda num container Docker na VPS, só em 127.0.0.1).

Etapa 1: agências, equipe das agências, canais de cada agência com a aprovação do canal (vínculo),
chamados de suporte e o registro do ADM.
Etapa 2: os dados de cada canal que eram arquivos JSON (usuários, senhas, recados, avaliações, envios,
atividade, opiniões) viram linhas de canal_docs (um documento JSONB por tipo, por canal). Tokens do
Google/Instagram e imagens continuam em arquivos.

Quem acessa e com que usuário do banco:
    postgres          superusuário: só o clientes.sh (root) usa, para preparar, migrar e administrar
    central_agencia   site das agências: lê agências/canais, mexe só em equipe e marca
    central_adm       painel ADM: só o registro de ações do ADM
    canal_<apelido>   painel de cada canal (grupo "canais"): só os próprios chamados (RLS) e o próprio
                      vínculo com a agência, por funções que descobrem o canal pelo usuário da conexão

As tabelas pertencem ao papel sem login central_dono. Toda consulta usa parâmetros (%s): nunca se
monta SQL juntando texto vindo de fora.
"""
import contextlib
import re
import threading
import time

try:
    import psycopg
    from psycopg import sql
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb as Json
except ImportError:  # sem a biblioteca: quem precisa do banco avisa ao usar
    psycopg = None
    sql = None
    dict_row = None
    Json = None

RE_APELIDO = re.compile(r"^[a-z0-9][a-z0-9-]{1,23}$")
RE_PROJETO = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
# arquivos dados/<nome> de cada canal que ficam no banco (etapa 2)
DOCS_CANAL = ("usuarios.json", "senhas.json", "recados.json", "avaliacoes.json", "agendamentos.json", "registro.json", "opinioes.json")
NOMES_RESERVADOS = {"central", "postgres", "template0", "template1", "canais", "central_dono", "central_agencia", "central_adm"}

ESQUEMA = r"""
CREATE TABLE IF NOT EXISTS agencias (
    apelido        text PRIMARY KEY CHECK (apelido ~ '^[a-z0-9][a-z0-9-]{1,23}$'),
    nome           text NOT NULL,
    dominio        text NOT NULL UNIQUE,
    limite         int  NOT NULL DEFAULT 5 CHECK (limite BETWEEN 1 AND 999),
    dominio_canais text NOT NULL DEFAULT '',
    teste_ate      date,
    cortesia       boolean NOT NULL DEFAULT false,
    contato        text NOT NULL DEFAULT '',
    cor            text NOT NULL DEFAULT '' CHECK (cor IN ('', 'verde', 'azul', 'roxo', 'laranja', 'rosa', 'grafite')),
    logo           bytea CHECK (logo IS NULL OR octet_length(logo) <= 3000000),
    logo_tipo      text CHECK (logo_tipo IS NULL OR logo_tipo IN ('image/png', 'image/jpeg', 'image/webp')),
    criado_em      timestamptz NOT NULL DEFAULT now()
);

-- canal na lista da agência + o que o canal decidiu (um canal fica em uma agência só)
CREATE TABLE IF NOT EXISTS agencia_canais (
    agencia      text NOT NULL REFERENCES agencias ON DELETE CASCADE,
    canal        text NOT NULL UNIQUE CHECK (canal ~ '^[a-z0-9][a-z0-9-]{1,23}$'),
    nome         text NOT NULL DEFAULT '',
    dominio      text NOT NULL DEFAULT '',
    porta        int,
    chave        text NOT NULL,
    status       text NOT NULL DEFAULT 'pendente' CHECK (status IN ('pendente', 'aprovado', 'recusado', 'removido')),
    nivel        text NOT NULL DEFAULT 'leitura' CHECK (nivel IN ('leitura', 'conversas', 'completo')),
    pedido_em    timestamptz NOT NULL DEFAULT now(),
    decidido_por text,
    decidido_em  timestamptz,
    PRIMARY KEY (agencia, canal)
);

CREATE TABLE IF NOT EXISTS membros (
    id            text PRIMARY KEY CHECK (id ~ '^[a-f0-9]{16}$'),
    agencia       text NOT NULL REFERENCES agencias ON DELETE CASCADE,
    nome          text NOT NULL DEFAULT '',
    email         text NOT NULL DEFAULT '',
    papel         text NOT NULL CHECK (papel IN ('dono', 'editor', 'leitura')),
    todos_canais  boolean NOT NULL DEFAULT false,
    hash          text,
    v             int NOT NULL DEFAULT 0,
    convite       text UNIQUE,
    convite_ate   timestamptz,
    criado_em     timestamptz NOT NULL DEFAULT now(),
    ultimo_acesso timestamptz,
    UNIQUE (id, agencia)
);
CREATE UNIQUE INDEX IF NOT EXISTS membros_email ON membros (agencia, lower(email)) WHERE email <> '';

CREATE TABLE IF NOT EXISTS membro_canais (
    membro  text NOT NULL,
    agencia text NOT NULL,
    canal   text NOT NULL,
    PRIMARY KEY (membro, canal),
    FOREIGN KEY (membro, agencia) REFERENCES membros (id, agencia) ON DELETE CASCADE,
    FOREIGN KEY (agencia, canal) REFERENCES agencia_canais (agencia, canal) ON DELETE CASCADE
);

-- canal da conexão: "canal_<apelido>" vira "<apelido>"; qualquer outro usuário dá NULL
CREATE OR REPLACE FUNCTION canal_da_sessao() RETURNS text LANGUAGE sql STABLE AS
$$ SELECT CASE WHEN session_user::text LIKE 'canal\_%' THEN substr(session_user::text, 7) END $$;

CREATE TABLE IF NOT EXISTS tickets (
    canal         text NOT NULL DEFAULT canal_da_sessao() CHECK (canal ~ '^[a-z0-9][a-z0-9-]{1,23}$'),
    id            text NOT NULL CHECK (id ~ '^[a-f0-9]{16}$'),
    assunto       text NOT NULL,
    autor         text NOT NULL DEFAULT '',
    status        text NOT NULL DEFAULT 'aberto' CHECK (status IN ('aberto', 'respondido', 'fechado')),
    criado_em     timestamptz NOT NULL DEFAULT now(),
    atualizado_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (canal, id)
);
CREATE TABLE IF NOT EXISTS ticket_msgs (
    n      bigserial PRIMARY KEY,
    canal  text NOT NULL DEFAULT canal_da_sessao(),
    ticket text NOT NULL,
    de     text NOT NULL CHECK (de IN ('cliente', 'suporte')),
    autor  text NOT NULL DEFAULT '',
    texto  text NOT NULL,
    em     timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (canal, ticket) REFERENCES tickets (canal, id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS registro_adm (
    n    bigserial PRIMARY KEY,
    em   timestamptz NOT NULL DEFAULT now(),
    acao text NOT NULL,
    alvo text NOT NULL DEFAULT '',
    ip   text NOT NULL DEFAULT ''
);

-- dados de cada canal (antes dados/<nome>.json): um documento por tipo, por canal
CREATE TABLE IF NOT EXISTS canal_docs (
    canal         text NOT NULL DEFAULT canal_da_sessao() CHECK (canal ~ '^[a-z0-9][a-z0-9-]{1,23}$'),
    nome          text NOT NULL CHECK (nome ~ '^[a-z_]{1,40}\.json$'),
    dados         jsonb NOT NULL,
    atualizado_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (canal, nome)
);
ALTER TABLE canal_docs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS so_o_proprio_canal ON canal_docs;
CREATE POLICY so_o_proprio_canal ON canal_docs TO canais
    USING (canal = canal_da_sessao()) WITH CHECK (canal = canal_da_sessao());

CREATE TABLE IF NOT EXISTS migracoes (chave text PRIMARY KEY, em timestamptz NOT NULL DEFAULT now());

-- chamados: cada canal só enxerga e mexe nos próprios
ALTER TABLE tickets ENABLE ROW LEVEL SECURITY;
ALTER TABLE ticket_msgs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS so_o_proprio_canal ON tickets;
CREATE POLICY so_o_proprio_canal ON tickets TO canais
    USING (canal = canal_da_sessao()) WITH CHECK (canal = canal_da_sessao());
DROP POLICY IF EXISTS so_o_proprio_canal ON ticket_msgs;
CREATE POLICY so_o_proprio_canal ON ticket_msgs TO canais
    USING (canal = canal_da_sessao()) WITH CHECK (canal = canal_da_sessao() AND de = 'cliente');

-- vínculo do canal com a agência: o canal lê e decide só o próprio, sem ver as outras agências
CREATE OR REPLACE FUNCTION vinculo_do_canal()
RETURNS TABLE (agencia_apelido text, agencia text, agencia_dominio text, status text, nivel text,
               pedido_em timestamptz, decidido_por text, decidido_em timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS
$$ SELECT a.apelido, a.nome, a.dominio, v.status, v.nivel, v.pedido_em, v.decidido_por, v.decidido_em
     FROM agencia_canais v JOIN agencias a ON a.apelido = v.agencia
    WHERE v.canal = canal_da_sessao() $$;

-- muda só se o status atual for um dos esperados (evita corrida); devolve quantas linhas mudaram
CREATE OR REPLACE FUNCTION decidir_vinculo(novo_status text, novo_nivel text, por text, esperados text[])
RETURNS int LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS
$$ DECLARE n int;
BEGIN
    UPDATE agencia_canais
       SET status = novo_status, nivel = COALESCE(novo_nivel, nivel), decidido_por = left(por, 80), decidido_em = now()
     WHERE canal = canal_da_sessao() AND status = ANY (esperados);
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END $$;
"""

PERMISSOES = r"""
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO canais, central_agencia, central_adm;

GRANT EXECUTE ON FUNCTION canal_da_sessao() TO canais;
GRANT EXECUTE ON FUNCTION vinculo_do_canal() TO canais;
GRANT EXECUTE ON FUNCTION decidir_vinculo(text, text, text, text[]) TO canais;
GRANT SELECT, INSERT, UPDATE ON tickets TO canais;
GRANT SELECT, INSERT ON ticket_msgs TO canais;
GRANT USAGE ON SEQUENCE ticket_msgs_n_seq TO canais;
GRANT SELECT, INSERT, UPDATE ON canal_docs TO canais;

GRANT SELECT ON agencias, agencia_canais TO central_agencia;
GRANT UPDATE (cor, logo, logo_tipo) ON agencias TO central_agencia;
GRANT SELECT, INSERT, UPDATE, DELETE ON membros, membro_canais TO central_agencia;

GRANT SELECT, INSERT ON registro_adm TO central_adm;
GRANT USAGE ON SEQUENCE registro_adm_n_seq TO central_adm;
"""


class SemBanco(Exception):
    pass


def exigir():
    if psycopg is None:
        raise SemBanco("Falta a biblioteca psycopg (pip install 'psycopg[binary]').")


class Banco:
    """Conexões reaproveitadas (até `max_livres` paradas esperando), refeitas se caírem.
    Use `with b.tx() as cur:` para cada operação: tudo dentro vira uma transação só."""

    def __init__(self, url: str, max_livres: int = 4):
        exigir()
        if not url:
            raise SemBanco("Endereço do banco vazio.")
        self.url = url
        self.max_livres = max_livres
        self._livres: list = []
        self._lock = threading.Lock()

    def _pegar(self):
        while True:
            with self._lock:
                if not self._livres:
                    break
                c, desde = self._livres.pop()  # a mais recente primeiro
            if c.closed or c.broken:
                continue
            if time.monotonic() - desde > 30:  # parada há tempo: testa (o banco pode ter reiniciado)
                try:
                    c.execute("SELECT 1")
                except psycopg.Error:
                    c.close()
                    continue
            return c
        return psycopg.connect(self.url, autocommit=True, row_factory=dict_row, connect_timeout=5, application_name="central")

    def _devolver(self, c):
        if c.closed or c.broken:
            return
        with self._lock:
            if len(self._livres) < self.max_livres:
                self._livres.append((c, time.monotonic()))
                return
        c.close()

    @contextlib.contextmanager
    def tx(self):
        c = self._pegar()
        try:
            with c.transaction():
                with c.cursor() as cur:
                    yield cur
        finally:
            self._devolver(c)

    def um(self, consulta, args=()):
        with self.tx() as cur:
            cur.execute(consulta, args)
            return cur.fetchone() if cur.description else None

    def todos(self, consulta, args=()):
        with self.tx() as cur:
            cur.execute(consulta, args)
            return cur.fetchall() if cur.description else []

    def executar(self, consulta, args=()) -> int:
        with self.tx() as cur:
            cur.execute(consulta, args)
            return cur.rowcount

    def fechar(self):
        with self._lock:
            livres, self._livres = self._livres, []
        for c, _ in livres:
            c.close()


def papel_existe(cur, nome: str) -> bool:
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (nome,))
    return cur.fetchone() is not None


def criar_ou_trocar_senha(cur, nome: str, senha: str, grupo: str | None = None):
    """Cria o papel com login (ou troca a senha se já existe). Nome e senha entram como identificador/literal escapados."""
    if papel_existe(cur, nome):
        cur.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(nome), sql.Literal(senha)))
    else:
        cur.execute(sql.SQL("CREATE ROLE {} WITH LOGIN NOINHERIT PASSWORD {}").format(sql.Identifier(nome), sql.Literal(senha)))
    if grupo:
        cur.execute(sql.SQL("ALTER ROLE {} INHERIT").format(sql.Identifier(nome)))
        cur.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(grupo), sql.Identifier(nome)))


def preparar(url_super: str, banco: str = "central"):
    """Cria (ou confere) o banco, os papéis, as tabelas e as permissões. Pode rodar quantas vezes quiser."""
    exigir()
    with psycopg.connect(trocar_banco(url_super, "postgres"), autocommit=True) as c:
        cur = c.cursor()
        for papel in ("central_dono", "canais"):
            if not papel_existe(cur, papel):
                cur.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(papel)))
        for papel in ("central_agencia", "central_adm"):
            if not papel_existe(cur, papel):  # sem senha ainda: o clientes.sh define com `papel-senha`
                cur.execute(sql.SQL("CREATE ROLE {} LOGIN NOINHERIT").format(sql.Identifier(papel)))
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (banco,))
        if not cur.fetchone():
            cur.execute(sql.SQL("CREATE DATABASE {} OWNER central_dono").format(sql.Identifier(banco)))
        cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(banco)))
        cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO canais, central_agencia, central_adm").format(sql.Identifier(banco)))
    with psycopg.connect(url_super, autocommit=True) as c:
        with c.transaction():
            cur = c.cursor()
            cur.execute("ALTER SCHEMA public OWNER TO central_dono")
            cur.execute("SET ROLE central_dono")
            cur.execute(ESQUEMA)
            cur.execute(PERMISSOES)
            cur.execute("RESET ROLE")


def trocar_banco(url: str, banco: str) -> str:
    from urllib.parse import urlsplit, urlunsplit
    u = urlsplit(url)
    return urlunsplit((u.scheme, u.netloc, "/" + banco, u.query, ""))


def url_com(url_super: str, usuario: str, senha: str, banco: str = "central") -> str:
    """Mesmo servidor do url_super, com outro usuário/senha/banco."""
    from urllib.parse import quote, urlsplit
    u = urlsplit(url_super)
    host = u.hostname or "127.0.0.1"
    porta = u.port or 5432
    return f"postgresql://{quote(usuario, safe='')}:{quote(senha, safe='')}@{host}:{porta}/{quote(banco, safe='')}"
