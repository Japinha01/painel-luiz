"""Testes unitários: assinaturas de login, passe da agência, limpeza de dados vindos de fora.

Rodar (na pasta mcp/):  python3 -m unittest discover -s testes -v
Não precisa de Google, Meta nem internet. Os testes de sessão da agência sobem um Postgres temporário
(testes/pg_local.py) e são pulados se não houver Postgres/psycopg.
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

AQUI = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(AQUI / "testes"))
_tmp = tempfile.mkdtemp(prefix="painel-teste-")
os.environ.update(PAINEL_SENHA="senha-comum-123", PAINEL_CHAVE="c" * 64, PAINEL_DADOS=_tmp,
                  PAINEL_AGENCIA_CHAVE="chave-do-canal-" + "k" * 30, AGENCIA_CHAVE="a" * 64)

import painel_servidor as ps  # noqa: E402
import agencia_servidor as ags  # noqa: E402
import banco  # noqa: E402
import pg_local  # noqa: E402


def _b64(obj):
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode()


class SessaoDoPainel(unittest.TestCase):
    def test_cookie_valido_volta_o_nome(self):
        self.assertEqual(ps.ler_sessao(ps.assinar("Maria")), "Maria")

    def test_cookie_alterado_e_recusado(self):
        corpo, sig = ps.assinar("Maria").rsplit(".", 1)
        falso = _b64({"n": "Admin", "e": int(time.time()) + 999, "v": 0})
        self.assertIsNone(ps.ler_sessao(f"{falso}.{sig}"))
        self.assertIsNone(ps.ler_sessao(corpo + "." + "0" * 64))
        self.assertIsNone(ps.ler_sessao("lixo"))
        self.assertIsNone(ps.ler_sessao(""))

    def test_cookie_vencido_e_recusado(self):
        self.assertIsNone(ps.ler_sessao(ps.assinar("Maria", dias=-1)))

    def test_cookie_assinado_com_outra_chave_e_recusado(self):
        corpo = _b64({"n": "Maria", "e": int(time.time()) + 999, "v": 0})
        sig = hmac.new(b"outra-chave" * 4, corpo.encode(), hashlib.sha256).hexdigest()
        self.assertIsNone(ps.ler_sessao(f"{corpo}.{sig}"))

    def test_senha_hash(self):
        h = ps._hash_senha("abc12345")
        self.assertTrue(ps._confere_hash("abc12345", h))
        self.assertFalse(ps._confere_hash("abc12346", h))
        self.assertFalse(ps._confere_hash("abc12345", "pbkdf2$xx$yy"))


class MarcaFeitoParaCriancas(unittest.TestCase):
    """O vídeo enviado tem que levar a mesma marca do canal: no YouTube, a do vídeo vale mais que a do canal."""

    def _enviar(self, status_canal):
        import http.client
        from unittest import mock
        enviados = []

        class Resposta:
            status = 200
            def __init__(self, corpo=b"{}", local=None): self._c, self._l = corpo, local
            def read(self): return self._c
            def getheader(self, _): return self._l

        class Conexao:
            def __init__(self, *a, **k): self.put = False
            def request(self, metodo, caminho, body=None, headers=None):
                self.put = metodo == "PUT"
                if not self.put: enviados.append(json.loads(body))
            def getresponse(self):
                return Resposta(b'{"id": "abc123"}') if self.put else Resposta(local="https://www.googleapis.com/upload/x?y=1")
            def close(self): pass

        arq = Path(tempfile.mkstemp(suffix=".bin")[1]); arq.write_bytes(b"0" * 10)
        yt = ps.ferr.YouTube(refresh_token="t")
        canal = {"id": "c", "snippet": {"title": "x"}, "statistics": {}, "status": status_canal}
        item = {"id": "i1", "titulo": "t", "descricao": "", "tags": []}
        with mock.patch.object(ps, "_token_upload", return_value="tok"), mock.patch.object(ps.ferr, "yt", return_value=yt), \
                mock.patch.object(yt, "canal", return_value=canal), \
                mock.patch.object(http.client, "HTTPSConnection", Conexao), mock.patch.object(ps, "_marcar"):
            ps.enviar_para_youtube(item, arq, "video/mp4")
        return enviados

    def test_canal_infantil_envia_video_infantil(self):
        env = self._enviar({"selfDeclaredMadeForKids": True, "madeForKids": True})
        self.assertIs(env[0]["status"]["selfDeclaredMadeForKids"], True)

    def test_canal_comum_continua_igual(self):
        for st in ({"selfDeclaredMadeForKids": False, "madeForKids": False}, {}):
            env = self._enviar(st)
            self.assertIs(env[0]["status"]["selfDeclaredMadeForKids"], False)

    def test_sem_resposta_do_google_nao_envia(self):
        from unittest import mock
        arq = Path(tempfile.mkstemp(suffix=".bin")[1])
        with mock.patch.object(ps, "_token_upload", return_value="tok"), mock.patch.object(ps, "_marcar") as marcar, \
                mock.patch.object(ps.ferr, "yt", side_effect=RuntimeError("sem conexão")), \
                mock.patch("http.client.HTTPSConnection", side_effect=AssertionError("não devia enviar")):
            ps.enviar_para_youtube({"id": "i2", "titulo": "t", "descricao": "", "tags": []}, arq, "video/mp4")
        self.assertEqual(marcar.call_args.kwargs["status"], "erro")

    def test_editar_nao_tira_a_marca(self):
        self.assertIs(ps.ferr._status_mantido({"privacyStatus": "private", "madeForKids": True})["selfDeclaredMadeForKids"], True)


class PasseDaAgencia(unittest.TestCase):
    def _passe(self, **mudar):
        corpo = {"n": "Ana", "e": int(time.time()) + 60, "r": os.urandom(8).hex(), "ro": False, "ag": {"n": "Ag", "u": "https://ag.ex.com/", "c": []}}
        corpo.update(mudar)
        b = _b64(corpo)
        return b + "." + hmac.new(ps.AGENCIA_CHAVE.encode(), b"sso:" + b.encode(), hashlib.sha256).hexdigest()

    def test_passe_vale_uma_vez_so(self):
        t = self._passe()
        self.assertIsNotNone(ps.confere_passe(t))
        self.assertIsNone(ps.confere_passe(t))

    def test_passe_vencido_ou_longo_demais(self):
        self.assertIsNone(ps.confere_passe(self._passe(e=int(time.time()) - 1)))
        self.assertIsNone(ps.confere_passe(self._passe(e=int(time.time()) + 3600)))

    def test_passe_alterado(self):
        corpo, sig = self._passe().rsplit(".", 1)
        falso = _b64({"n": "Ana", "e": int(time.time()) + 60, "r": "x" * 16, "ro": False})
        self.assertIsNone(ps.confere_passe(f"{falso}.{sig}"))
        self.assertIsNone(ps.confere_passe("x" * 7000))

    def test_passe_gerado_pela_agencia_e_aceito_pelo_painel(self):
        cfg = {"nome": "Ag", "dominio": "ag.ex.com", "canais": {"c1": {"chave": ps.AGENCIA_CHAVE, "nome": "C1"}}, "marca": {"cor": "azul", "logo": None}}
        m = {"id": "1" * 16, "nome": "Ana", "papel": "leitura"}
        d = ps.confere_passe(ags.passe(cfg["canais"]["c1"], m, "ag1", cfg, "", "c1"))
        self.assertIsNotNone(d)
        self.assertTrue(d["ro"])  # papel "só leitura" vai no passe
        self.assertEqual(d["ag"]["a"], "c1")

    def test_limpeza_do_que_vem_no_passe(self):
        a = ps._ag_limpo({"n": "<b>x</b>" * 30, "u": "javascript:alert(1)", "c": [["../etc", "x"], ["ok-1", "Nome"], "lixo"], "cor": "red;", "a": "../x"})
        self.assertEqual(a["u"], "")
        self.assertEqual(a["c"], [["ok-1", "Nome"]])
        self.assertEqual(a["cor"], "")
        self.assertEqual(a["a"], "")
        self.assertLessEqual(len(a["n"]), 60)
        self.assertEqual(ps._ag_limpo("lixo")["c"], [])


class SessaoDaAgencia(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        motivo = pg_local.disponivel()
        if motivo:
            raise unittest.SkipTest(motivo)
        cls.pg = pg_local.PgLocal()
        banco.preparar(cls.pg.url_super)
        ags._db = banco.Banco(cls.pg.url_super)  # superusuário: aqui só importa a lógica de sessão

    @classmethod
    def tearDownClass(cls):
        ags._db.fechar()
        ags._db = None
        cls.pg.parar()

    def setUp(self):
        with ags.db().tx() as cur:
            cur.execute("TRUNCATE agencias CASCADE")
            for ag in ("ag1", "ag2"):
                cur.execute("INSERT INTO agencias (apelido, nome, dominio) VALUES (%s, %s, %s)", (ag, ag, ag + ".test"))
            cur.execute("INSERT INTO membros (id, agencia, papel, hash, v) VALUES (%s, 'ag1', 'dono', %s, 1)", ("a" * 16, ags.hash_senha("x" * 8)))

    def test_cookie_de_uma_agencia_nao_vale_em_outra(self):
        m = ags.membro_por("ag1", "id", "a" * 16)
        ck = ags.assinar("ag1", m)
        self.assertIsNotNone(ags.ler_sessao(ck, "ag1"))
        self.assertIsNone(ags.ler_sessao(ck, "ag2"))

    def test_trocar_senha_derruba_sessoes(self):
        ck = ags.assinar("ag1", ags.membro_por("ag1", "id", "a" * 16))
        ags.db().executar("UPDATE membros SET v = v + 1")
        self.assertIsNone(ags.ler_sessao(ck, "ag1"))

    def test_pessoa_removida_perde_acesso(self):
        ck = ags.assinar("ag1", ags.membro_por("ag1", "id", "a" * 16))
        ags.db().executar("DELETE FROM membros")
        self.assertIsNone(ags.ler_sessao(ck, "ag1"))

    def test_agencia_pelo_endereco(self):
        self.assertEqual(ags.agencia_do_host("AG1.test:443"), "ag1")
        self.assertIsNone(ags.agencia_do_host("ag1.test' OR '1'='1"))
        self.assertIsNone(ags.agencia_do_host(""))


class RegrasDaEquipe(unittest.TestCase):
    def test_canais_por_papel(self):
        cfg = {"canais": {"a1": {}, "a2": {}}}
        self.assertEqual(ags.canais_do_membro(cfg, {"papel": "dono"}), ["a1", "a2"])
        self.assertEqual(ags.canais_do_membro(cfg, {"papel": "editor", "canais": ["a2", "naoexiste"]}), ["a2"])
        self.assertEqual(ags.canais_do_membro(cfg, {"papel": "leitura", "canais": "todos"}), ["a1", "a2"])
        self.assertEqual(ags.canais_do_membro(cfg, {"papel": "leitura"}), [])

    def test_membro_publico_nao_mostra_senha_nem_convite(self):
        pub = ags.membro_publico({"id": "a" * 16, "papel": "dono", "hash": "segredo", "convite": "tok"})
        self.assertNotIn("hash", pub)
        self.assertNotIn("convite", json.dumps(pub).replace("convite_pendente", ""))


if __name__ == "__main__":
    unittest.main()
