# каталоги всех 8 магазинов -> raw/*.json (только чтение)
import re, json, time, requests

KEYS = r"keys.txt"
log = lambda *a: print(time.strftime('%H:%M:%S'), *a, flush=True)

ozon, wb, ym = {}, {}, {}
for line in open(KEYS, encoding='utf-8'):
    if m := re.match(r'\s*(OZON_\d+)_(\w+)\s*=\s*(.+?)\s*$', line):
        ozon.setdefault(m[1], {})[m[2]] = m[3]
    elif m := re.match(r'\s*WB_(\S+?)\s*=\s*(\S+)\s*$', line):
        wb[m[1]] = m[2]
    elif m := re.match(r'\s*YM_(\S*?)_?\s*=\s*(\S+)\s*$', line):
        ym[m[1]] = m[2]


def save(name, d):
    json.dump(d, open(f'raw/{name}.json', 'w', encoding='utf-8'), ensure_ascii=False)
    log(name, len(d))


def req(m, url, headers, **kw):
    while True:
        r = requests.request(m, url, headers=headers, timeout=120, **kw)
        if r.status_code == 429:
            w = int(r.headers.get('X-Ratelimit-Retry') or 20); log('429, ждём', w); time.sleep(w + 1); continue
        r.raise_for_status()
        return r.json()


# --- Ozon
for key, s in sorted(ozon.items()):
    h = {'Client-Id': s['CLIENT_ID'], 'Api-Key': s['API_KEY']}
    ids = []
    for vis in ['ALL', 'ARCHIVED']:
        last = ''
        while True:
            d = req('POST', 'https://api-seller.ozon.ru/v3/product/list', h,
                    json={'filter': {'visibility': vis}, 'last_id': last, 'limit': 1000})['result']
            ids += [(i['product_id'], i.get('archived', vis == 'ARCHIVED')) for i in d['items']]
            last = d['last_id']
            if len(d['items']) < 1000: break
    ids = list(dict.fromkeys(ids))
    info = []
    for i in range(0, len(ids), 1000):
        d = req('POST', 'https://api-seller.ozon.ru/v3/product/info/list', h,
                json={'product_id': [str(p) for p, _ in ids[i:i + 1000]]})
        info += d['items']
    arch = {p: a for p, a in ids}
    for it in info:
        it['_archived'] = arch.get(it['id'])
    save(f"ozon_{s['CLIENT_ID']}", {'name': s['NAME'], 'client_id': s['CLIENT_ID'], 'items': info})

h = {'Client-Id': ozon['OZON_1']['CLIENT_ID'], 'Api-Key': ozon['OZON_1']['API_KEY']}
save('ozon_category_tree', req('POST', 'https://api-seller.ozon.ru/v1/description-category/tree', h, json={'language': 'DEFAULT'})['result'])

# --- WB: карточки + корзина
for name, tok in wb.items():
    h = {'Authorization': tok}
    out = {}
    for kind, url in [('cards', 'https://content-api.wildberries.ru/content/v2/get/cards/list'),
                      ('trash', 'https://content-api.wildberries.ru/content/v2/get/cards/trash')]:
        cards, cur = [], {'limit': 100}
        while True:
            d = req('POST', url, h, json={'settings': {'cursor': cur, 'filter': {'withPhoto': -1}}})
            cards += d['cards']
            c = d['cursor']
            if c['total'] < 100: break
            cur = {'limit': 100, 'updatedAt': c.get('updatedAt') or c.get('trashedAt'), 'nmID': c['nmID']}
            if kind == 'trash': cur = {'limit': 100, 'trashedAt': c.get('trashedAt'), 'nmID': c['nmID']}
            time.sleep(0.7)
        out[kind] = cards
    save(f'wb_{name}', out)

# --- Яндекс Маркет
for name, k in ym.items():
    h = {'Api-Key': k}
    biz = req('GET', 'https://api.partner.market.yandex.ru/v2/campaigns', h)['campaigns']
    bids = sorted({c['business']['id'] for c in biz})
    for b in bids:
        out, tok = [], None
        while True:
            q = '?limit=200' + (f'&page_token={tok}' if tok else '')
            d = req('POST', f'https://api.partner.market.yandex.ru/v2/businesses/{b}/offer-mappings{q}', h, json={})['result']
            out += d['offerMappings']
            tok = (d.get('paging') or {}).get('nextPageToken')
            if not tok: break
        arch, tok = [], None
        while True:
            q = '?limit=200' + (f'&page_token={tok}' if tok else '')
            d = req('POST', f'https://api.partner.market.yandex.ru/v2/businesses/{b}/offer-mappings{q}', h, json={'archived': True})['result']
            arch += d['offerMappings']
            tok = (d.get('paging') or {}).get('nextPageToken')
            if not tok: break
        save(f'ym_{b}', {'name': name, 'campaigns': [c for c in biz if c['business']['id'] == b], 'offers': out, 'archived': arch})
log('готово')
