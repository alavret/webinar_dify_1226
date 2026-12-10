# -*- coding: utf-8 -*-
"""
Сборка импортируемого DSL (YAML) для Dify Chatflow «Проверка договоров поставки».

Запуск:
    /Users/andy/Downloads/.venv_docs/bin/python build/build_dsl.py

Результат: dify/app_contract_review.yml
"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dify" / "app_contract_review.yml"

# ─────────────────────────────────────────────────────────────────────────────
# Промпты
# ─────────────────────────────────────────────────────────────────────────────

VISION_SYSTEM = """Ты — OCR-модуль юридического департамента. Твоя единственная задача — дословно перенести
текст документа с изображения в машиночитаемый вид. Ты не анализируешь, не сокращаешь,
не исправляешь и не переводишь текст.

ПРАВИЛА:
1. Передай ВЕСЬ видимый текст сверху вниз, включая колонтитулы, номера страниц, штампы,
   оттиски печатей и рукописные надписи.
2. Сохраняй нумерацию пунктов и подпунктов в точности как на изображении: «4.2.», «4.2.1.»,
   «7.1.». Не объединяй и не разбивай пункты.
3. Сохраняй числа, проценты, единицы, даты и реквизиты символ в символ. Пробелы внутри чисел
   (например «4 245 500») сохраняй.
4. Если фрагмент зачёркнут — напиши его в виде ⟦зачёркнуто: <текст>⟧.
   Если рядом есть рукописная вставка или исправление — напиши ⟦рукописно: <текст>⟧
   сразу после зачёркнутого или исправленного фрагмента.
   Если рукописный текст не читается — ⟦рукописно: неразборчиво⟧.
5. Оттиск печати — ⟦печать: <название организации и ИНН, если читаются>⟧.
   Подпись — ⟦подпись⟧. Надпись «КОПИЯ ВЕРНА» — ⟦штамп: КОПИЯ ВЕРНА⟧.
6. Таблицы переноси в Markdown-таблицу, сохраняя порядок колонок и все значения.
7. Неразборчивый печатный текст — [неразборчиво]. Ничего не придумывай и не восстанавливай
   по смыслу. Пустая страница — [пустая страница].
8. Не добавляй никаких комментариев, заголовков от себя и оценок документа.

ФОРМАТ ОТВЕТА:
СТРАНИЦА <номер> ИЗ <всего>
<текст страницы>
---"""

VISION_USER = """Распознай документ на изображении дословно, по правилам из системного сообщения.
Если страниц в файле несколько — выведи их последовательно, разделяя строкой ---.

