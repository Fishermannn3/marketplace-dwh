# разбор артикула/названия в признаки товара
import re

COLORS = [('BLACK', 'BL'), ('VENGE', 'VENGE'), ('VENG', 'VENGE'), ('KOR', 'KOR'), ('КОР', 'KOR'), ('KOP', 'KOR'),
          ('DUB', 'DUB'), ('ДУБ', 'DUB'), ('BL', 'BL'), ('WT', 'WT'), ('GL', 'GL'), ('SL', 'SL'), ('SH', 'SH')]
NAME_COLORS = [('черн', 'BL'), ('бел', 'WT'), ('золот', 'GL'), ('серебр', 'SL'), ('шампан', 'SH'),
               ('венге', 'VENGE'), ('дуб', 'DUB'), ('коричн', 'KOR'), ('орех', 'KOR')]
SUFFIX = r'(?:Б|ТД|TD|SH2|TAL|AM|R|D1|OLD|BRANDB|АРХИВ|архив|IPB|I|V|2|STOCK)'


def group(r):
    """укрупнённая группа товара по категории и названию"""
    t = (r['name'] + ' ' + r['category']).lower()
    c = r['code']
    if c.startswith(('ДВ', 'DK/')) or 'двер' in t or 'перегородк' in t:
        return 'Двери-купе'
    if 'микрофибр' in t:  # раньше зеркал: в названиях наборов есть «салфетка для стекол и зеркал»
        return 'Микрофибра'
    if 'зеркал' in t:
        return 'Зеркала'
    for k, g in [('плед', 'Пледы и покрывала'), ('покрывал', 'Пледы и покрывала'), ('вакуум', 'Вакуумные пакеты'),
                 ('вакууматор', 'Вакуумные пакеты'), ('ламинат', 'Напольные покрытия'), ('виниловые пол', 'Напольные покрытия'),
                 ('напольные покр', 'Напольные покрытия'), ('кварц', 'Напольные покрытия'), ('стенов', 'Напольные покрытия'),
                 ('матрас', 'Матрасы'), ('канат', 'Джут и верёвки'), ('шпагат', 'Джут и верёвки'), ('верев', 'Джут и верёвки'),
                 ('такелаж', 'Джут и верёвки'), ('рукодел', 'Джут и верёвки'), ('джут', 'Джут и верёвки'),
                 ('микрофибр', 'Микрофибра'), ('салфетки для авто', 'Микрофибра')]:
        if k in t:
            return g
    return 'Прочее'


def _num(s):
    return float(s.replace(',', '.'))


def _cm(a, b):
    """пара чисел -> (H, W) в см, H >= W; мм переводим"""
    if a > 300 or b > 300:
        a, b = a / 10, b / 10
    h, w = max(a, b), min(a, b)
    return round(h * 2) / 2, round(w * 2) / 2


def size_from_code(code):
    c = re.sub(r'\s\d{8,}', '', code)  # хвосты « 720444361» — это SKU, не размер
    m = re.search(r'(\d{2,4}(?:[.,]\d)?)\s*[xX×хХ*\\/]\s*(\d{2,4}(?:[.,]\d)?)', c)
    if m:
        return _cm(_num(m[1]), _num(m[2])), 'точно'
    m = re.search(r'\d{4,8}', c)
    if not m:
        return None, ''
    d = m[0]
    if len(d) == 4:
        return _cm(int(d[:2]), int(d[2:])), 'точно'
    if len(d) == 5:
        if int(d[:3]) <= 220:
            return _cm(int(d[:3]), int(d[3:])), 'точно'
        a, b = int(d[:2]), int(d[2:])  # 70170 = 70x170, 60435 = 60x43.5
        return _cm(a, b / 10 if b > 300 else b), 'точно'
    if len(d) == 6:
        return _cm(int(d[:3]), int(d[3:])), 'точно'
    if len(d) == 7:
        return _cm(int(d[:4]), int(d[4:])), 'точно'
    return _cm(int(d[:4]), int(d[4:])), 'точно'


def size_from_name(name):
    m = re.search(r'(\d{2,4}(?:[.,]\d)?)\s*[xX×хХ*]\s*(\d{2,4}(?:[.,]\d)?)\s*(см|мм)?', name)
    if not m:
        return None
    a, b = _num(m[1]), _num(m[2])
    if m[3] == 'мм':
        a, b = a / 10, b / 10
    return _cm(a, b)


