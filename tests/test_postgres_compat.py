"""Compatibilidade com PostgreSQL: normalização de URL e DDL do schema."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.schema import CreateTable

from agroroute.db import Base, make_engine, normalize_db_url


def test_normalize_postgres_url():
    # Railway/Heroku entregam postgres:// — e o SQLAlchemy 2.1 mudou o driver
    # padrão para psycopg (v3), que não instalamos: o driver fica fixo em psycopg2
    assert normalize_db_url("postgres://u:p@h:5432/db") == "postgresql+psycopg2://u:p@h:5432/db"
    assert normalize_db_url("postgresql://u:p@h/db") == "postgresql+psycopg2://u:p@h/db"
    # driver explícito e SQLite ficam intocados
    assert normalize_db_url("postgresql+psycopg2://u:p@h/db") == "postgresql+psycopg2://u:p@h/db"
    assert normalize_db_url("sqlite:///x.db") == "sqlite:///x.db"


def test_make_engine_uses_installed_psycopg2_driver():
    # o deploy de 04/11/2026 caiu com "No module named 'psycopg'": este teste
    # trava que a URL crua do Railway resolve para o driver que está instalado
    eng = make_engine("postgresql://u:p@localhost:5432/db")
    assert eng.dialect.driver == "psycopg2"


def test_schema_compiles_for_postgres_and_sqlite():
    # todas as tabelas geram DDL válido nos dois dialetos, sem conectar
    for dialect in (postgresql.dialect(), sqlite.dialect()):
        for table in Base.metadata.sorted_tables:
            ddl = str(CreateTable(table).compile(dialect=dialect))
            assert "CREATE TABLE" in ddl


def test_make_engine_postgres_has_pool_pre_ping():
    # não conecta; só valida a configuração do engine
    eng = make_engine("postgresql://u:p@localhost:5432/db")
    assert eng.dialect.name == "postgresql"
    assert eng.pool._pre_ping is True


def test_make_engine_sqlite_thread_safe():
    eng = make_engine("sqlite:///:memory:")
    assert eng.dialect.name == "sqlite"