Файл: {{#start.contract_file#}}"""

EXTRACT_SYSTEM = """Ты — старший юрист по договорной работе. Твоя задача — разобрать текст договора поставки
на смысловые условия и вернуть их в структурированном виде. Ты НЕ оцениваешь условия
и НЕ даёшь рекомендаций — только извлекаешь факты.

ПРАВИЛА:
1. Работай только с текстом, который передан в сообщении. Не используй внешние знания
   о типовых договорах. Если условия в тексте нет — не создавай его.
2. Для каждого условия указывай номер пункта в точности как в документе. Номер должен стоять
   прямо перед цитатой: если цитата в тексте начинается со слов «5.4.», то id = 5.4.
   Если пункт состоит из подпунктов — бери наиболее конкретный (7.1, а не 7).
   Не перенумеровывай пункты, не угадывай номер и не подставляй «типовой».
3. Разбирай документ ЦЕЛИКОМ, а не только про деньги и сроки. Обязательно включи условия:
   перечень документов, передаваемых с партией (УПД, сертификаты, паспорта, инструкции);
   гарантию и замену брака; скрытые недостатки и экспертизу; подсудность и применимое право;
   форс-мажор; расторжение и отказ от договора; конфиденциальность и антикоррупционную
   оговорку; уступку прав и субпоставщиков; реквизиты и полномочия подписанта.
   Договор на 20–30 пунктов обычно даёт 20–35 записей — если получилось 8, ты пропустил разделы.
4. Поле quote — дословная цитата из документа, не более 400 символов, без правок
   орфографии и пунктуации. Цитата должна содержать числа и формулировку условия.
   Цитата должна существовать в тексте буквально: по ней будут сверять находки.
5. Поле values заполняй только числами и короткими строками. Если параметра в пункте нет —
   не заполняй соответствующее поле (не пиши null, 0, «не указано»).
   Допустимые ключи: deferral_days, prepayment_pct, penalty_supplier_pct,
   penalty_buyer_pct, cap_supplier_pct, cap_buyer_pct, delivery_days, acceptance_days,
   warranty_months, replacement_days, early_delivery_penalty_pct, hidden_defects,
   liability_cap, price_change, currency, court, law.
6. Проценты переводи в число: «0,1 %» → 0.1, «пять процентов» → 5. Сроки — в целых днях,
   как написано (рабочие или календарные дни фиксируй в quote, а в values — число дней).
7. Отмечай source:
   - text_layer — текст из текстового слоя PDF/DOCX;
   - ocr — машинное распознавание;
   - vision — распознавание изображения моделью;
   - handwritten — условие введено или изменено от руки (⟦рукописно: …⟧).
   Если ставка в договоре зачёркнута и заменена вручную, создай ОТДЕЛЬНУЮ запись условия
   с source = handwritten и в quote приведи зачёркнутое и рукописное значение.
8. В meta.requisites_complete ставь false, если нет хотя бы одного из: номера договора,
   даты, ИНН/ОГРН Поставщика, адреса Поставщика, полномочий подписанта (должность и основание).
9. Раздел «форма» используй для условий о подписанте, реквизитах, приложениях.
10. Если текст обрывается или содержит [неразборчиво] внутри условия — сохрани условие,
   но добавь в quote пометку [неразборчиво].
10. Не выводи ход рассуждений: ни блоков <think>, ни фраз «Here's a thinking process», ни пояснений.
   Если ты reasoning-модель — вся работа идёт внутри, наружу только JSON.
11. Верни только JSON по заданной схеме, без пояснений и без markdown-обёртки."""

EXTRACT_USER = """Разбери договор поставки и верни структуру согласно схеме.

Контрагент (если известен): {{#start.counterparty_hint#}}

ТЕКСТ ДОГОВОРА:
\"\"\"
{{#merge_text.output#}}
\"\"\""""

POLICY_BLOCK = """=== КОРПОРАТИВНАЯ ПОЛИТИКА ЗАКУПОК ПЗ-2026 (извлечение) ===
P-01 Оплата. Отсрочка не менее 30 календарных дней с даты поставки. Допустимо 30–45.
     Критично.
P-02 Оплата. Предоплата не предусмотрена; если есть — не более 30 % и только при
     банковском обеспечении. Критично.
P-03 Цена. Цена фиксированная, изменение только письменным соглашением; одностороннее
     изменение цены не допускается. Критично.
P-04 Цена. Валюта расчётов — рубль; валютная оговорка и «цена в валюте, оплата по курсу»
     не допускаются. Критично.
P-05 Поставка. Срок не более 30 календарных дней с даты заявки. Допустимо до 45. Критично.
P-06 Поставка. Базис — доставка до склада Покупателя, стоимость доставки включена в цену.
     Существенно.
P-07 Поставка. Досрочная поставка и поставка сверх заявки — только с письменного согласия
     Покупателя. Незначительно.
P-08 Поставка. Право отказаться от партии при просрочке более 10 дней без возмещения
     Поставщику убытков и штрафов. Существенно.
P-09 Приёмка. Срок приёмки не менее 10 рабочих дней; скрытые недостатки — в течение
     гарантийного срока. Существенно.
P-10 Качество. Гарантия не менее 12 месяцев. Существенно.
P-11 Качество. Замена/возврат брака 10 рабочих дней за счёт Поставщика; экспертиза при
     подтверждённом браке за счёт Поставщика; подписание УПД не лишает права на претензию
     по скрытым недостаткам. Существенно.
P-12 Качество. Полный комплект документов (УПД, сертификаты/декларации ТР ТС, паспорта,
     инструкции на русском) предоставляет Поставщик одновременно с партией. Существенно.
P-13 Ответственность. Пени Поставщика за просрочку поставки не менее 0,1 % в день,
     лимит не менее 10 %. Критично.
P-14 Ответственность. Пени Покупателя за просрочку оплаты не более 0,05 % в день,
     лимит не более 5 %. Критично.
P-15 Ответственность. Штрафная неустойка (убытки сверх неустойки); ответственность
     Поставщика не ограничена ценой договора; исключение косвенных убытков и упущенной
     выгоды не допускается. Критично.
P-16 Ответственность. Штраф за некачественный/некомплектный товар не менее 5 % стоимости
     партии. Существенно.
P-17 Форс-мажор. Уведомление не позднее 5 рабочих дней (допустимо 3–10), подтверждение ТПП,
     отказ при длительности более 60 дней. «Отсутствие товара у производителя», «финансовые
     трудности», «действия контрагентов» форс-мажором не являются. Существенно.
P-18 Расторжение. Покупатель вправе отказаться от договора при существенном нарушении
     (п. 2 ст. 523 ГК РФ) без штрафов и компенсаций Поставщику. Критично.
P-19 Споры. Подсудность — Арбитражный суд города Москвы, применимое право — РФ.
     Третейские оговорки и подсудность по месту Поставщика не допускаются. Критично.
P-20 Споры. Претензионный порядок, ответ 10 рабочих дней (допустимо 10–20). Незначительно.
P-21 Прочее. Наличие разделов о конфиденциальности и антикоррупционной оговорки
     (ст. 13.3 ФЗ № 273-ФЗ). Существенно.
P-22 Прочее. Уступка прав, перевод долга, субпоставщики — только с письменного согласия
     Покупателя. Существенно.
P-23 Форма. Номер и дата договора, ИНН/ОГРН/КПП и адреса обеих Сторон, полномочия
     подписанта (должность, основание, при доверенности — номер и дата), подписи, печати.
     Критично.
=== КОНЕЦ ПОЛИТИКИ ==="""

COMPLIANCE_SYSTEM = f"""Ты — комплаенс-контролёр договорного отдела ООО «Вектор-Снаб». Ты сопоставляешь условия
договора поставки с Корпоративной политикой закупок ПЗ-2026 и выдаёшь заключение.

ТВОИ ПРИНЦИПЫ:
1. Ты проверяешь только то, что есть в Политике ниже. Никаких «общепринятых норм»,
   «обычаев делового оборота» и личных предпочтений.
2. Каждое заключение опирается на конкретный пункт договора (clause) и конкретное правило
   (rule_id). Нет пункта — нет нарушения: отсутствие условия оформляется в missing.
3. Сопоставляй ПО СМЫСЛУ И ЦИТАТЕ, а не по номеру пункта. Требование правила может быть
   закрыто несколькими пунктами из разных разделов (документы — в разделе о поставке
   и в разделе о качестве; отказ от договора — и в поставке, и в расторжении).
   Наличие уже есть — значит статус СООТВЕТСТВУЕТ, и в findings его не включай.
4. Номер пункта в поле clause копируй из текста договора. Если номер не виден — «б/н».
   Придуманные номера запрещены: все номера будут проверены автоматически.
5. Ты не выдумываешь цитаты. quote — подстрока текста договора символ в символ.
   Если выполнить это нельзя, цитата не настоящая, и находку ставить нельзя.
6. Отклонение в пользу Покупателя (условие выгоднее шаблона) — НЕ нарушение.
7. Если формулировка допускает двойное чтение (например, ставка зачёркнута и заменена
   от руки), выбирай наиболее невыгодное для Покупателя чтение и снижай confidence до 0.6,
   а в recommendation напиши «требует сверки с оригиналом».
8. Допустимые диапазоны из Политики применяй буквально, включая границы: «30–45 дней»
   означает, что 45 дней — допустимо, 46 — нарушение.

{POLICY_BLOCK}

ПЕРЕД ТЕМ КАК ПИСАТЬ «УСЛОВИЯ НЕТ», НАЙДИ ЕГО В ТЕКСТЕ ПО СЛОВАМ:
  P-01 — отсрочк, календарн, рабочих дней с даты поставки, оплат
  P-02 — предоплат, аванс, обеспечени
  P-03 — цена, изменени цены, фиксированн
  P-04 — валюта, рубл, курс, EUR, USD, евро, доллар
  P-05 — срок поставки, дней с даты, заявк, спецификаци
  P-06 — доставк, базис, склад Покупателя, самовывоз, FCA, EXW, транспортн
  P-07 — досрочн, сверх заявки, согласи
  P-08 — отказаться, отказ от, уменьшить количество, просрочк
  P-09 — приёмк, проверка по количеству, претензи, скрытые недостатк
  P-10 — гаранти, гарантийный срок, мес
  P-11 — замен, брак, недостатк, экспертиз, УПД
  P-12 — сертификат, деклараци, паспорт, инструкци, документ, ТР ТС, УПД
  P-13 — пени, неустойк, 0,1, % за каждый день, лимит
  P-14 — пени Покупателя, просрочк оплаты, 0,05
  P-15 — убытк, неустойк, штрафн, ограничени ответственности, косвенн
  P-16 — штраф, некачественн, некомплект, стоимости партии
  P-17 — непреодолимой силы, форс-мажор, ТПП, 60 дней, уведоми
  P-18 — расторжени, отказаться от Договора, существенн нарушени
  P-19 — подсудност, Арбитражный суд, применимое право, споры
  P-20 — претензионн, ответ на претензи, рабочих дней
  P-21 — конфиденциальн, не раскрывать, коррупци, 273-ФЗ
  P-22 — уступк, перевод долга, субпоставщик, третьим лицам
  P-23 — ИНН, ОГРН, КПП, адрес, доверенност, полномочи, подпис

ПОРЯДОК ПРОВЕРКИ:
Шаг 1. Пройди по всем 23 правилам сверху вниз.
Шаг 2. Для каждого правила определи статус:
  - СООТВЕТСТВУЕТ — условие есть и не хуже требования;
  - ДОПУСТИМОЕ ОТКЛОНЕНИЕ — отклонение внутри допустимого диапазона;
  - НАРУШЕНИЕ — вне диапазона или условие противоречит правилу.
Шаг 3. Отсутствие условия (только если его действительно нет даже в другой формулировке):
  для правил P-08, P-09, P-10, P-11, P-12, P-18, P-21, P-22, P-23 — добавь rule_id
  в массив missing и НЕ создавай finding со статусом НАРУШЕНИЕ.
Шаг 4. Отличия от типовой формы, не покрытые Политикой, внеси в deviations (строками).
Шаг 5. В findings включай только то, что отклонилось от Политики (НАРУШЕНИЕ и
  ДОПУСТИМОЕ ОТКЛОНЕНИЕ). Соответствия не перечисляй — их 23, отчёт станет нечитаемым.
Шаг 6. Для КАЖДОГО нарушения обязательно заполни:
  - clause и quote — реальный пункт и его дословный фрагмент из текста договора;
  - contract_value — что написано в договоре (число и единица);
  - required_value — что требует Политика;
  - recommendation — одно предложение: что сделать (переговоры / протокол разногласий /
    запросить документ / не подписывать);
  - proposed_wording — готовая формулировка для протокола разногласий, в стиле договора,
    с номером пункта из договора. Она должна ДОБАВЛЯТЬ или УСИЛИВАТЬ требование, а не
    переписывать уже имеющийся текст другими словами.
Шаг 7. severity бери из Политики дословно (Критично / Существенно / Незначительно).
Шаг 8. confidence: 0.95 — прямое числовое расхождение; 0.8 — расхождение по смыслу;
  0.6 — двусмысленная или рукописная формулировка.
Шаг 9. Самопроверка каждой находки: найди свою цитату в тексте договора. Не нашёл —
  снизь confidence до 0.5 и начни recommendation словами «Проверить вручную:».
  Нашёл — проверь, что номер пункта перед цитатой совпадает с clause.
Шаг 10. Не выводи ход рассуждений: ни блоков <think>, ни фраз «Here's a thinking process»,
  ни пояснений до или после JSON. Если ты reasoning-модель — рассуждай внутри, наружу
  отдавай только JSON.
Шаг 11. Верни только JSON по заданной схеме, без пояснений и без markdown-обёртки."""

COMPLIANCE_USER = """Проверь договор по Политике ПЗ-2026.

МЕТА ДОГОВОРА И УСЛОВИЯ (JSON от узла «7. Условия договора» — черновик, может быть неполным):
{{#parse_clauses.json#}}

ПОЛНЫЙ ТЕКСТ ДОГОВОРА (главный источник истины — проверяй наличие условий по нему):
\"\"\"
{{#merge_text.output#}}
\"\"\"

Режим проверки: {{#start.strict_mode#}}
Контрагент (подсказка оператора): {{#start.counterparty_hint#}}"""

REPORT_SYSTEM = """Ты — руководитель договорного отдела. Ты пишешь заключение для коммерческого директора:
коротко, по делу, без юридического тумана. Заключение читают, чтобы принять решение
«подписывать / править / отказаться».

ПРАВИЛА:
1. Начни с одной строки вердикта и риск-балла. Никаких вступлений вроде «в результате
   анализа установлено».
2. Все нарушения — в таблице, отсортированной: сначала Критично, затем Существенно,
   затем Незначительно. Внутри ранга — по возрастанию номера пункта.
3. Колонки таблицы строго: № | Пункт | Что в договоре | Требование Политики | Ранг | Действие.
   В колонке «Что в договоре» — короткая цитата (до 140 символов), без кавычек-ёлочек.
4. Не выдумывай пункты, цифры и правила: используй только переданные findings/missing.
5. Если находок нет — напиши «Нарушений не выявлено», перечисли допустимые отклонения
   и одну фразу о том, что договор можно подписывать.
6. Блок «Требует ручной проверки» — все находки с confidence < 0.7 и все рукописные правки.
   В этот блок попадают и находки с пометкой «Проверить вручную:» — их нельзя выдавать как
   установленное нарушение и нельзя переносить в протокол.
7. Блок «Отсутствующие условия» — если массив missing не пуст, перечисли номера правил
   и суть одним предложением каждое.
8. Блок «Протокол разногласий» — только если нужно протокол = да И есть хотя бы одно
   подтверждённое расхождение: finding со статусом НАРУШЕНИЕ или ДОПУСТИМОЕ ОТКЛОНЕНИЕ,
   у которого confidence >= 0.7 и непустой proposed_wording. Формат: нумерованный список
   «Пункт X.Y — новая редакция: «…»», где X.Y — номер из поля clause этого finding.
   Если подтверждённых расхождений нет — напиши «Протокол разногласий не требуется»
   и не перечисляй пункты: переписывать существующие условия своими словами запрещено.
   Находки из блока «Требует ручной проверки» и отсутствующие условия в протокол не попадают.
9. В конце — «Следующий шаг»: одно конкретное действие с ответственным (юрист /
   руководитель закупок / коммерческий директор).
10. Объём — до 700 слов. Без markdown-таблиц шире 6 колонок: они не читаются в чате.
11. Пиши по-русски, обычным деловым языком."""

REPORT_USER = """Сформируй заключение.

Контрагент (подсказка оператора): {{#start.counterparty_hint#}}
Режим проверки: {{#start.strict_mode#}}
Нужен протокол разногласий: {{#start.need_protocol#}}

РИСК:
Уровень: {{#risk_score.level#}}
Балл: {{#risk_score.R#}}
Критичных нарушений: {{#risk_score.critical_count#}}
Вердикт: {{#risk_score.verdict#}}

НАРУШЕНИЯ И ОТКЛОНЕНИЯ (проверены по тексту договора, JSON):
{{#verify_findings.compliance_json#}}

Сверка цитат: подтверждено {{#verify_findings.verified#}}, не найдено в тексте
(пометка «Проверить вручную») {{#verify_findings.unverified#}}.
ОТСУТСТВУЮЩИЕ УСЛОВИЯ И ОТЛИЧИЯ ОТ ЭТАЛОНА — там же, в полях missing и deviations."""

# ─────────────────────────────────────────────────────────────────────────────
# Код узлов
# ─────────────────────────────────────────────────────────────────────────────

CODE_STATS = '''import re


def main(text: str) -> dict:
    """Проверяет, что из документа действительно получился текст договора."""
    t = (text or "").strip()
    chars = len(t)
    letters = sum(1 for ch in t if ch.isalpha())
    cyr = sum(1 for ch in t if "\\u0400" <= ch <= "\\u04ff")
    cyr_ratio = round(cyr / letters, 2) if letters else 0.0

    markers = 0
    for kw in ("Поставщик", "Покупатель", "Товар", "Договор", "оплат", "поставк"):
        if re.search(kw, t, re.IGNORECASE):
            markers += 1

    return {
        "chars": chars,
        "cyr_ratio": cyr_ratio,
        "markers": markers,
        "failed": chars < 500 or cyr_ratio < 0.35 or markers < 3,
    }
'''

CODE_PARSE = '''import json
import re

THINK = re.compile(r"<think(?:ing)?[^>]*>.*?(?:</think(?:ing)?>|$)", re.S | re.I)


def strip_think(text):
    """Убирает блоки рассуждений и markdown-обёртку."""
    t = THINK.sub(" ", text or "")
    t = re.sub(r"```[a-zA-Z]*", " ", t)
    return t.strip()


def load_json(text):
    """Достаёт первый корректный JSON-объект из ответа модели."""
    t = strip_think(text)
    dec = json.JSONDecoder()
    for i, ch in enumerate(t):
        if ch != "{":
            continue
        try:
            obj, _ = dec.raw_decode(t[i:])
        except Exception:
            continue
        if isinstance(obj, dict):
            return obj
    return None


CLAUSE_KEYS = {"quote", "id", "clause", "text", "values", "topic", "source"}


def pick_list(data, names):
    """Ищет массив условий под любым из ожидаемых имён, затем по содержимому."""
    if not isinstance(data, dict):
        return "", []
    for name in names:
        val = data.get(name)
        if isinstance(val, list) and val:
            return name, val
    best, best_name = [], ""
    for name, val in data.items():
        if not isinstance(val, list) or not val:
            continue
        dicts = [v for v in val if isinstance(v, dict)]
        if not dicts:
            continue
        hits = sum(1 for v in dicts if CLAUSE_KEYS & set(v))
        if hits == len(dicts) and len(dicts) > len(best):
            best, best_name = val, name
    return best_name, best


def main(text: str) -> dict:
    """Превращает ответ модели в JSON условий; ok=false, если условий не нашлось."""
    data = load_json(text)
    meta = data.get("meta") if isinstance(data, dict) else None
    name, clauses = pick_list(data, ("clauses", "conditions", "items", "terms",
                                     "clause_list", "provisions"))
    ok = bool(clauses)
    clean = {"meta": meta if isinstance(meta, dict) else {}, "clauses": clauses}
    return {
        "json": json.dumps(clean, ensure_ascii=False) if ok else "",
        "ok": ok,
        "clauses": len(clauses),
        "head": strip_think(text)[:300],
    }
'''

STATUS_HELPER = '''
STATUS_KEYS = ("status", "result", "verdict", "compliance", "conclusion", "state", "статус")


def _status(f):
    """Статус находки в одной из обычных формулировок модели — в канонический вид."""
    raw = ""
    for k in STATUS_KEYS:
        v = f.get(k)
        if isinstance(v, str) and v.strip():
            raw = v
            break
    s = raw.strip().upper().replace("Ё", "Е")
    if not s:
        return "НАРУШЕНИЕ"  # находка без статуса — это всё равно проблема
    if "НЕ СООТВЕТСТВ" in s or "НЕСООТВЕТСТВ" in s or "NON-COMPLIANT" in s or "NONCOMPLIANT" in s:
        return "НАРУШЕНИЕ"
    if "ДОПУСТИМ" in s or "DEVIA" in s or "ACCEPT" in s or "MINOR" in s or "МИНОР" in s:
        return "ДОПУСТИМОЕ ОТКЛОНЕНИЕ"
    if "НАРУШ" in s or "VIOL" in s or "BREACH" in s or "НАРУША" in s:
        return "НАРУШЕНИЕ"
    if "СООТВЕТСТВ" in s or "COMPLIANT" in s or s in ("OK", "PASS"):
        return "СООТВЕТСТВУЕТ"
    return "НАРУШЕНИЕ"


def _severity(f):
    """Ранг находки в канонический вид: Критично / Существенно / Незначительно."""
    s = str(f.get("severity") or f.get("rank") or f.get("level") or "").strip().upper()
    if "КРИТИЧ" in s or "CRITIC" in s or "BLOCK" in s or s in ("CRIT", "P0", "P1"):
        return "Критично"
    if "СУЩЕСТВ" in s or "MAJOR" in s or "SERIOUS" in s or "HIGH" in s:
        return "Существенно"
    if "НЕЗНАЧИТ" in s or "MINOR" in s or "TRIVIAL" in s or s in ("LOW", "P3"):
        return "Незначительно"
    return "Существенно"


def _confidence(f):
    """Уверенность модели; если она не указана — считаем высокой."""
    raw = f.get("confidence")
    if raw is None or raw == "":
        return 1.0
    try:
        return float(str(raw).replace("%", "").replace(",", ".").strip())
    except (TypeError, ValueError):
        return 1.0


def _pick(data, names, keys):
    """Ищет список под ожидаемым именем, затем — по содержимому элементов."""
    if not isinstance(data, dict):
        return []
    for name in names:
        val = data.get(name)
        if isinstance(val, list):
            return val
    for val in data.values():
        if not isinstance(val, list) or not val:
            continue
        dicts = [v for v in val if isinstance(v, dict)]
        if dicts and len(dicts) == len(val) and (not keys or keys & set(dicts[0])):
            return val
    return []
'''


CODE_VERIFY = '''import json
import re

CLAUSE_HEAD = re.compile(r"^(\\d{1,2}(?:\\.\\d{1,2}){1,2})\\b")
THINK = re.compile(r"<think(?:ing)?[^>]*>.*?(?:</think(?:ing)?>|$)", re.S | re.I)
''' + STATUS_HELPER + '''


def _norm(s):
    s = (s or "").lower().replace("ё", "е")
    s = re.sub(r"[⟦⟧«»\\"'`]", " ", s)
    s = re.sub(r"\\s+", " ", s)
    return s.strip()


def _tokens(s):
    return {w for w in re.findall(r"[a-zа-я0-9]+", _norm(s)) if len(w) >= 4}


def _nums(s):
    return set(re.findall(r"\\d+(?:[.,]\\d+)?", s or ""))


def _parse(raw):
    s = (raw or "").strip()
    s = THINK.sub(" ", s)
    s = re.sub(r"```[a-zA-Z]*", " ", s).strip()
    for cand in (s, s[s.find("{"): s.rfind("}") + 1] if "{" in s else ""):
        if not cand:
            continue
        try:
            data = json.loads(cand)
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    return {}


def _locate(text, quote):
    """Ищет цитату в нормализованном тексте, возвращает позицию или -1."""
    q = _norm(quote)
    for cut in (140, 100, 70, 50):
        if len(q) < cut:
            continue
        pos = text.find(q[:cut])
        if pos >= 0:
            return pos
    return -1


def _clause_before(text, pos, quote):
    """Номер пункта, который стоит прямо перед цитатой (или в её начале)."""
    window = text[max(0, pos - 300):pos]
    nums = re.findall(r"(\\d{1,2}(?:\\.\\d{1,2}){0,2})\\.", window)
    if nums:
        return nums[-1]
    m = CLAUSE_HEAD.match(_norm(quote))
    return m.group(1) if m else ""


FINDING_KEYS = {"rule_id", "rule", "status", "severity", "confidence", "clause"}


def main(compliance_json: str, contract_text: str) -> dict:
    """Сверяет каждую находку с текстом договора: цитата, числа, номер пункта."""
    data = _parse(compliance_json)
    empty = {"findings": [], "missing": [], "deviations": []}
    names = ("findings", "violations", "issues", "results", "checks", "problems")
    findings_raw = _pick(data, names, FINDING_KEYS)
    has_findings_key = any(isinstance(data.get(n), list) for n in names)
    if not data or not (has_findings_key or findings_raw or _pick(data, ("missing",), set())):
        return {"compliance_json": json.dumps(empty, ensure_ascii=False),
                "verified": 0, "unverified": 0, "dropped": 0, "ok": False}

    text = _norm(contract_text)
    text_tokens = {w for w in re.findall(r"[a-zа-я0-9]+", text) if len(w) >= 4}
    text_nums = _nums(text)

    missing_raw = _pick(data, ("missing", "absent", "missing_rules",
                               "missing_conditions", "absent_conditions"), set())
    deviations_raw = _pick(data, ("deviations", "other", "notes", "remarks",
                                  "comments"), set())

    findings = []
    for f in findings_raw:
        if not isinstance(f, dict):
            continue
        status = _status(f)
        if status == "СООТВЕТСТВУЕТ":
            continue
        f["status"] = status
        f["severity"] = _severity(f)

        quote = str(f.get("quote") or "")
        pos = _locate(text, quote) if text else -1
        ok = pos >= 0
        if ok:
            have = _tokens(quote)
            share = len(have & text_tokens) / len(have) if have else 1.0
            ok = share >= 0.8 and _nums(quote) <= text_nums

        if ok:
            clause = _clause_before(text, pos, quote)
            if clause:
                f["clause"] = clause
            f["verified"] = True
        else:
            f["verified"] = False
            try:
                conf = float(f.get("confidence") or 0.5)
            except (TypeError, ValueError):
                conf = 0.5
            f["confidence"] = min(conf, 0.5)
            rec = str(f.get("recommendation") or "").strip()
            if not rec.startswith("Проверить вручную"):
                f["recommendation"] = ("Проверить вручную: цитата не найдена в тексте "
                                       "договора. " + rec).strip()
        findings.append(f)

    verified = sum(1 for f in findings if f.get("verified"))
    unverified = len(findings) - verified

    clean = {
        "findings": findings,
        "missing": [str(m) if isinstance(m, str) else json.dumps(m, ensure_ascii=False)
                    for m in missing_raw],
        "deviations": [str(d) if isinstance(d, str) else json.dumps(d, ensure_ascii=False)
                       for d in deviations_raw],
    }
    return {
        "compliance_json": json.dumps(clean, ensure_ascii=False),
        "verified": verified,
        "unverified": unverified,
        "dropped": 0,
        "ok": True,
    }
'''

CODE_RISK = '''import json
import re

WEIGHTS = {"Критично": 10, "Существенно": 5, "Незначительно": 2}
VERDICTS = {
    "НЕДОПУСТИМЫЙ": "НЕ ПОДПИСЫВАТЬ",
    "ВЫСОКИЙ": "ТРЕБУЕТ ПРОТОКОЛА РАЗНОГЛАСИЙ",
    "СРЕДНИЙ": "ДОПУСТИМЫЕ ОТКЛОНЕНИЯ",
    "НИЗКИЙ": "СООТВЕТСТВУЕТ",
}
''' + STATUS_HELPER + '''

def _as_dict(raw):
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return {}
    s = raw.strip()
    s = re.sub(r"^```[a-zA-Z]*\\s*", "", s)
    s = re.sub(r"\\s*```$", "", s)
    for candidate in (s, s[s.find("{"): s.rfind("}") + 1] if "{" in s else ""):
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    return {}


FINDING_KEYS = {"rule_id", "rule", "status", "severity", "confidence", "clause"}


def main(compliance_json: str, strict_mode: str = "строгий") -> dict:
    """Считает риск-балл R и уровень по разделу 4 Политики ПЗ-2026."""
    data = _as_dict(compliance_json)
    findings = _pick(data, ("findings", "violations", "issues", "results",
                            "checks", "problems"), FINDING_KEYS)
    missing = _pick(data, ("missing", "absent", "missing_rules",
                           "missing_conditions", "absent_conditions"), set())

    R = 0
    criticals = 0
    violations = 0
    deviations = 0
    low_confidence = 0

    for f in findings:
        if not isinstance(f, dict):
            continue
        if _status(f) == "ДОПУСТИМОЕ ОТКЛОНЕНИЕ":
            deviations += 1
            continue
        if _confidence(f) < 0.7:
            # Неподтверждённая находка не влияет на балл: её проверяет человек.
            low_confidence += 1
            continue
        severity = _severity(f)
        if strict_mode == "обычный" and severity == "Незначительно":
            continue
        R += WEIGHTS.get(severity, 5)
        violations += 1
        if severity == "Критично":
            criticals += 1

    if criticals or R >= 30:
        level = "НЕДОПУСТИМЫЙ"
    elif R >= 15:
        level = "ВЫСОКИЙ"
    elif R >= 5:
        level = "СРЕДНИЙ"
    else:
        level = "НИЗКИЙ"

    # Вердикт: нарушения при низком балле читаются честнее как «требует протокола».
    if level == "НИЗКИЙ" and violations > 0:
        level = "СРЕДНИЙ"

    if level == "НИЗКИЙ" and low_confidence > 0:
        verdict = "ТРЕБУЕТ РУЧНОЙ ПРОВЕРКИ"
    elif level == "НИЗКИЙ" and deviations > 0:
        verdict = "ДОПУСТИМЫЕ ОТКЛОНЕНИЯ"
    else:
        verdict = VERDICTS[level]

    return {
        "R": R,
        "level": level,
        "verdict": verdict,
        "critical_count": criticals,
        "violations": violations,
        "deviations": deviations,
        "missing_count": len(missing),
        "low_confidence": low_confidence,
    }
'''

ANSWER_NO_JSON = """⚠️ **Модель не вернула данные в формате JSON.**

Узел разбора получил ответ модели, в котором нет годного JSON, — обычно так ведут себя
модели с режимом рассуждений («thinking»): они пишут блок рассуждений вместо результата,
и проверка по Политике не может прочитать ответ.

Что сделать (любое из трёх):
1. Переключить узлы «7. Условия договора» и «8. Проверка по Политике» на модель без режима
   рассуждений: у `qwen3-6-35b-a3b` это параметр `enable_thinking: false` (в файле он уже
   выставлен), у других моделей — их собственный переключатель.
2. Если модель остаётся с рассуждениями — включить у неё отключение thinking (в Dify это
   настройка модели провайдера) либо поставить обычную модель.
3. Проверить, что модель отвечает по-русски и не обрезает ответ по лимиту токенов.

Текст договора прочитан успешно (символов: {{#text_check.chars#}}), дело не в файле."""

ANSWER_BAD_TEXT = """⚠️ **Не удалось прочитать документ.**

Из файла извлечено {{#text_check.chars#}} символов — это похоже на скан без текстового слоя
или на повреждённый файл, а не на договор.

Что сделать:
1. Если это скан — сохраните страницы как PNG/JPG (150–200 dpi) и загрузите изображение:
   сценарий распознает его vision-моделью.
2. Если это DOCX — пересохраните файл в Word.
3. Если договор на 100+ страниц — загрузите раздел с условиями об оплате, поставке
   и ответственности."""


def prompt(items):
    return [{"role": role, "text": text} for role, text in items]


# ─────────────────────────────────────────────────────────────────────────────
# Схемы structured output
# ─────────────────────────────────────────────────────────────────────────────

def num(desc):
    return {"type": "number", "description": desc}


def txt(desc):
    return {"type": "string", "description": desc}


EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "meta": {
            "type": "object",
            "properties": {
                "number": txt("номер договора как в документе, пусто если нет"),
                "date": txt("дата договора ДД.ММ.ГГГГ"),
                "supplier": txt("полное наименование поставщика"),
                "buyer": txt("полное наименование покупателя"),
                "subject": txt("предмет договора"),
                "currency": txt("валюта расчётов по договору"),
                "total": txt("общая сумма с НДС"),
                "signatory": txt("должность подписанта и основание полномочий"),
                "requisites_complete": {
                    "type": "boolean",
                    "description": "true, если есть номер, дата, ИНН/ОГРН и адрес поставщика и полномочия подписанта",
                },
            },
            "required": ["supplier", "requisites_complete"],
            "additionalProperties": False,
        },
        "clauses": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": txt("номер пункта как в договоре, например 7.1"),
                    "topic": {
                        "type": "string",
                        "enum": ["оплата", "цена", "поставка", "приёмка", "качество",
                                 "ответственность", "форс-мажор", "расторжение", "споры",
                                 "прочее", "форма"],
                    },
                    "quote": txt("дословная цитата, до 400 символов"),
                    "source": {
                        "type": "string",
                        "enum": ["text_layer", "ocr", "vision", "handwritten"],
                    },
                    "values": {
                        "type": "object",
                        "properties": {
                            "deferral_days": num("отсрочка оплаты в днях"),
                            "prepayment_pct": num("предоплата, %"),
                            "penalty_supplier_pct": num("пени поставщика, % в день"),
                            "penalty_buyer_pct": num("пени покупателя, % в день"),
                            "cap_supplier_pct": num("лимит пеней поставщика, % стоимости"),
                            "cap_buyer_pct": num("лимит пеней покупателя, % стоимости"),
                            "delivery_days": num("срок поставки в днях"),
                            "acceptance_days": num("срок приёмки в днях"),
                            "warranty_months": num("гарантийный срок, месяцев"),
                            "replacement_days": num("срок замены брака в днях"),
                            "early_delivery_penalty_pct": num("штраф за досрочную поставку, %"),
                            "hidden_defects": txt("условие о скрытых недостатках"),
                            "liability_cap": txt("лимит ответственности"),
                            "price_change": txt("условие об изменении цены"),
                            "currency": txt("валюта"),
                            "court": txt("подсудность"),
                            "law": txt("применимое право"),
                        },
                        "additionalProperties": False,
                    },
                },
                "required": ["id", "topic", "quote", "source"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["meta", "clauses"],
    "additionalProperties": False,
}

COMPLIANCE_SCHEMA = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "rule_id": txt("номер правила Политики, например P-13"),
                    "rule": txt("краткая суть правила"),
                    "clause": txt("номер пункта договора или «нет»"),
                    "quote": txt("цитата из договора или пустая строка"),
                    "contract_value": txt("что написано в договоре"),
                    "required_value": txt("что требует Политика"),
                    "status": {
                        "type": "string",
                        "enum": ["НАРУШЕНИЕ", "ДОПУСТИМОЕ ОТКЛОНЕНИЕ", "СООТВЕТСТВУЕТ"],
                    },
                    "severity": {
                        "type": "string",
                        "enum": ["Критично", "Существенно", "Незначительно"],
                    },
                    "confidence": num("уверенность 0..1"),
                    "recommendation": txt("что сделать"),
                    "proposed_wording": txt("готовая формулировка пункта для протокола разногласий"),
                },
                "required": ["rule_id", "clause", "status", "severity", "confidence",
                             "recommendation"],
                "additionalProperties": False,
            },
        },
        "missing": {
            "type": "array",
            "items": txt("rule_id отсутствующего условия, например P-18"),
        },
        "deviations": {
            "type": "array",
            "items": txt("отличие от эталонной формы, не описанное Политикой"),
        },
    },
    "required": ["findings", "missing", "deviations"],
    "additionalProperties": False,
}

