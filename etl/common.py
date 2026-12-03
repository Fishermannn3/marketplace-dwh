# общие вещи для всех загрузчиков: подключение к базе и журнал запусков etl.load_run
import os
import json
from contextlib import contextmanager

import psycopg
from dotenv import load_dotenv

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(ROOT, '.env'))


def connect(**kw):
    """подключение под пользователем из .env (PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE)"""
    return psycopg.connect(**kw)


@contextmanager
def load_run(conn, job, params=None):
    """строка в etl.load_run: running -> ok / error; внутри доступен словарь stat для счётчиков"""
    run_id = conn.execute(
        "insert into etl.load_run (job, params) values (%s, %s) returning load_run_id",
        (job, json.dumps(params or {}, ensure_ascii=False))).fetchone()[0]
    conn.commit()
    stat = {'run_id': run_id, 'rows_in': 0, 'rows_changed': 0, 'message': ''}
    try:
        yield stat
        conn.commit()
        conn.execute("update etl.load_run set status = 'ok', finished_at = now(), rows_in = %s, rows_changed = %s,"
                     " message = %s where load_run_id = %s",
                     (stat['rows_in'], stat['rows_changed'], stat['message'] or None, run_id))
        conn.commit()
    except Exception as e:
        conn.rollback()
        conn.execute("update etl.load_run set status = 'error', finished_at = now(), message = %s where load_run_id = %s",
                     (f'{type(e).__name__}: {e}'[:2000], run_id))
        conn.commit()
        raise
