"""Общее для сборщиков из API: журнал в консоль, запись в raw.api_response, HTTP с повторами, отметки etl.watermark."""
import json, time, hashlib, threading
from datetime import datetime, timedelta, timezone
import requests

MSK = timezone(timedelta(hours=3))
_lock = threading.Lock()


def log(*a):
    with _lock:
        print(time.strftime('%H:%M:%S'), *a, flush=True)


def save(conn, run_id, shop_id, source, request, records, fetched_at=None):
    """records: [(ключ, запись)]. Одинаковая запись второй раз не пишется (sha256 источника, магазина и JSON).
    Возвращает, сколько новых строк записано"""
    fetched_at = fetched_at or datetime.now(MSK)
    rows = []
    for key, rec in records:
        data = json.dumps(rec, ensure_ascii=False, sort_keys=True)
        sha = hashlib.sha256(f'{source}|{shop_id}|{data}'.encode()).hexdigest()
        rows.append((run_id, shop_id, source, fetched_at, request, sha, len(data.encode()), data, str(key)))
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            "insert into raw.api_response (load_run_id, shop_id, source, fetched_at, file_name, content_sha256,"
            " size_bytes, payload, record_key) values (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (content_sha256) do nothing", rows)
        n = cur.rowcount
    conn.commit()
    return n


def http(method, url, headers, name, ok=(200,), **kw):
    """запрос с повторами: 429 — ждём сколько скажет площадка (X-Ratelimit-Retry / Retry-After), 5xx и сеть — повтор.
    Коды из ok (кроме 200) возвращаются как есть — например 204 «данных нет» у WB"""
    for attempt in range(30):
        try:
            r = requests.request(method, url, headers=headers, timeout=900, **kw)
        except requests.RequestException as e:
            log(name, 'сеть:', type(e).__name__); time.sleep(10); continue
        if r.status_code == 429:
            w = int(r.headers.get('X-Ratelimit-Retry') or r.headers.get('Retry-After') or 5 + attempt * 2)
            log(name, f'429, ждём {w} с'); time.sleep(w + 1); continue
        if r.status_code >= 500:
            log(name, r.status_code, 'повтор'); time.sleep(5 + attempt * 2); continue
        if r.status_code in ok or r.ok:
            return r
        raise RuntimeError(f'{name} {r.status_code} {r.text[:300]}')
    raise RuntimeError(f'{name}: не удалось после 30 попыток')


def add(st, got, new):
    with _lock:
        st['rows_in'] += got
        st['rows_changed'] += new


def months(a, b):
    """(начало, конец) по календарным месяцам внутри [a, b]"""
    while a <= b:
        e = min((a.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1), b)
        yield a, e
        a = e + timedelta(days=1)


def get_wm(conn, job, shop_id, name):
    r = conn.execute("select value from etl.watermark where job = %s and shop_id = %s and name = %s",
                     (job, shop_id, name)).fetchone()
    return r and r[0]


def set_wm(conn, job, shop_id, name, value):
    conn.execute("insert into etl.watermark (job, shop_id, name, value) values (%s, %s, %s, %s)"
                 " on conflict (job, shop_id, name) do update set value = excluded.value, updated_at = now()",
                 (job, shop_id, name, value))
    conn.commit()