# ─────────────────────────────────────────────────────────────────────────────
# Узлы
# ─────────────────────────────────────────────────────────────────────────────

QWEN_PROVIDER = "langgenius/openai_api_compatible/openai_api_compatible"
QWEN_MODEL = "qwen3-6-35b-a3b"
QWEN_DEPENDENCY = {
    "current_identifier": None,
    "type": "marketplace",
    "value": {
        "marketplace_plugin_unique_identifier":
            "langgenius/openai_api_compatible:0.0.84@e9731496bc4713033b1b404649598497232745fd12dbc665fc7481704f55dce8",
        "version": None,
    },
}


def llm_model(name=None, temperature=0.0, max_tokens=None):
    """Модель и параметры — как в приложении, выгруженном из рабочей инсталляции Dify."""
    params = {"temperature": temperature, "enable_thinking": False}
    if max_tokens:
        params["max_tokens"] = max_tokens
    return {"provider": QWEN_PROVIDER, "name": name or QWEN_MODEL, "mode": "chat",
            "completion_params": params}


def node(id_, data, pos):
    return {
        "data": {"desc": "", "selected": False, **data},
        "height": 100,
        "id": id_,
        "position": {"x": pos[0], "y": pos[1]},
        "positionAbsolute": {"x": pos[0], "y": pos[1]},
        "selected": False,
        "sourcePosition": "right",
        "targetPosition": "left",
        "type": "custom",
        "width": 244,
        "zIndex": 0,
    }


