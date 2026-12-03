"""Типы денежных операций площадок и их статьи ПнЛ: ref_data/fin_types.csv -> ref.fin_type.

python etl/load_fin_types.py

Файл правится руками (Excel, разделитель «;»): поменять статью — исправить колонку article и запустить скрипт.
Отчёты берут статью через ref.fin_type сразу, перезагружать строки не нужно. Типы, которых нет в файле,
но которые встретились в данных (загрузчик добавил их со статьёй «Не разнесено»), остаются — их видно в
mart.v_fin_quality; их надо дописать в файл.
"""
import os, sys, csv
from common import ROOT, connect, load_run

sys.stdout.reconfigure(encoding='utf-8')
FILE = os.path.join(ROOT, 'ref_data', 'fin_types.csv')


def main():
    rows = list(csv.DictReader(open(FILE, encoding='utf-8-sig'), delimiter=';'))
    with connect() as conn, load_run(conn, 'fin_types_load', {'file': FILE}) as st:
        arts = {a for a, in conn.execute("select article from ref.fin_article")}
        bad = [r for r in rows if r['article'] not in arts]
        if bad:
            raise ValueError(f'неизвестная статья в {FILE}: ' + ', '.join(f"{r['type_code']}={r['article']}" for r in bad[:10]))
        n = 0
        for r in rows:
            n += conn.execute(
                "insert into ref.fin_type (marketplace_code, type_code, name, article, note) values (%s, %s, %s, %s, %s)"
                " on conflict (marketplace_code, type_code) do update set name = excluded.name, article = excluded.article,"
                " note = excluded.note where (ref.fin_type.name, ref.fin_type.article, ref.fin_type.note)"
                " is distinct from (excluded.name, excluded.article, excluded.note)",
                (r['marketplace_code'], r['type_code'], r['name'], r['article'], r['note'] or None)).rowcount
        st['rows_in'], st['rows_changed'] = len(rows), n
        st['message'] = f'типов в файле {len(rows)}, изменено {n}'
        print(st['message'])


if __name__ == '__main__':
    main()