def colors(code, name):
    u = code.upper()
    found = []
    for tok, col in COLORS:
        for m in re.finditer(tok, u):
            if not any(s <= m.start() < e for s, e, _ in found):
                found.append((m.start(), m.end(), col))
    found.sort()
    cols = [c for _, _, c in found]
    if cols:
        return cols
    n = name.lower()
    return [c for k, c in NAME_COLORS if k in n][:1]


def mirror_family(code, name):
    u = code.upper()
    n = name.lower()
    floor = bool(re.search(r'NASXNAP|NAP|НАП', u)) or 'напольн' in n.split(',')[0][:40]
    # KSL80-DL-80x80 / IKSLbr80DL — круглые с подсветкой; KrBus36 = JUTx-KR-36x36 (переименование ЯМ 27.10)
    if re.match(r'^K[A-Z]*\d+-DL-', u) or re.match(r'^V*[IV]K[A-Z]*\d+DL$', u):
        return 'LED-KR'
    if re.match(r'^И?KRACR', u):  # акриловые круглые — своя линейка, не LED-KR
        return 'KR-ACR'
    if u.startswith('KRBUSOV'):
        return 'JUT-OV'
    if u.startswith('KRBUS'):
        return 'JUT-KR'
    # отдельные товары (решение пользователя 29.10): импортные IP/VP…br…DL и напольные SPR…-NAP — своя себестоимость
    if re.match(r'^[IV]P[A-Z]+BR\d+DL$', u):
        return 'LED-FR-IMP'
    if u.startswith('SPR') and 'NAP' in u:
        return 'LED-NAP-SPR'
    if 'LED' in u or ('подсвет' in n and not u.startswith('NAS')):
        if 'PLAS' in u:
            return 'LED-PLAS'
        if re.search(r'-KR-|FL-LED|^[VI][KO]|^I[KO]|^VO|^IO', u) or 'кругл' in n or 'овал' in n:
            return 'LED-KR'
        if floor:
            return 'LED-NAP'
        if 'KN' in u:
            return 'LED-KN'
        return 'LED-FR'
    if 'PLAS' in u:
        return 'PLAS'
    # «-TAL» — тонкий алюминий, на ЯМ переименован в NAS-TN-…; VK…-TAL = вариант -V
    if re.search(r'-?TAL$', u) or u.startswith('NAS-TN-'):
        return 'NAS-TN'
    # импортные круглые (лист «ИМПОРТ»): KBL60-KR-…, старые IK/VK…br60 — не то же, что наши KR-… («Круги наше про-во»)
    if re.match(r'^V?[IV]K(BL|WT|GL|SL|SH|DUB)BR\d', u) or re.match(r'^K[A-Z]+\d+-KR-', u):
        return 'KR-IMP'
    if u.startswith('JUT'):
        return 'JUT-' + ('KR' if '-KR-' in u else 'OV' if '-OV-' in u else 'NAS')
    if re.search(r'(^|-)K[A-Z]*\d*-KR-|^KR-', u):
        return 'KR'
    if re.search(r'-FR-', u):
        return 'NAS-FR'
    if re.match(r'^ETNO|^[FT]/', u):
        return 'ETNO' if u.startswith('ETNO') else 'FT-' + u[0]
    if re.match(r'^L\d{4}', u):
        return 'L' + re.match(r'^L(\d{4})', u)[1]
    if re.match(r'^KR[A-Z]', u) or re.match(r'^ИKR', u):
        return 'KR-' + re.match(r'^И?KR([A-Z]+)', u)[1]
    # линейки со «своим» хвостом после цифр: DK, K/К, NC, T/Т, NAК, ZY, DL, OD
    m = re.search(r'\d{4,8}(NAК|NAK|DK|NC|ZY|DL|FL|OD|K|К|T|Т)(?![A-ZА-Я])', u)
    if m:
        t = {'К': 'K', 'Т': 'T', 'NAК': 'NAK'}.get(m[1], m[1])
        # K/NC/DK/T/NAK — старые артикулы тех же алюминиевых NAS/NAP (подтверждено штрихкодами ЯМ «OZN<SKU>»)
        if t in ('K', 'NC', 'DK', 'T', 'NAK'):
            return 'NAP' if floor or t == 'NAK' else 'NAS'
        return ('NAP-' if floor else '') + t
    if floor:
        return 'NAP'
    if re.match(r'^NAS-TN-', u):
        return 'NAS-TN'
    # K17070BL — старый артикул того же настенного NAS-170x70-BL-I
    if re.match(r'^NAS-\d', u) or re.match(r'^\d', u) or re.match(r'^K\d{4,5}[A-ZА-Я]', u) \
            or re.match(r'^(BL|WT|GL|SL|SH|DUB|KOR|КОР|VENGE|VENG)\d{4,5}(-|$|\s)', u):
        return 'NAS'
    # прочие линейки — по буквенному началу артикула (VK, TD, IK, SPR, COUNTRY, BAM…)
    m = re.match(r'^[A-Za-zА-Яа-я]+', code)
    if m:
        t = re.sub(r'(BL|WT|GL|SL|SH|DUB|KOR|VENGE|VENG|BR|BG|GR)+$', '', m[0].upper()) or m[0].upper()
        return 'MIR-' + t
    return None