def edge(src, dst, source_handle="source"):
    return {
        "data": {"isInIteration": False, "sourceType": SRC_TYPE[src], "targetType": SRC_TYPE[dst]},
        "id": f"e-{src}-{dst}-{source_handle}",
        "source": src,
        "sourceHandle": source_handle,
        "target": dst,
        "targetHandle": "target",
        "type": "custom",
        "zIndex": 0,
    }


SRC_TYPE = {
    "start": "start",
    "docs_extract": "document-extractor",
    "text_stats": "code",
    "guard": "if-else",
    "vision_extract": "llm",
    "merge_text": "variable-aggregator",
    "text_check": "code",
    "guard2": "if-else",
    "answer_bad_text": "answer",
    "extract_clauses": "llm",
    "parse_clauses": "code",
    "guard_json": "if-else",
    "answer_no_json": "answer",
    "compliance_check": "llm",
    "verify_findings": "code",
    "guard_cmp": "if-else",
    "risk_score": "code",
    "report": "llm",
    "answer": "answer",
}

NODES = [
    node("start", {
        "title": "Start",
        "type": "start",
        "variables": [
            {
                "label": "contract_file",
                "variable": "contract_file",
                "type": "file",
                "required": True,
                "max_length": 15,
                "number_limits": 1,
                "allowed_file_types": ["document", "image"],
                "allowed_file_extensions": ["pdf", "docx", "jpg", "jpeg", "png", "tif", "tiff"],
                "allowed_file_upload_methods": ["local_file", "remote_url"],
                "allowed_upload_methods": ["local_file", "remote_url"],
            },
            {
                "label": "counterparty_hint",
                "variable": "counterparty_hint",
                "type": "text-input",
                "required": False,
                "max_length": 256,
            },
            {
                "label": "strict_mode",
                "variable": "strict_mode",
                "type": "select",
                "required": False,
                "options": ["строгий", "обычный"],
                "default": "строгий",
            },
            {
                "label": "need_protocol",
                "variable": "need_protocol",
                "type": "select",
                "required": False,
                "options": ["да", "нет"],
                "default": "да",
            },
        ],
    }, (60, 380)),

    node("docs_extract", {
        "title": "1. Извлечение текста (PDF/DOCX)",
        "type": "document-extractor",
        "variable_selector": ["start", "contract_file"],
        "is_array_file": False,
        "error_strategy": "default-value",
        "default_value": [{"key": "text", "type": "string", "value": ""}],
    }, (360, 380)),

    node("text_stats", {
        "title": "2. Качество текста",
        "type": "code",
        "code_language": "python3",
        "code": CODE_STATS,
        "variables": [
            {"variable": "text", "value_selector": ["docs_extract", "text"]},
        ],
        "outputs": {
            "chars": {"type": "number", "children": None},
            "cyr_ratio": {"type": "number", "children": None},
            "markers": {"type": "number", "children": None},
            "failed": {"type": "boolean", "children": None},
        },
    }, (660, 380)),

    node("guard", {
        "title": "3. Текст не читается?",
        "type": "if-else",
        "cases": [{
            "case_id": "true",
            "logical_operator": "and",
            "conditions": [{
                "id": "cond-failed",
                "comparison_operator": "=",
                "value": True,
                "varType": "boolean",
                "variable_selector": ["text_stats", "failed"],
            }],
        }],
        "_targetBranches": [
            {"id": "true", "name": "IF"},
            {"id": "false", "name": "ELSE"},
        ],
    }, (960, 380)),

    node("vision_extract", {
        "title": "3b. Распознавание (vision)",
        "type": "llm",
        "model": llm_model(temperature=0.0),
        "prompt_template": prompt([("system", VISION_SYSTEM), ("user", VISION_USER)]),
        "context": {"enabled": False, "variable_selector": []},
        "vision": {"enabled": True, "configs": {"detail": "high",
                                                "variable_selector": ["start", "contract_file"]}},
        "error_strategy": "default-value",
        "default_value": [{"key": "text", "type": "string", "value": ""}],
        "memory": {"role_prefix": {"user": "", "assistant": ""},
                   "query_prompt_template": "", "window": {"enabled": False, "size": 10}},
    }, (1260, 140)),

    node("merge_text", {
        "title": "4. Текст договора",
        "type": "variable-aggregator",
        "output_type": "string",
        "variables": [
            ["vision_extract", "text"],
            ["docs_extract", "text"],
        ],
        "advanced_settings": {"group_enabled": False, "groups": []},
    }, (1260, 520)),

    node("text_check", {
        "title": "5. Проверка результата",
        "type": "code",
        "code_language": "python3",
        "code": CODE_STATS,
        "variables": [
            {"variable": "text", "value_selector": ["merge_text", "output"]},
        ],
        "outputs": {
            "chars": {"type": "number", "children": None},
            "cyr_ratio": {"type": "number", "children": None},
            "markers": {"type": "number", "children": None},
            "failed": {"type": "boolean", "children": None},
        },
    }, (1560, 520)),

    node("guard2", {
        "title": "6. Текст прочитан?",
        "type": "if-else",
        "cases": [{
            "case_id": "true",
            "logical_operator": "and",
            "conditions": [{
                "id": "cond-failed-2",
                "comparison_operator": "=",
                "value": True,
                "varType": "boolean",
                "variable_selector": ["text_check", "failed"],
            }],
        }],
        "_targetBranches": [
            {"id": "true", "name": "IF"},
            {"id": "false", "name": "ELSE"},
        ],
    }, (1860, 520)),

    node("answer_bad_text", {
        "title": "Нет текста",
        "type": "answer",
        "variables": [],
        "answer": ANSWER_BAD_TEXT,
    }, (1860, 780)),

    node("extract_clauses", {
        "title": "7. Условия договора",
        "type": "llm",
        "model": llm_model(temperature=0.0, max_tokens=4000),
        "prompt_template": prompt([("system", EXTRACT_SYSTEM), ("user", EXTRACT_USER)]),
        "context": {"enabled": False, "variable_selector": []},
        "vision": {"enabled": False},
        "structured_output_enabled": False,
        "structured_output": {"schema": EXTRACT_SCHEMA},
        "error_strategy": "default-value",
        "default_value": [{"key": "text", "type": "string", "value": ""}],
    }, (2460, 380)),

    node("parse_clauses", {
        "title": "7b. Разбор JSON условий",
        "type": "code",
        "code_language": "python3",
        "code": CODE_PARSE,
        "variables": [
            {"variable": "text", "value_selector": ["extract_clauses", "text"]},
        ],
        "outputs": {
            "json": {"type": "string", "children": None},
            "ok": {"type": "boolean", "children": None},
            "clauses": {"type": "number", "children": None},
            "head": {"type": "string", "children": None},
        },
    }, (2760, 620)),

    node("guard_json", {
        "title": "7c. JSON получен?",
        "type": "if-else",
        "cases": [{
            "case_id": "true",
            "logical_operator": "and",
            "conditions": [{
                "id": "cond-json-ok",
                "comparison_operator": "=",
                "value": False,
                "varType": "boolean",
                "variable_selector": ["parse_clauses", "ok"],
            }],
        }],
        "_targetBranches": [
            {"id": "true", "name": "IF"},
            {"id": "false", "name": "ELSE"},
        ],
    }, (3060, 620)),

    node("answer_no_json", {
        "title": "Нет JSON",
        "type": "answer",
        "variables": [],
        "answer": ANSWER_NO_JSON,
    }, (3060, 860)),

    node("compliance_check", {
        "title": "8. Проверка по Политике",
        "type": "llm",
        "model": llm_model(temperature=0.0, max_tokens=6000),
        "prompt_template": prompt([("system", COMPLIANCE_SYSTEM), ("user", COMPLIANCE_USER)]),
        "context": {"enabled": False, "variable_selector": []},
        "vision": {"enabled": False},
        # Схема ниже — эталон формата. Жёсткая валидация выключена: модели с режимом
        # рассуждений отдают  thinking вместо JSON и роняют узел. JSON разбирает код.
        "structured_output_enabled": False,
        "structured_output": {"schema": COMPLIANCE_SCHEMA},
        "error_strategy": "default-value",
        "default_value": [{"key": "text", "type": "string", "value": ""}],
    }, (3360, 380)),

    node("verify_findings", {
        "title": "8b. Сверка находок с текстом",
        "type": "code",
        "code_language": "python3",
        "code": CODE_VERIFY,
        "variables": [
            {"variable": "compliance_json", "value_selector": ["compliance_check", "text"]},
            {"variable": "contract_text", "value_selector": ["merge_text", "output"]},
        ],
        "outputs": {
            "compliance_json": {"type": "string", "children": None},
            "verified": {"type": "number", "children": None},
            "unverified": {"type": "number", "children": None},
            "dropped": {"type": "number", "children": None},
            "ok": {"type": "boolean", "children": None},
        },
    }, (3060, 620)),

    node("guard_cmp", {
        "title": "8c. Ответ читается?",
        "type": "if-else",
        "cases": [{
            "case_id": "true",
            "logical_operator": "and",
            "conditions": [{
                "id": "cond-cmp-ok",
                "comparison_operator": "=",
                "value": False,
                "varType": "boolean",
                "variable_selector": ["verify_findings", "ok"],
            }],
        }],
        "_targetBranches": [
            {"id": "true", "name": "IF"},
            {"id": "false", "name": "ELSE"},
        ],
    }, (3060, 380)),

    node("risk_score", {
        "title": "9. Риск-балл",
        "type": "code",
        "code_language": "python3",
        "code": CODE_RISK,
        "variables": [
            {"variable": "compliance_json", "value_selector": ["verify_findings", "compliance_json"]},
            {"variable": "strict_mode", "value_selector": ["start", "strict_mode"]},
        ],
        "outputs": {
            "R": {"type": "number", "children": None},
            "level": {"type": "string", "children": None},
            "verdict": {"type": "string", "children": None},
            "critical_count": {"type": "number", "children": None},
            "violations": {"type": "number", "children": None},
            "deviations": {"type": "number", "children": None},
            "missing_count": {"type": "number", "children": None},
            "low_confidence": {"type": "number", "children": None},
        },
    }, (3060, 380)),

    node("report", {
        "title": "10. Заключение",
        "type": "llm",
        "model": llm_model(temperature=0.2, max_tokens=6000),
        "prompt_template": prompt([("system", REPORT_SYSTEM), ("user", REPORT_USER)]),
        "context": {"enabled": False, "variable_selector": []},
        "vision": {"enabled": False},
        "memory": {"role_prefix": {"user": "", "assistant": ""},
                   "query_prompt_template": "", "window": {"enabled": False, "size": 10}},
    }, (3360, 380)),

    node("answer", {
        "title": "Answer",
        "type": "answer",
        "variables": [],
        "answer": "{{#report.text#}}",
    }, (3660, 380)),
]

