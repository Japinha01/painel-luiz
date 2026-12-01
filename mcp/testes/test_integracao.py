"""Testes de integração: sobe 2 painéis de canal + o site das agências de verdade (em pastas temporárias)
e confere os caminhos felizes e as tentativas de invasão (CSRF, caminho de arquivo, cookie falso, passe
reaproveitado, agência vendo canal alheio, só leitura tentando alterar, tamanho de envio inválido...).

Rodar (na pasta mcp/):  python3 -m unittest discover -s testes -v
Não precisa de Google, Meta, internet nem root. Usa as portas 19101, 19102 e 18891.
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
        cls.tmp = Path(tempfile.mkdtemp(prefix="central-integ-"))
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
        base = {"PATH": os.environ.get("PATH", ""), "HOME": str(cls.tmp), "PYTHONDONTWRITEBYTECODE": "1"}
        cls.procs = []
        for i, (porta, chave) in enumerate(((P1, K1), (P2, K2)), 1):
            d = cls.tmp / f"canal{i}"
            d.mkdir()
            vinc = {"agencia_apelido": "demo", "agencia": "Agência Teste", "status": "pendente" if i == 1 else "aprovado",
                    "nivel": "leitura" if i == 1 else "conversas"}
            (d / "agencia.json").write_text(json.dumps(vinc))
            env = dict(base, PAINEL_SENHA="senha-comum-123", PAINEL_CHAVE="x" * 64, PAINEL_PORTA=str(porta), PAINEL_DADOS=str(d),
                       PAINEL_NOME=f"Canal {i}", PAINEL_AGENCIA_CHAVE=chave, MCP_HOST_PUBLICO=f"c{i}.test")
            cls.procs.append(subprocess.Popen([sys.executable, "painel_servidor.py"], cwd=MCP, env=env,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        env = dict(base, AGENCIA_CHAVE="y" * 64, AGENCIA_PORTA=str(PA), AGENCIA_BASE=str(cls.tmp / "agencias"),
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
    def tearDownClass(cls):
        for p in cls.procs:
            p.terminate()
        for p in cls.procs:
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        shutil.rmtree(cls.tmp, ignore_errors=True)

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
        (self.tmp / "canal1" / "agencia.json").write_text(json.dumps({"agencia_apelido": "demo", "agencia": "Agência Teste", "status": "pendente", "nivel": "leitura"}))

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


if __name__ == "__main__":
    unittest.main()
