"""Сверка финансов в базе с независимыми источниками.
python scripts/check_finance.py  -> checks/finance_ДДММ.json и сводка в консоль

- Ozon: /v1/finance/balance за каждый закрытый месяц (другой метод API, считает сам Ozon): начислено всего,
  продажи, возвраты, комиссия — против core.fin_line;
- WB:   wb/raw/pnl_months.json — прежняя помесячная ПнЛ WB (wb/wb_pnl.py, другой код по тем же финотчётам):
  выручка, комиссия, «к перечислению» (без пересчёта ИУ, который там разнесён отдельно);
- ЯМ:   ym/raw/ym_pnl_months.json — прежняя ПнЛ ЯМ (ym/ym_pnl_months.py): платежи покупателей и их возвраты;
  плюс внутренняя проверка: услуги за месяц (по заказам + «вне заказов») = акт ЯМ за этот месяц.
Расхождение до 1 ₽ считается совпадением.
"""
import os, sys, json
from datetime import date, datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'etl'))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common import ROOT, connect  # noqa: E402
from api import http  # noqa: E402
import apikeys  # noqa: E402

sys.stdout.reconfigure(encoding='utf-8')
PROJ = os.path.dirname(ROOT)
res = {}
bad = 0


def cmp(name, a, b, tol=1.0):
    global bad
    ok = abs((a or 0) - (b or 0)) <= tol
    bad += not ok
    res[name] = {'источник': round(a or 0, 2), 'база': round(b or 0, 2), 'разница': round((b or 0) - (a or 0), 2)}
    print(f"{'✓' if ok else '≠'} {name}: источник {a or 0:,.0f}, база {b or 0:,.0f}, разница {(b or 0) - (a or 0):,.2f}".replace(',', ' '))


def month_sums(c, shop, articles=None, types=None, exclude_types=()):
    q = ["select month, sum(amount) from mart.v_fin_line where shop_id = %s"]
    p = [shop]
    if articles:
        q.append("and article = any(%s)"); p.append(articles)
    if types:
        q.append("and type_code = any(%s)"); p.append(types)
    if exclude_types:
        q.append("and type_code <> all(%s)"); p.append(list(exclude_types))
    return {m.month: float(v) for m, v in c.execute(' '.join(q) + ' group by 1', p)}


def v(x):
    return float(x['value'] if isinstance(x, dict) else x or 0)


last_month = (date.today().replace(day=1) - timedelta(days=1)).month
with connect() as c:
    # --- Ozon: баланс за месяц
    keys = apikeys.load()['ozon']
    for shop, short, key in c.execute("select shop_id, short_name, key_name from ref.shop where marketplace_code = 'ozon'"
                                      " order by 1").fetchall():
        s = keys[key]
        h = {'Client-Id': s['CLIENT_ID'], 'Api-Key': s['API_KEY']}
        allm = month_sums(c, shop)
        sales = month_sums(c, shop, types=['sale', 'sale_cancel'])
        rets = month_sums(c, shop, types=['return'])
        comm = month_sums(c, shop, types=['69'])
        for m in range(1, last_month + 1):
            a, b = date(2026, m, 1), (date(2026, m, 1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
            j = http('POST', 'https://api-seller.ozon.ru/v1/finance/balance', h, f'ozon {shop} balance',
                     json={'date_from': str(a), 'date_to': str(b)}).json()
            cf = j['cashflows']
            cmp(f'Ozon {short} {m:02d}: начислено всего', v(j['total']['accrued']), allm.get(m))
            cmp(f'Ozon {short} {m:02d}: продажи', v(cf['sales']['amount']), sales.get(m))
            cmp(f'Ozon {short} {m:02d}: возвраты', -abs(v(cf['returns']['amount'])), rets.get(m))
            cmp(f'Ozon {short} {m:02d}: комиссия', v(cf['sales']['fee']) + v(cf['returns']['fee']), comm.get(m))

    # --- WB: прежняя помесячная ПнЛ
    pnl = json.load(open(os.path.join(PROJ, 'wb', 'raw', 'pnl_months.json'), encoding='utf-8'))
    for pre, shop in (('belonog', 5), ('kut', 6), ('ooo', 7)):
        rev = month_sums(c, shop, types=['Продажа|выручка', 'Возврат|выручка'])
        com = month_sums(c, shop, types=['Продажа|комиссия', 'Возврат|комиссия'])
        cash = month_sums(c, shop, exclude_types=['Корректировка|программа сотрудничества'])
        for r in pnl[pre]:
            m = r['m']
            cmp(f'WB {pre} {m:02d}: выручка', r['F'] + r['G'], rev.get(m))
            cmp(f'WB {pre} {m:02d}: комиссия', -r['K'], com.get(m))
            cmp(f'WB {pre} {m:02d}: к перечислению', r['X'] + r['corr'], cash.get(m))

    # --- ЯМ: прежняя ПнЛ и акты
    ym = json.load(open(os.path.join(PROJ, 'ym', 'raw', 'ym_pnl_months.json'), encoding='utf-8'))
    pay = month_sums(c, 8, types=['Платёж покупателя'])
    ret = month_sums(c, 8, types=['Возврат платежа покупателя'])
    for r in ym:
        m = r['m']
        cmp(f'ЯМ {m:02d}: платежи покупателей', r['pay_nt'], pay.get(m))
        cmp(f'ЯМ {m:02d}: возвраты платежей', r['ret_nt'], ret.get(m))
    # услуги ЯМ (по заказам + «вне заказов») за месяц акта = сумме акта: проверка, что расчётная строка верна
    acts = dict(c.execute("""select date_trunc('month', to_date(left(r.payload->>'ACT_DATE', 10), 'DD.MM.YYYY'))::date,
                                    sum(l.amount) from core.fin_line l join raw.api_response r on r.response_id = l.source_response_id
                              where l.shop_id = 8 and l.type_code = 'Оплата услуг Маркета' group by 1""").fetchall())
    serv = dict(c.execute("""select date_trunc('month', op_date)::date, sum(amount) from core.fin_line where shop_id = 8
                              and (type_code like 'услуга:%%' or type_code = 'услуги вне заказов') group by 1""").fetchall())
    for m in sorted(k for k in acts if k.year == 2026):
        cmp(f'ЯМ {m:%m}: услуги = акт', float(acts[m]), float(serv.get(m) or 0))

out = os.path.join(ROOT, 'checks', f'finance_{datetime.now():%d%m}.json')
json.dump(res, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print(f'расхождений: {bad} ->', out)
