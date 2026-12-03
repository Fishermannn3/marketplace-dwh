# роль только для чтения dwh_reader — для Power BI и просмотра в DBeaver без риска что-то испортить
# пароль генерируется один раз и дописывается в .env (READER_PASSWORD); запуск повторно ничего не ломает
import os, sys, secrets, string
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'etl'))
from common import ROOT, connect  # noqa: E402

env = os.path.join(ROOT, '.env')
pw = os.environ.get('READER_PASSWORD')
if not pw:
    pw = ''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(24))
    with open(env, 'a', encoding='ascii') as f:
        f.write(f'READER_USER=dwh_reader\nREADER_PASSWORD={pw}\n')

with connect(autocommit=True) as c:
    if not c.execute("select 1 from pg_roles where rolname = 'dwh_reader'").fetchone():
        c.execute(f"create role dwh_reader login password '{pw}'")
    else:
        c.execute(f"alter role dwh_reader password '{pw}'")
    c.execute("comment on role dwh_reader is 'Только чтение: Power BI, DBeaver'")
    c.execute("grant connect on database mpdwh to dwh_reader")
    for schema in ['ref', 'core', 'mart', 'etl']:
        c.execute(f"grant usage on schema {schema} to dwh_reader")
        c.execute(f"grant select on all tables in schema {schema} to dwh_reader")
        c.execute(f"alter default privileges in schema {schema} grant select on tables to dwh_reader")
print('роль dwh_reader готова, пароль в .env (READER_PASSWORD)')
