"""Postgres temporário para os testes (initdb numa pasta temporária, porta livre, apagado no fim).

Precisa dos programas do Postgres (pacote postgresql) e da biblioteca psycopg. Sem eles, os testes
que usam banco são pulados. Como o Postgres não roda como root, usa o usuário "postgres" do sistema
quando os testes rodam como root.
"""
import glob
import os
import pwd
import shutil
import socket
import subprocess
import tempfile
import time

SENHA = "senha-super-de-teste"


def _bin():
    for d in sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True) + ["/usr/local/bin", "/usr/bin", "/opt/homebrew/bin"]:
        if os.path.exists(os.path.join(d, "initdb")) and os.path.exists(os.path.join(d, "pg_ctl")):
            return d
    return None


def disponivel() -> str | None:
    """Motivo para pular, ou None se dá para subir um Postgres de teste."""
    try:
        import psycopg  # noqa: F401
    except ImportError:
        return "falta psycopg (pip install 'psycopg[binary]')"
    if not _bin():
        return "faltam os programas do Postgres (initdb/pg_ctl)"
    if os.geteuid() == 0:
        try:
            pwd.getpwnam("postgres")
        except KeyError:
            return "rodando como root sem o usuário postgres"
    return None


def _porta_livre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class PgLocal:
    def __init__(self):
        self.bin = _bin()
        self.pasta = tempfile.mkdtemp(prefix="pg-teste-")
        self.porta = _porta_livre()
        self.dados = os.path.join(self.pasta, "dados")
        self.como = []
        if os.geteuid() == 0:
            u = pwd.getpwnam("postgres")
            os.chown(self.pasta, u.pw_uid, u.pw_gid)
            self.como = ["runuser", "-u", "postgres", "--"]
        senha = os.path.join(self.pasta, "senha")
        with open(senha, "w") as f:
            f.write(SENHA)
        if self.como:
            os.chown(senha, pwd.getpwnam("postgres").pw_uid, -1)
        self._rodar("initdb", "-D", self.dados, "-U", "postgres", "--pwfile", senha, "-A", "scram-sha-256", "-E", "UTF8", "--no-locale")
        self._rodar("pg_ctl", "-D", self.dados, "-l", os.path.join(self.pasta, "log"), "-w", "start",
                    "-o", f"-p {self.porta} -k {self.pasta} -c listen_addresses=127.0.0.1 -c fsync=off")
        self.url_super = f"postgresql://postgres:{SENHA}@127.0.0.1:{self.porta}/central"
        for _ in range(50):
            try:
                import psycopg
                psycopg.connect(f"postgresql://postgres:{SENHA}@127.0.0.1:{self.porta}/postgres", connect_timeout=2).close()
                break
            except Exception:
                time.sleep(0.1)

    def _rodar(self, prog, *args):
        subprocess.run([*self.como, os.path.join(self.bin, prog), *args], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, cwd="/")

    def parar(self):
        try:
            self._rodar("pg_ctl", "-D", self.dados, "-m", "immediate", "stop")
        except Exception:
            pass
        shutil.rmtree(self.pasta, ignore_errors=True)
