# Ручные правки справочника номенклатуры: файл ведёт человек, сборщик (build_master.py) и загрузчик базы его учитывают.
#   «Добавить товары»  — товар, которого ещё нет на маркетплейсах (или нужен до появления карточек)
#   «Убрать товары»    — исключить товар из рабочего справочника (в базе остаётся с пометкой, история не теряется)
#   «Убрать карточки»  — исключить одну карточку магазина (тестовая, ошибочная, чужая)
# Пустой файл с подсказками создаётся сам при первой сборке.
import os
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.worksheet.datavalidation import DataValidation

FILE = os.environ.get('DWH_OVERRIDES', r'data/manual_overrides.xlsx')  # переменная — для тестов
GROUPS = ['Зеркала', 'Двери-купе', 'Пледы и покрывала', 'Вакуумные пакеты', 'Напольные покрытия', 'Матрасы',
          'Джут и верёвки', 'Микрофибра', 'Прочее']
SHOPS = ['Ozon 1', 'Ozon 2', 'Ozon 3', 'Ozon 4', 'WB 1', 'WB 2',
         'WB 3', 'ЯМ 1']
SHEETS = {
    'Добавить товары': (['Внутренний артикул', 'Группа', 'Линейка', 'Высота, см', 'Ширина, см', 'Цвет',
                         'Себестоимость с НДС, ₽', 'в т.ч. НДС, ₽', 'Работа, ₽', 'Комментарий', 'Кто и когда'],
                        [24, 20, 10, 10, 10, 8, 14, 12, 10, 40, 20]),
    'Убрать товары': (['Внутренний артикул', 'Причина', 'Кто и когда'], [28, 50, 20]),
    'Убрать карточки': (['Магазин', 'Артикул в магазине', 'Причина', 'Кто и когда'], [22, 30, 50, 20]),
}
HELP = [
    'Ручные правки справочника номенклатуры',
    '',
    'Новые артикулы с маркетплейсов попадают в справочник сами при каждой пересборке (python refresh_master.py).',
    'Этот файл — для того, что автоматически не решить. Заполняйте строки на листах, сохраняйте и пересобирайте справочник.',
    '',
    '«Добавить товары» — товар, которого нет ни на одной площадке (новинка, ещё не заведена) или который нужен заранее,',
    '    например чтобы вписать себестоимость. Внутренний артикул должен быть уникальным. Когда появятся карточки с таким',
    '    же артикулом, они привяжутся к этому товару сами, а строку здесь можно удалить.',
    '«Убрать товары» — товар больше не нужен в рабочем справочнике. Из листов «Товары» и «Карточки» он уйдёт',
    '    на лист «Убрано вручную»; в базе останется с пометкой «исключён», чтобы не потерять историю продаж.',
    '    Вернуть — удалить строку здесь и пересобрать.',
    '«Убрать карточки» — одна карточка магазина (тестовая, ошибочная). Товар при этом остаётся.',
    '',
    'Что применилось, а что нет (например, артикул не найден) — лист «Ручные правки — итог» в справочнике.',
]


def ensure_template(path=FILE):
    if os.path.exists(path):
        return False
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Как пользоваться'
    for line in HELP:
        ws.append([line])
    ws['A1'].font = Font(bold=True, size=13)
    ws.column_dimensions['A'].width = 120
    for name, (hdr, widths) in SHEETS.items():
        s = wb.create_sheet(name)
        s.append(hdr)
        for c in s[1]:
            c.font, c.fill = Font(bold=True, color='FFFFFF'), PatternFill('solid', fgColor='305496')
            c.alignment = Alignment(wrap_text=True, vertical='top')
        for i, w in enumerate(widths, 1):
            s.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
        s.freeze_panes = 'A2'
        if name == 'Добавить товары':
            dv = DataValidation(type='list', formula1='"' + ','.join(GROUPS) + '"', allow_blank=True)
            s.add_data_validation(dv)
            dv.add('B2:B1000')
        if name == 'Убрать карточки':
            dv = DataValidation(type='list', formula1='"' + ','.join(SHOPS) + '"', allow_blank=True)
            s.add_data_validation(dv)
            dv.add('A2:A1000')
    wb.save(path)
    return True


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(' ', '').replace(',', '.')) if v not in (None, '') else None
    except ValueError:
        return None


def load(path=FILE):
    """-> dict(add=[...], remove_products={код: причина}, remove_cards={(магазин, артикул): причина})"""
    ensure_template(path)
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    out = dict(add=[], remove_products={}, remove_cards={})

    def rows(name):
        if name not in wb.sheetnames:
            return []
        it = wb[name].iter_rows(min_row=2, values_only=True)
        return [[('' if v is None else v) for v in r] for r in it if r and any(v not in (None, '') for v in r)]

    for r in rows('Добавить товары'):
        r += [''] * (11 - len(r))
        if str(r[0]).strip():
            out['add'].append(dict(art=str(r[0]).strip(), group=str(r[1]).strip() or 'Прочее', fam=str(r[2]).strip() or None,
                                   h=_num(r[3]), w=_num(r[4]), color=str(r[5]).strip() or None, cost=_num(r[6]),
                                   vat=_num(r[7]), work=_num(r[8]), comment=str(r[9]).strip(), who=str(r[10]).strip()))
    for r in rows('Убрать товары'):
        if str(r[0]).strip():
            out['remove_products'][str(r[0]).strip()] = str(r[1] if len(r) > 1 else '').strip()
    for r in rows('Убрать карточки'):
        if len(r) > 1 and str(r[0]).strip() and str(r[1]).strip():
            out['remove_cards'][(str(r[0]).strip(), str(r[1]).strip())] = str(r[2] if len(r) > 2 else '').strip()
    return out
