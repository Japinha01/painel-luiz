"""Testes de integração: sobe 2 painéis de canal + o site das agências de verdade (em pastas temporárias)
e confere os caminhos felizes e as tentativas de invasão (CSRF, caminho de arquivo, cookie falso, passe
reaproveitado, agência vendo canal alheio, só leitura tentando alterar, tamanho de envio inválido...).

Rodar (na pasta mcp/):  python3 -m unittest discover -s testes -v
Não precisa de Google, Meta nem internet. Sobe um Postgres temporário (testes/pg_local.py): precisa dos
programas do Postgres e do psycopg; sem eles os testes são pulados. Usa as portas 19101, 19102 e 18891.
Os dados começam como os arquivos JSON antigos e passam pela migração (central_banco.py migrar).
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pg_local  # noqa: E402

MCP = Path(__file__).resolve().parent.parent
P1, P2, PA = 19101, 19102, 18891
K1, K2 = "k1" * 20, "k2" * 20
CONVITE = "CONVITEDONO1234567890abcdefgh"


class SemRedir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


ABRIR = urllib.request.build_opener(SemRedir)


class Cliente:
    """Navegador mínimo: guarda cookies (inclusive os Secure, aqui é tudo http local)."""
    def __init__(self, porta, host):
        self.porta, self.host, self.ck = porta, host, {}

    def req(self, metodo, caminho, corpo=None, cab=None, bruto=None, csrf=True):
        h = {"Host": self.host}
        if csrf:
            h.update({"X-Painel": "1", "X-Agencia-Site": "1"})
        if corpo is not None:
            h["Content-Type"] = "application/json"
        if self.ck:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.ck.items())
        h.update(cab or {})
        dados = bruto if bruto is not None else (json.dumps(corpo).encode() if corpo is not None else None)
        r = urllib.request.Request(f"http://127.0.0.1:{self.porta}{caminho}", data=dados, headers=h, method=metodo)
        try:
            resp = ABRIR.open(r, timeout=20)
        except urllib.error.HTTPError as e:
            resp = e
        for sc in resp.headers.get_all("Set-Cookie") or []:
            k, _, v = sc.split(";")[0].partition("=")
            if v:
                self.ck[k] = v
            else:
                self.ck.pop(k, None)
        texto = resp.read().decode("utf-8", "replace")
        try:
            j = json.loads(texto)
        except ValueError:
            j = texto
        return resp.status, resp.headers, j


def esperar_porta(p, limite=15):
    fim = time.time() + limite
    while time.time() < fim:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) == 0:
                return
        time.sleep(0.1)
    raise RuntimeError(f"porta {p} não abriu")


class Integracao(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        motivo = pg_local.disponivel()
        if motivo:
            raise unittest.SkipTest(motivo)
        import banco
        import psycopg
        cls.pg = pg_local.PgLocal()
        cls.tmp = Path(tempfile.mkdtemp(prefix="central-integ-"))
        # dados no formato antigo (JSON), que a migração passa para o banco
        ag = cls.tmp / "agencias" / "demo"
        ag.mkdir(parents=True)
        (ag / "config.json").write_text(json.dumps({
            "apelido": "demo", "dominio": "ag.test", "nome": "Agência Teste", "limite": 5, "dominio_canais": "test",
            "canais": {"padaria": {"porta": P1, "chave": K1, "dominio": "padaria.test", "nome": "Padaria"},
                       "clinica": {"porta": P2, "chave": K2, "dominio": "clinica.test", "nome": "Clínica"}}}))
        (ag / "dados.json").write_text(json.dumps({"membros": [{"id": "a" * 16, "nome": "", "email": "", "papel": "dono", "canais": "todos",
                                                                "v": 0, "convite": CONVITE, "convite_ate": 9999999999}], "marca": {}}))
        outra = cls.tmp / "agencias" / "outra"
        outra.mkdir()
        (outra / "config.json").write_text(json.dumps({"apelido": "outra", "dominio": "outra.test", "nome": "Outra", "limite": 5, "canais": {}}))
        (outra / "dados.json").write_text(json.dumps({"membros": [], "marca": {}}))
        for i, ap in enumerate(("padaria", "clinica"), 1):
            d = cls.tmp / ap / "dados"
            d.mkdir(parents=True)
            vinc = {"agencia_apelido": "demo", "agencia": "Agência Teste", "status": "pendente" if i == 1 else "aprovado",
                    "nivel": "leitura" if i == 1 else "conversas"}
            (d / "agencia.json").write_text(json.dumps(vinc))
        (cls.tmp / "padaria" / "dados" / "tickets.json").write_text(json.dumps([
            {"id": "c" * 16, "assunto": "Chamado antigo", "autor": "Zé", "status": "aberto", "criado_em": "2026-11-30T10:00:00+00:00",
             "atualizado_em": "2026-11-30T10:00:00+00:00", "msgs": [{"de": "cliente", "autor": "Zé", "texto": "Socorro", "em": "2026-11-30T10:00:00+00:00"}]}]))
        (cls.tmp / "clinica" / "dados" / "recados.json").write_text(json.dumps([
            {"id": "e" * 16, "autor": "Ana", "texto": "Recado de antes do banco", "em": "2026-11-30T10:00:00+00:00"}]))
        (cls.tmp / "clinica" / "dados" / "usuarios.json").write_text(json.dumps(["Ana"]))
        cls.env_cli = {"PATH": os.environ.get("PATH", ""), "CENTRAL_BANCO_SU": cls.pg.url_super, "CENTRAL_BANCO_ENV": "/nao-existe"}
        banco.preparar(cls.pg.url_super)
        cls.cli("migrar", str(cls.tmp))
        for ap in ("padaria", "clinica"):
            cls.cli("migrar-canal", str(cls.tmp), ap)
        cls.urls = {}
        with psycopg.connect(cls.pg.url_super, autocommit=True) as c:
            cur = c.cursor()
            for nome, grupo in (("canal_padaria", "canais"), ("canal_clinica", "canais"), ("central_agencia", None), ("central_adm", None)):
                banco.criar_ou_trocar_senha(cur, nome, "s-" + nome, grupo)
                cls.urls[nome] = banco.url_com(cls.pg.url_super, nome, "s-" + nome)
        base = {"PATH": os.environ.get("PATH", ""), "HOME": str(cls.tmp), "PYTHONDONTWRITEBYTECODE": "1"}
        cls.procs = []
        for i, (porta, chave, ap) in enumerate(((P1, K1, "padaria"), (P2, K2, "clinica")), 1):
            env = dict(base, PAINEL_SENHA="senha-comum-123", PAINEL_CHAVE="x" * 64, PAINEL_PORTA=str(porta), PAINEL_DADOS=str(cls.tmp / ap / "dados"),
                       PAINEL_NOME=f"Canal {i}", PAINEL_AGENCIA_CHAVE=chave, MCP_HOST_PUBLICO=f"c{i}.test", PAINEL_BANCO_URL=cls.urls["canal_" + ap])
            cls.procs.append(subprocess.Popen([sys.executable, "painel_servidor.py"], cwd=MCP, env=env,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        env = dict(base, AGENCIA_CHAVE="y" * 64, AGENCIA_PORTA=str(PA), AGENCIA_BANCO_URL=cls.urls["central_agencia"],
                   AGENCIA_ESQUEMA_CANAL="http", AGENCIA_COMANDO="false")
        cls.procs.append(subprocess.Popen([sys.executable, "agencia_servidor.py"], cwd=MCP, env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        for p in (P1, P2, PA):
            esperar_porta(p)
        # o dono aceita o convite (cria e-mail e senha)
        cls.dono = Cliente(PA, "ag.test")
        s, _, j = cls.dono.req("POST", f"/api/convite/{CONVITE}", {"nome": "Marina", "email": "marina@ex.com", "senha": "segredo123"})
        assert s == 200, j

    @classmethod
    def cli(cls, *args):
        r = subprocess.run([sys.executable, "central_banco.py", *args], cwd=MCP, env=cls.env_cli, capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            raise AssertionError(f"central_banco {args[0]}: {r.stdout} {r.stderr}")
        return r.stdout

    @classmethod
    def tearDownClass(cls):
        for p in cls.procs:
            p.terminate()
        for p in cls.procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        shutil.rmtree(cls.tmp, ignore_errors=True)
        cls.pg.parar()

    # ---------- ajudas
    def passe(self, cliente, ap, ir=""):
        s, h, _ = cliente.req("GET", f"/entrar/{ap}" + (f"?ir={ir}" if ir else ""))
        self.assertEqual(s, 302)
        return h["Location"], re.search(r"t=([^&]+)", h["Location"]).group(1) if "t=" in h["Location"] else None

    def entrar_no_canal(self, cliente_ag, ap, porta):
        _, t = self.passe(cliente_ag, ap)
        c = Cliente(porta, f"{ap}.test")
        s, h, _ = c.req("GET", "/api/agencia/entrar?t=" + t)
        return c, h["Location"]

    def dono_do_canal(self, porta):
        c = Cliente(porta, "c.test")
        s, _, j = c.req("POST", "/api/login", {"nome": "Zé", "senha": "senha-comum-123"})
        self.assertEqual(s, 200, j)
        return c

    def novo_membro(self, papel, canais):
        s, _, j = self.dono.req("POST", "/api/membros", {"nome": papel.title(), "email": f"{papel}{time.time_ns()}@ex.com", "papel": papel, "canais": canais})
        self.assertEqual(s, 200, j)
        tok = j["link"].rsplit("/", 1)[1]
        c = Cliente(PA, "ag.test")
        s, _, j2 = c.req("POST", f"/api/convite/{tok}", {"nome": papel.title(), "email": j["membro"]["email"], "senha": "segredo123"})
        self.assertEqual(s, 200, j2)
        return c

    # ---------- site da agência
    def test_agencia_pede_login(self):
        self.assertEqual(Cliente(PA, "ag.test").req("GET", "/api/canais")[0], 401)
        self.assertEqual(Cliente(PA, "ag.test").req("GET", "/api/membros")[0], 401)

    def test_endereco_desconhecido_nao_abre_agencia(self):
        self.assertEqual(Cliente(PA, "qualquer.test").req("GET", "/api/publico")[0], 404)

    def test_login_errado_e_limite(self):
        c = Cliente(PA, "ag.test")
        s, _, j = c.req("POST", "/api/login", {"email": "marina@ex.com", "senha": "errada"})
        self.assertEqual(s, 401)

    def test_convite_usado_nao_vale_de_novo(self):
        s, _, _ = Cliente(PA, "ag.test").req("POST", f"/api/convite/{CONVITE}", {"nome": "Intruso", "email": "x@ex.com", "senha": "12345678"})
        self.assertEqual(s, 404)
        self.assertEqual(Cliente(PA, "ag.test").req("GET", "/api/convite/" + "z" * 30)[0], 404)
        self.assertIn(Cliente(PA, "ag.test").req("GET", "/api/convite/../../etc")[0], (401, 404))

    def test_csrf_sem_cabecalho_e_recusado(self):
        s, _, _ = self.dono.req("POST", "/api/marca", {"cor": "azul"}, csrf=False)
        self.assertEqual(s, 403)

    def test_cookie_da_agencia_nao_vale_em_outra_agencia(self):
        c = Cliente(PA, "outra.test")
        c.ck = dict(self.dono.ck)
        self.assertEqual(c.req("GET", "/api/eu")[0], 401)

    def test_cookie_falsificado(self):
        c = Cliente(PA, "ag.test")
        c.ck = {"ag_sessao": "eyJhIjoiZGVtbyJ9." + "0" * 64}
        self.assertEqual(c.req("GET", "/api/eu")[0], 401)

    def test_tamanho_de_envio_invalido(self):
        s, _, _ = self.dono.req("POST", "/api/marca", bruto=b"{}", cab={"Content-Length": "-1", "Content-Type": "application/json"})
        self.assertIn(s, (400,))

    def test_logo_so_aceita_imagem(self):
        s, _, j = self.dono.req("POST", "/api/marca/logo", bruto=b"<svg onload=alert(1)>", cab={"Content-Type": "application/octet-stream"})
        self.assertEqual(s, 400, j)
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
        s, _, j = self.dono.req("POST", "/api/marca/logo", bruto=png, cab={"Content-Type": "application/octet-stream"})
        self.assertEqual(s, 200, j)
        s, h, _ = Cliente(PA, "ag.test").req("GET", "/logo")
        self.assertEqual((s, h["Content-Type"], h["X-Content-Type-Options"]), (200, "image/png", "nosniff"))

    def test_cards_respeitam_aprovacao_do_canal(self):
        s, _, j = self.dono.req("GET", "/api/canais?fresco=1")
        self.assertEqual(s, 200)
        por = {c["apelido"]: c for c in j["canais"]}
        self.assertEqual(por["padaria"]["vinculo"]["status"], "pendente")
        self.assertNotIn("google", por["padaria"])  # pendente: nada de números
        self.assertEqual(por["clinica"]["vinculo"], {"status": "aprovado", "nivel": "conversas"})

    def test_relatorio_bloqueado_sem_aprovacao(self):
        s, _, j = self.dono.req("GET", "/api/canais/padaria/relatorio?inicio=2026-11-01&fim=2026-11-30")
        self.assertEqual(s, 502, j)

    def test_editor_e_leitura_nao_mexem_na_equipe_nem_no_plano(self):
        ed = self.novo_membro("editor", ["clinica"])
        self.assertEqual(ed.req("GET", "/api/membros")[0], 403)
        self.assertEqual(ed.req("POST", "/api/canais", {"nome": "X"})[0], 403)
        self.assertEqual(ed.req("POST", "/api/canais/pedir", {"endereco": "a.test"})[0], 403)
        self.assertEqual(ed.req("DELETE", "/api/canais/clinica")[0], 403)
        self.assertEqual(ed.req("POST", "/api/marca", {"cor": "rosa"})[0], 403)
        self.assertEqual([c["apelido"] for c in ed.req("GET", "/api/eu")[2]["canais"]], ["clinica"])
        self.assertEqual(ed.req("GET", "/entrar/padaria")[0], 404)  # canal que não é dele
        self.assertEqual(ed.req("GET", "/api/canais/padaria/relatorio?inicio=2026-11-01&fim=2026-11-30")[0], 404)

    def test_agencia_nao_cria_canal_nem_site(self):
        s, _, j = self.dono.req("POST", "/api/canais", {"nome": "Canal Novo"})
        self.assertEqual(s, 403, j)
        self.assertNotIn("pode_criar", self.dono.req("GET", "/api/eu")[2]["agencia"])

    def test_tirar_canal_so_os_da_propria_agencia(self):
        self.assertEqual(self.dono.req("DELETE", "/api/canais/naoexiste")[0], 404)
        self.assertEqual(self.dono.req("DELETE", "/api/canais/..%2F..%2Fetc")[0], 404)

    def test_dono_nao_se_remove_nem_vira_outro_papel(self):
        eu = self.dono.req("GET", "/api/eu")[2]
        self.assertEqual(self.dono.req("DELETE", f"/api/membros/{eu['id']}")[0], 400)
        self.assertEqual(self.dono.req("POST", f"/api/membros/{eu['id']}", {"papel": "leitura"})[0], 400)
        self.assertEqual(self.dono.req("POST", "/api/membros", {"papel": "dono", "canais": "todos"})[0], 400)

    # ---------- painel do canal
    def test_painel_pede_login_e_barra_csrf(self):
        c = Cliente(P1, "c.test")
        self.assertEqual(c.req("GET", "/api/eu")[0], 401)
        dono = self.dono_do_canal(P1)
        self.assertEqual(dono.req("POST", "/api/recados", {"texto": "oi"}, csrf=False)[0], 403)

    def test_painel_nao_entrega_arquivos_fora_da_pasta(self):
        c = Cliente(P1, "c.test")
        for caminho in ("/../.env", "/..%2f.env", "/%2e%2e/painel_servidor.py", "/../../etc/passwd", "/painel/../../.env"):
            s, _, corpo = c.req("GET", caminho)
            self.assertIn(s, (400, 404), caminho)
            self.assertNotIn("PAINEL_CHAVE", str(corpo))

    def test_resumo_so_pela_rede_interna_com_chave(self):
        c = Cliente(P2, "c.test")
        self.assertEqual(c.req("GET", "/api/agencia/resumo")[0], 404)
        self.assertEqual(c.req("GET", "/api/agencia/resumo", cab={"X-Agencia": "errada"})[0], 404)
        self.assertEqual(c.req("GET", "/api/agencia/resumo", cab={"X-Agencia": K2, "X-Real-IP": "8.8.8.8"})[0], 404)  # veio pelo nginx
        self.assertEqual(c.req("GET", "/api/agencia/resumo", cab={"X-Agencia": K1})[0], 404)  # chave de outro canal
        self.assertEqual(c.req("GET", "/api/agencia/resumo", cab={"X-Agencia": K2})[0], 200)

    def test_canal_pendente_nao_deixa_agencia_entrar(self):
        c, loc = self.entrar_no_canal(self.dono, "padaria", P1)
        self.assertEqual(loc, "/?agencia=pendente")
        self.assertNotIn("painel_sessao", c.ck)

    def test_passe_nao_vale_duas_vezes_nem_em_outro_canal(self):
        _, t = self.passe(self.dono, "clinica")
        self.assertEqual(Cliente(P1, "p.test").req("GET", "/api/agencia/entrar?t=" + t)[1]["Location"], "/?agencia=expirou")  # outro canal
        c = Cliente(P2, "c.test")
        self.assertEqual(c.req("GET", "/api/agencia/entrar?t=" + t)[1]["Location"], "/")
        self.assertEqual(Cliente(P2, "c.test").req("GET", "/api/agencia/entrar?t=" + t)[1]["Location"], "/?agencia=expirou")

    def test_nome_da_agencia_nao_se_confunde_com_pessoa_do_canal(self):
        c, _ = self.entrar_no_canal(self.dono, "clinica", P2)
        nome = c.req("GET", "/api/eu")[2]["nome"]
        self.assertTrue(nome.endswith("(agência)"), nome)

    def test_nivel_conversas(self):
        c, _ = self.entrar_no_canal(self.dono, "clinica", P2)
        self.assertEqual(c.req("POST", "/api/recados", {"texto": "da agência"})[0], 200)
        self.assertEqual(c.req("POST", "/api/gerenciar/abcdefghijk", {})[0], 403)
        self.assertEqual(c.req("DELETE", "/api/gerenciar/abcdefghijk")[0], 403)
        self.assertEqual(c.req("POST", "/api/agendamentos?titulo=x", bruto=b"x", cab={"Content-Type": "video/mp4"})[0], 403)
        self.assertEqual(c.req("POST", "/api/instagram/desconectar", {})[0], 403)
        self.assertEqual(c.req("GET", "/api/registro")[0], 403)  # registro tem IPs: só do canal
        self.assertEqual(c.req("POST", "/api/vinculo", {"acao": "nivel", "nivel": "completo"})[0], 403)  # não se promove

    def test_membro_so_leitura_vira_leitura_no_canal(self):
        lt = self.novo_membro("leitura", ["clinica"])
        c, loc = self.entrar_no_canal(lt, "clinica", P2)
        self.assertEqual(loc, "/")
        self.assertTrue(c.req("GET", "/api/eu")[2]["agencia"]["so_leitura"])
        self.assertEqual(c.req("POST", "/api/recados", {"texto": "x"})[0], 403)
        self.assertEqual(c.req("GET", "/api/recados")[0], 403)
        self.assertEqual(c.req("POST", "/api/opiniao", {"texto": "bom"})[0], 200)

    def test_fluxo_aprovar_mudar_e_tirar_acesso(self):
        dono = self.dono_do_canal(P1)
        self.assertEqual(dono.req("GET", "/api/eu")[2]["vinculo"]["status"], "pendente")
        self.assertEqual(dono.req("POST", "/api/vinculo", {"acao": "aprovar", "nivel": "admin"})[0], 400)
        s, _, j = dono.req("POST", "/api/vinculo", {"acao": "aprovar", "nivel": "leitura"})
        self.assertEqual((s, j["vinculo"]["status"]), (200, "aprovado"))
        ag, loc = self.entrar_no_canal(self.dono, "padaria", P1)
        self.assertEqual(loc, "/")
        self.assertEqual(ag.req("POST", "/api/recados", {"texto": "x"})[0], 403)
        self.assertEqual(ag.req("GET", "/api/dados/canal_resumo")[0], 502)  # passa da permissão (só falta o Google aqui)
        dono.req("POST", "/api/vinculo", {"acao": "nivel", "nivel": "completo"})
        self.assertNotEqual(ag.req("POST", "/api/recados", {"texto": "agora pode"})[0], 403)
        dono.req("POST", "/api/vinculo", {"acao": "remover"})
        self.assertEqual(ag.req("GET", "/api/eu")[0], 401)  # sai na hora
        self.assertEqual(self.entrar_no_canal(self.dono, "padaria", P1)[1], "/?agencia=sem_acesso")
        # volta ao pendente para os outros testes não dependerem da ordem
        self.sql_super("UPDATE agencia_canais SET status = 'pendente', nivel = 'leitura' WHERE canal = 'padaria'")

    def test_recado_so_quem_escreveu_apaga(self):
        a = self.dono_do_canal(P2)
        s, _, j = a.req("POST", "/api/recados", {"texto": "meu recado"})
        self.assertEqual(s, 200)
        b = Cliente(P2, "c.test")
        b.req("POST", "/api/login", {"nome": "Outra Pessoa", "senha": "senha-comum-123"})
        self.assertEqual(b.req("DELETE", f"/api/recados/{j['id']}")[0], 403)
        self.assertEqual(b.req("DELETE", "/api/recados/../../x")[0], 404)
        self.assertEqual(a.req("DELETE", f"/api/recados/{j['id']}")[0], 200)

    def test_injecao_em_parametros_e_recusada(self):
        dono = self.dono_do_canal(P2)
        for q in ("/api/dados/rm%20-rf%20%2F", "/api/dados/canal_resumo%3Brm%20-rf", "/api/dados/metricas_diarias?inicio=2026-01-01%27%20OR%201=1--",
                  "/api/dados/curva_retencao?video_id=../../etc/passwd", "/api/dados/__import__"):
            self.assertIn(dono.req("GET", q)[0], (400, 404), q)
        self.assertEqual(dono.req("POST", "/api/recados", {"imagem": "data:image/svg+xml;base64,PHN2Zz4="})[0], 400)


    # ---------- banco (Postgres)
    def sql_super(self, q, args=()):
        import psycopg
        with psycopg.connect(self.pg.url_super, autocommit=True) as c:
            cur = c.cursor()
            cur.execute(q, args)
            return cur.fetchall() if cur.description else None

    def como(self, papel):
        import banco
        b = banco.Banco(self.urls[papel])
        self.addCleanup(b.fechar)
        return b

    def test_migracao_trouxe_tudo_e_guardou_os_arquivos(self):
        self.assertEqual(self.sql_super("SELECT apelido FROM agencias ORDER BY 1"), [("demo",), ("outra",)])
        self.assertEqual(self.sql_super("SELECT canal, status, nivel FROM agencia_canais ORDER BY 1"),
                         [("clinica", "aprovado", "conversas"), ("padaria", "pendente", "leitura")])
        self.assertTrue((self.tmp / "agencias" / "demo" / "config.json.migrado").exists())
        self.assertFalse((self.tmp / "padaria" / "dados" / "tickets.json").exists())
        dono = self.dono_do_canal(P1)
        itens = dono.req("GET", "/api/suporte")[2]["itens"]
        self.assertIn("Chamado antigo", [t["assunto"] for t in itens])
        self.assertIn("Nada para migrar", self.cli("migrar", str(self.tmp)))  # rodar de novo não quebra nem duplica
        self.assertEqual(self.sql_super("SELECT count(*) FROM tickets WHERE id = %s", ("c" * 16,)), [(1,)])

    def test_dados_do_canal_no_banco(self):
        self.assertFalse((self.tmp / "clinica" / "dados" / "recados.json").exists())
        self.assertTrue((self.tmp / "clinica" / "dados" / "recados.json.migrado").exists())
        dono = self.dono_do_canal(P2)
        textos = [x.get("texto") for x in dono.req("GET", "/api/recados")[2]["itens"]]
        self.assertIn("Recado de antes do banco", textos)
        s, _, j = dono.req("POST", "/api/recados", {"texto": "novo no banco"})
        self.assertEqual(s, 200, j)
        self.assertFalse((self.tmp / "clinica" / "dados" / "recados.json").exists())  # não volta a gravar arquivo
        docs = dict(self.sql_super("SELECT nome, jsonb_typeof(dados) FROM canal_docs WHERE canal = 'clinica'"))
        for nome in ("recados.json", "usuarios.json", "registro.json"):
            self.assertIn(nome, docs)
        # a padaria não enxerga nem altera os dados da clínica
        import psycopg
        padaria = self.como("canal_padaria")
        self.assertEqual({r["canal"] for r in padaria.todos("SELECT canal FROM canal_docs")}, {"padaria"})
        self.assertEqual(padaria.executar("UPDATE canal_docs SET dados = '[]' WHERE canal = 'clinica'"), 0)
        with self.assertRaises(psycopg.Error):
            padaria.todos("INSERT INTO canal_docs (canal, nome, dados) VALUES ('clinica', 'senhas.json', '{}')")
        with self.assertRaises(psycopg.Error):
            padaria.todos("DELETE FROM canal_docs")
        resumo = json.loads(self.cli("adm-resumo"))
        self.assertGreaterEqual(resumo["clinica"]["usuarios"], 1)

    def test_chamado_ida_e_volta_com_o_suporte(self):
        dono = self.dono_do_canal(P2)
        s, _, j = dono.req("POST", "/api/suporte", {"assunto": "Ajuda'); DROP TABLE tickets;--", "texto": "Oi"})
        self.assertEqual(s, 200, j)
        tid = j["item"]["id"]
        todos = json.loads(self.cli("tickets-json"))
        meu = next(t for t in todos if t["id"] == tid)
        self.assertEqual((meu["cliente"], meu["assunto"]), ("clinica", "Ajuda'); DROP TABLE tickets;--"))  # guardado como texto
        import base64
        self.cli("ticket", "clinica", tid, "responder", base64.b64encode("Resolvido".encode()).decode())
        item = next(t for t in dono.req("GET", "/api/suporte")[2]["itens"] if t["id"] == tid)
        self.assertEqual((item["status"], item["msgs"][-1]["de"]), ("respondido", "suporte"))
        # o outro canal não vê nem mexe nesse chamado
        outro = self.dono_do_canal(P1)
        self.assertNotIn(tid, [t["id"] for t in outro.req("GET", "/api/suporte")[2]["itens"]])
        self.assertEqual(outro.req("POST", f"/api/suporte/{tid}/fechar", {})[0], 404)

    def test_canal_no_banco_so_ve_o_que_e_dele(self):
        import psycopg
        padaria = self.como("canal_padaria")
        self.assertEqual([r["status"] for r in padaria.todos("SELECT * FROM vinculo_do_canal()")], ["pendente"])
        for q in ("SELECT * FROM agencias", "SELECT chave FROM agencia_canais", "SELECT * FROM membros", "SELECT * FROM registro_adm",
                  "DELETE FROM tickets", "UPDATE agencia_canais SET status = 'aprovado'", "DROP TABLE tickets",
                  "INSERT INTO tickets (canal, id, assunto) VALUES ('clinica', 'dddddddddddddddd', 'x')",
                  "INSERT INTO ticket_msgs (ticket, de, texto) VALUES ('cccccccccccccccc', 'suporte', 'falso')",
                  "CREATE TABLE x (a int)"):
            with self.assertRaises(psycopg.Error, msg=q):
                padaria.todos(q)
        self.assertEqual(padaria.todos("SELECT DISTINCT canal FROM tickets"), [{"canal": "padaria"}])
        # decidir só mexe no próprio vínculo: a clínica tentando aprovar não muda a padaria
        self.como("canal_clinica").um("SELECT decidir_vinculo('aprovado', 'completo', 'x', ARRAY['pendente','aprovado'])")
        self.assertEqual(self.sql_super("SELECT status FROM agencia_canais WHERE canal = 'padaria'"), [("pendente",)])
        self.sql_super("UPDATE agencia_canais SET status = 'aprovado', nivel = 'conversas' WHERE canal = 'clinica'")

    def test_site_da_agencia_no_banco_tem_permissao_minima(self):
        import psycopg
        ag = self.como("central_agencia")
        for q in ("SELECT * FROM tickets", "UPDATE agencias SET limite = 999", "UPDATE agencia_canais SET status = 'aprovado'",
                  "DELETE FROM agencias", "INSERT INTO agencia_canais (agencia, canal, chave) VALUES ('demo', 'roubado', 'k')",
                  "SELECT * FROM registro_adm", "DROP TABLE membros"):
            with self.assertRaises(psycopg.Error, msg=q):
                ag.todos(q)
        adm = self.como("central_adm")
        for q in ("SELECT * FROM agencias", "SELECT * FROM membros", "SELECT * FROM tickets", "DELETE FROM registro_adm"):
            with self.assertRaises(psycopg.Error, msg=q):
                adm.todos(q)

    def test_sql_injection_no_site_da_agencia(self):
        c = Cliente(PA, "ag.test")
        for email in ("' OR '1'='1", "marina@ex.com' --", "x' UNION SELECT hash FROM membros --"):
            self.assertEqual(c.req("POST", "/api/login", {"email": email, "senha": "' OR '1'='1"})[0], 401, email)
        self.assertEqual(Cliente(PA, "ag.test' OR '1'='1").req("GET", "/api/publico")[0], 404)
        self.assertIn(c.req("GET", "/api/convite/x'%20OR%201=1--aaaaaaaaaaaaaaaaaaaa")[0], (404,))
        nome = "Robert'); DROP TABLE membros;--"
        s, _, j = self.dono.req("POST", "/api/membros", {"nome": nome, "email": "", "papel": "leitura", "canais": ["clinica"]})
        self.assertEqual(s, 200, j)
        self.assertEqual(j["membro"]["nome"], nome[:40])
        self.assertEqual(self.dono.req("DELETE", f"/api/membros/{j['membro']['id']}")[0], 200)
        self.assertEqual(self.sql_super("SELECT count(*) > 0 FROM membros"), [(True,)])  # tabela continua lá
        self.assertEqual(self.dono.req("DELETE", "/api/membros/'%20OR%201=1%20--")[0], 404)

    def test_tirar_canal_da_agencia_tira_das_pessoas_da_equipe(self):
        ed = self.novo_membro("editor", ["clinica"])
        self.assertEqual([c["apelido"] for c in ed.req("GET", "/api/eu")[2]["canais"]], ["clinica"])
        self.cli("ag-desligar", "demo", "clinica")
        self.assertEqual(ed.req("GET", "/api/eu")[2]["canais"], [])
        self.cli("ag-ligar", "demo", "clinica", str(P2), K2, "clinica.test", "Clínica", "aprovado")
        self.sql_super("UPDATE agencia_canais SET nivel = 'conversas' WHERE canal = 'clinica'")

    def test_canal_nao_entra_em_duas_agencias(self):
        with self.assertRaises(AssertionError):
            self.cli("ag-ligar", "outra", "clinica", str(P2), K2, "clinica.test", "Clínica", "pendente")


if __name__ == "__main__":
    unittest.main()
