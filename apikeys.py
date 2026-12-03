# ключи API из файла на рабочем столе. Сами ключи в код, в git и в базу не попадают
import re

KEYS = r"keys.txt"


def load():
    """{'ozon': {'OZON_1': {'CLIENT_ID':…, 'API_KEY':…}}, 'wb': {'1': token}, 'ym': {'ИП А': token}}"""
    ozon, wb, ym = {}, {}, {}
    for line in open(KEYS, encoding='utf-8'):
        if m := re.match(r'\s*(OZON_\d+)_(\w+)\s*=\s*(.+?)\s*$', line):
            ozon.setdefault(m[1], {})[m[2]] = m[3]
        elif m := re.match(r'\s*WB_(\S+?)\s*=\s*(\S+)\s*$', line):
            wb[m[1]] = m[2]
        elif m := re.match(r'\s*YM_(\S*?)_?\s*=\s*(\S+)\s*$', line):
            ym[m[1]] = m[2]
    return {'ozon': ozon, 'wb': wb, 'ym': ym}
