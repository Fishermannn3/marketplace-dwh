# Ручные правки справочника от файла до базы: python -m pytest -m slow -v
# Сборка справочника идёт во временный файл с тестовым файлом правок; запись в базу — в транзакции с откатом,
# рабочий справочник, файл правок и база не меняются.
import os, sys, subprocess
import openpyxl
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'etl'))
sys.path.insert(0, ROOT)
from common import connect  # noqa: E402
from load_catalog_master import sync_master  # noqa: E402
import overrides  # noqa: E402

pytestmark = pytest.mark.slow
GS = max((os.path.join(ROOT, '..', 'ozon_profit', 'raw', f) for f in os.listdir(os.path.join(ROOT, '..', 'ozon_profit', 'raw'))
          if f.startswith('gs_combined_')), key=os.path.getmtime)


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp('ov')
    ovf, out = str(d / 'правки.xlsx'), str(d / 'справочник.xlsx')
    overrides.ensure_template(ovf)
    wb = openpyxl.load_workbook(ovf)
    wb['Добавить товары'].append(['TEST-NEW-1', 'Микрофибра', None, None, None, None, 300, 54, 0, 'тест', 'pytest'])
    wb['Добавить товары'].append(['DAN2', 'Микрофибра', None, None, None, None, 1, 0, 0, 'уже есть на МП', 'pytest'])
    wb['Убрать товары'].append(['DAN9', 'тест: убрать товар', 'pytest'])
    wb['Убрать товары'].append(['НЕТ-ТАКОГО', 'тест: нет в справочнике', 'pytest'])
    wb['Убрать карточки'].append(['Ozon 2', 'DAN1', 'тест: убрать карточку', 'pytest'])
    wb.save(ovf)
    r = subprocess.run([sys.executable, 'build_master.py', GS, out], cwd=ROOT, capture_output=True, text=True,
                       encoding='utf-8', env=dict(os.environ, DWH_OVERRIDES=ovf, PYTHONIOENCODING='utf-8'))
    assert r.returncode == 0, r.stderr[-2000:]
    return openpyxl.load_workbook(out, read_only=True, data_only=True)


def sheet(wb, name):
    it = wb[name].iter_rows(values_only=True)
    h = next(it)
    return [dict(zip(h, r)) for r in it]


def test_excel_result(built):
    tov = {r['Внутренний артикул (черновик)']: r for r in sheet(built, 'Товары')}
    assert tov['TEST-NEW-1']['Статус по всем МП'] == 'добавлен вручную, на МП нет'
    assert 'DAN9' not in tov
    cards = {(r['Магазин'], r['Артикул']) for r in sheet(built, 'Карточки')}
    assert ('Ozon 2', 'DAN1') not in cards and ('WB 1', 'DAN1-Б') in cards
    rem = sheet(built, 'Убрано вручную')
    assert any(r['Что'] == 'товар' and r['Внутренний артикул'] == 'DAN9' for r in rem)
    assert any(r['Что'] == 'карточка' and r['Артикул в магазине'] == 'DAN1' for r in rem)
    log = {r['Строка']: r['Результат'] for r in sheet(built, 'Ручные правки — итог')}
    assert log['TEST-NEW-1'] == 'добавлен'
    assert log['DAN2'].startswith('НЕ ДОБАВЛЕН') and log['НЕТ-ТАКОГО'].startswith('НЕ НАЙДЕНО')


def test_database_result(built):
    with connect() as conn:
        dan9_before = conn.execute("select product_id from core.product where internal_code = 'DAN9'").fetchone()[0]
        sync_master(conn, built, None, conn.execute('select now()').fetchone()[0])
        src, excl = conn.execute("select source, is_excluded from core.product where internal_code = 'TEST-NEW-1'").fetchone()
        assert (src, excl) == ('вручную', False)
        pid, excl, why = conn.execute("select product_id, is_excluded, exclude_reason from core.product where internal_code = 'DAN9'").fetchone()
        assert pid == dan9_before and excl and why == 'тест: убрать товар'  # тот же товар, история не потеряна
        linked = conn.execute("select count(*) from core.card where product_id = %s", (pid,)).fetchone()[0]
        assert linked > 0  # карточки убранного товара по-прежнему ведут на него
        excl, prod = conn.execute("""select c.is_excluded, c.product_id from core.card c join ref.shop s using (shop_id)
                                     where s.short_name = 'Ozon 2' and c.offer_id = 'DAN1'""").fetchone()
        assert excl and prod is None
        conn.rollback()