def wall_iv(code, name, fam):
    """I (интерьерное) / V (для ванной) — отдельные товары, только у настенных; у напольных нет"""
    if not fam or 'NAP' in fam:
        return '', ''
    u = code.upper()
    m = re.search(r'-(I|V)(?=$|[-\s])', u) or re.match(r'^V?([IV])[KOP]', u)  # NAS-…-BL-V; VK…, IKWT70, VOBLbr90FL
    if m:
        return m[1], ''
    n = name.lower()
    return ('V' if 'ванн' in n or 'влагостойк' in n else 'I'), 'I/V по названию'


def parse(r):
    """-> dict(group, family, h, w, color, iv, size_src, conf, note)"""
    g = group(r)
    out = dict(group=g, family=None, h=None, w=None, color='', iv='', conf='', note='')
    if g != 'Зеркала':
        return out
    code, name = r['code'], r['name']
    fam = mirror_family(code, name)
    sz, conf = size_from_code(code)
    round_ = fam and re.search(r'KR|JUT|MIR-(IK|VK|VVK|IO|VO)', fam) or 'кругл' in name.lower()
    if sz is None and round_:
        m = re.search(r'(?<!\d)([1-9]\d{1,2})(?!\d)', re.sub(r'\s\d{8,}', '', code))
        if m and int(m[1]) >= 20:
            sz, conf = (float(m[1]), float(m[1])), 'точно'
    nm = size_from_name(name)
    if sz is None and nm:
        sz, conf = nm, 'из названия'
    elif sz and nm and (abs(sz[0] - nm[0]) > 2 or abs(sz[1] - nm[1]) > 2) and fam not in ('KR', 'LED-KR'):
        out['note'] = f'размер в артикуле {sz[0]:g}x{sz[1]:g}, в названии {nm[0]:g}x{nm[1]:g}'
        conf = 'проверить'
    cols = colors(code, name)
    # у LED два цвета (рама x ?), но KBL80-…-BL-I даёт BL дважды — одинаковые схлопываем
    # у LED и двухцветных T/F (T/WTGL, T/WTSL) значимы оба цвета
    col = 'x'.join(dict.fromkeys(cols[:2])) if fam and fam.startswith(('LED', 'FT-')) else (cols[0] if cols else '')
    iv, why = wall_iv(code, name, fam)
    out.update(family=fam, color=col, iv=iv, conf=conf)
    if why:
        out['note'] = (out['note'] + '; ' if out['note'] else '') + why
    if sz:
        out['h'], out['w'] = sz
    if fam is None:
        out['conf'] = 'не разобран'
    elif not sz or not col:
        out['conf'] = 'проверить'
        out['note'] = (out['note'] + '; ' if out['note'] else '') + ('нет размера' if not sz else 'нет цвета')
    return out


def norm_code(code):
    """артикул без служебных хвостов маркетплейсов — для сопоставления «как есть»"""
    c = re.sub(r'\s\d{8,}', '', code.strip())
    for _ in range(4):
        c2 = re.sub(r'[-\s]?(Б|ТД|TD|SH2|AM|R|D1|OLD|BRANDB|АРХИВ|архив|IPB)$', '', c)
        if c2 == c:
            break
        c = c2
    return c.upper().replace(' ', '')