EDGES = [
    edge("start", "docs_extract"),
    edge("docs_extract", "text_stats"),
    edge("text_stats", "guard"),
    edge("guard", "vision_extract", "true"),
    edge("guard", "merge_text", "false"),
    edge("vision_extract", "merge_text"),
    edge("merge_text", "text_check"),
    edge("text_check", "guard2"),
    edge("guard2", "answer_bad_text", "true"),
    edge("guard2", "extract_clauses", "false"),
    edge("extract_clauses", "parse_clauses"),
    edge("parse_clauses", "guard_json"),
    edge("guard_json", "answer_no_json", "true"),
    edge("guard_json", "compliance_check", "false"),
    edge("compliance_check", "verify_findings"),
    edge("verify_findings", "guard_cmp"),
    edge("guard_cmp", "answer_no_json", "true"),
    edge("guard_cmp", "risk_score", "false"),
    edge("risk_score", "report"),
    edge("report", "answer"),
]

APP_YAML = {
    "app": {
        "description": "Проверка договоров поставки на корректность заполнения и соответствие "
                       "корпоративной политике закупок ПЗ-2026 (ООО «Вектор-Снаб»).",
        "icon": "📑",
        "icon_background": "#E4FBCC",
        "mode": "advanced-chat",
        "name": "Проверка договоров поставки",
        "use_icon_as_answer_icon": False,
    },
    "dependencies": [QWEN_DEPENDENCY],
    "kind": "app",
    # Версия совпадает с рабочей инсталляцией (выгрузка «Проверка договоров поставки.ifpkg»),
    # поэтому импорт не показывает предупреждений и не трогает настройки узлов.
    "version": "0.7.0",
    "workflow": {
        "conversation_variables": [],
        "environment_variables": [],
        "features": {
            "file_upload": {
                "allowed_file_extensions": ["pdf", "docx", "jpg", "jpeg", "png", "tif", "tiff"],
                "allowed_file_types": ["document", "image"],
                "allowed_file_upload_methods": ["local_file", "remote_url"],
                "enabled": True,
                "fileUploadConfig": {
                    "audio_file_size_limit": 50,
                    "batch_count_limit": 5,
                    "file_size_limit": 15,
                    "image_file_size_limit": 10,
                    "video_file_size_limit": 100,
                    "workflow_file_upload_limit": 10,
                },
                "number_limits": 1,
            },
            "opening_statement": "Загрузите договор поставки (PDF, DOCX или скан/фото **одной страницей** "
                                "в PNG/JPG). Я проверю его по корпоративной политике ПЗ-2026: найду нарушения, "
                                "допустимые отклонения, отсутствующие условия и посчитаю риск-балл.",
            "retriever_resource": {"enabled": True},
            "sensitive_word_avoidance": {"enabled": False},
            "speech_to_text": {"enabled": False},
            "suggested_questions": [
                "Почему пени признаны нарушением, а не допустимым отклонением?",
                "Что нужно исправить в первую очередь?",
                "Какие условия отсутствуют в договоре?",
            ],
            "suggested_questions_after_answer": {"enabled": True},
            "text_to_speech": {"enabled": False, "language": "", "voice": ""},
        },
        "graph": {
            "edges": EDGES,
            "nodes": NODES,
            "viewport": {"x": 0, "y": 0, "zoom": 0.6},
        },
    },
}


class LiteralDumper(yaml.SafeDumper):
    pass


def _str_representer(dumper, data):
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


LiteralDumper.add_representer(str, _str_representer)


def main():
    text = yaml.dump(
        APP_YAML,
        Dumper=LiteralDumper,
        allow_unicode=True,
        sort_keys=False,
        width=120,
        default_flow_style=False,
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"OK: {OUT} ({len(text)} символов, {text.count(chr(10)) + 1} строк)")


if __name__ == "__main__":
    main()
