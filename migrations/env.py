# Alembic: миграции пишутся руками на SQL (op.execute), автогенерации нет
import os
from alembic import context
from sqlalchemy import create_engine
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env'))
url = 'postgresql+psycopg://{PGUSER}:{PGPASSWORD}@{PGHOST}:{PGPORT}/{PGDATABASE}'.format(**os.environ)


def run_migrations_offline():
    context.configure(url=url, literal_binds=True, version_table_schema='etl')
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    engine = create_engine(url)
    with engine.connect() as connection:
        connection.exec_driver_sql('create schema if not exists etl')
        connection.commit()
        context.configure(connection=connection, version_table_schema='etl', transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
