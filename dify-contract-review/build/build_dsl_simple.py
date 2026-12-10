# -*- coding: utf-8 -*-
"""Собирает третий, учебный вариант приложения — минимальный сценарий для вебинара.

Цепочка из трёх узлов после Start:
    Start (файл) → 1. Извлечение текста → 2. Проверка по политике (LLM) → Answer

Задача файла — чтобы сценарий можно было собрать в прямом эфире за 3–5 минут:
четыре узла, один промпт, никаких веток, кода и баз знаний.

Запуск:
    ../.venv_docs/bin/python build/build_dsl_simple.py
"""
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_dsl as base  # noqa: E402

OUT = base.ROOT / "dify" / "app_contract_review_simple.yml"

POLICY_MINI = """1. Отсрочка платежа — от 30 до 45 календарных дней. Меньше 30 — нарушение.
   Предоплата — не более 30 % и только под обеспечение. 100 % предоплата — нарушение.
2. Цена фиксированная, в рублях. Валюта, привязка к курсу, право поставщика менять цену — нарушение.
3. Срок поставки — до 30 календарных дней (допустимо до 45). Больше 45 — нарушение.
   Доставка — до склада Покупателя за счёт Поставщика. Самовывоз — нарушение.
4. Пени Поставщика за просрочку — не менее 0,1 % за каждый день, предел — не менее 10 %
   от стоимости просроченного товара. Пени Покупателя — не более 0,05 % в день и не более 5 %.
   Ограничение ответственности Поставщика — нарушение.
5. Штраф за поставку брака — не менее 5 % от стоимости бракованной партии.
6. Срок приёмки — не менее 10 рабочих дней (допустимо 10–15).
7. Гарантия — не менее 12 месяцев. Замена брака — 10 рабочих дней. Скрытые недостатки
   принимаются в течение гарантийного срока; экспертиза при подтверждённом браке — за счёт
   Поставщика. Покупатель вправе отказаться от партии при просрочке более 10 дней без штрафов.
8. С каждой партией передаются УПД, сертификаты соответствия ТР ТС, паспорта и инструкции
   на русском языке. Сертификаты за отдельную плату или «по запросу» — нарушение.
9. Форс-мажор подтверждается ТПП в срок 3–10 рабочих дней; при длительности более 60 дней
   Покупатель вправе отказаться от договора.
10. Споры — Арбитражный суд города Москвы, право РФ. Подсудность по месту Поставщика — нарушение.
    Претензионный порядок — 10–20 рабочих дней.
11. Конфиденциальность и антикоррупционная оговорка обязательны. Уступка прав — только с
    письменного согласия Покупателя.
12. В договоре должны быть номер, дата, полные реквизиты (ИНН, ОГРН, адреса), полномочия
    подписанта. Валюта, суммы и реквизиты — без противоречий внутри текста."""

SIMPLE_SYSTEM = f"""Ты — юрист по договорной работе в ООО «Вектор-Снаб» (Покупатель). Ты проверяешь договор
поставки, который предлагает Поставщик, на соответствие корпоративной политике закупок ПЗ-2026.

ПОЛИТИКА (обязательные требования Покупателя):
{POLICY_MINI}

КАК ПРОВЕРЯТЬ:
- Ищи условие по смыслу, а не по номеру пункта: оно может стоять в любом разделе и называться иначе.
- Если условия в договоре нет совсем — это тоже нарушение, отметь его как «отсутствует».
- Цитата в таблице — дословная, из текста. Не пересказывай и не придумывай номера пунктов.
- Если по договору всё в порядке — так и напиши, не выдумывай замечаний.

ФОРМАТ ОТВЕТА (Markdown, не длиннее 400 слов):
## Вердикт
**<НЕ ПОДПИСЫВАТЬ | ПОДПИСАТЬ ПОСЛЕ ПРАВОК | МОЖНО ПОДПИСЫВАТЬ>** — одна строка почему.

## Нарушения
| Пункт | Что написано | Требование политики |
|---|---|---|
(если нарушений нет — «Нарушений не выявлено»)

## Что сделать перед подписанием
1–5 коротких действий.

Не выводи рассуждения, теги и служебные пометки — только текст ответа."""

SIMPLE_USER = """Проверь договор поставки по политике ПЗ-2026.

ТЕКСТ ДОГОВОРА:
{{#extract.text#}}"""

base.SRC_TYPE.update({"extract": "document-extractor", "review": "llm"})

NODES = [
    base.node("start", {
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
                "allowed_file_extensions": ["pdf", "docx", "jpg", "jpeg", "png"],
                "allowed_file_upload_methods": ["local_file", "remote_url"],
                "allowed_upload_methods": ["local_file", "remote_url"],
            },
        ],
    }, (60, 300)),

    base.node("extract", {
        "title": "1. Текст договора",
        "type": "document-extractor",
        "variable_selector": ["start", "contract_file"],
        "is_array_file": False,
        "error_strategy": "default-value",
        "default_value": [{"key": "text", "type": "string", "value": ""}],
    }, (360, 300)),

    base.node("review", {
        "title": "2. Проверка по политике",
        "type": "llm",
        "model": base.llm_model(temperature=0.0, max_tokens=3000),
        "prompt_template": [
            {"role": "system", "text": SIMPLE_SYSTEM},
            {"role": "user", "text": SIMPLE_USER},
        ],
        "context": {"enabled": False, "variable_selector": []},
        "vision": {"enabled": False, "configs": {"detail": "high", "variable_selector": []}},
        "memory": {"query_prompt_template": "", "role_prefix": {"assistant": "", "user": ""},
                   "window": {"enabled": True, "size": 10}},
        "structured_output_enabled": False,
        "structured_output": None,
        "error_strategy": "default-value",
        "default_value": [{"key": "text", "type": "string",
                           "value": "Модель не ответила. Проверьте модель и лимит токенов."}],
    }, (660, 300)),

    base.node("answer", {
        "title": "Answer",
        "type": "answer",
        "variables": [],
        "answer": "{{#review.text#}}",
    }, (960, 300)),
]

EDGES = [
    base.edge("start", "extract"),
    base.edge("extract", "review"),
    base.edge("review", "answer"),
]

APP_YAML = {
    "app": {
        "description": "Минимальный сценарий для вебинара: договор → текст → проверка по политике ПЗ-2026.",
        "icon": "⚡",
        "icon_background": "#FFEAD5",
        "mode": "advanced-chat",
        "name": "Проверка договора — простой вариант",
        "use_icon_as_answer_icon": False,
    },
    "dependencies": [base.QWEN_DEPENDENCY],
    "kind": "app",
    "version": "0.7.0",
    "workflow": {
        "conversation_variables": [],
        "environment_variables": [],
        "features": {
            "file_upload": {
                "allowed_file_extensions": ["pdf", "docx", "jpg", "jpeg", "png"],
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
            "opening_statement": "Загрузите договор поставки (PDF или DOCX) — я сверю его с политикой "
                                "закупок ПЗ-2026 и скажу, можно ли подписывать.",
            "retriever_resource": {"enabled": False},
            "sensitive_word_avoidance": {"enabled": False},
            "speech_to_text": {"enabled": False},
            "suggested_questions": [],
            "suggested_questions_after_answer": {"enabled": True},
            "text_to_speech": {"enabled": False, "language": "", "voice": ""},
        },
        "graph": {
            "edges": EDGES,
            "nodes": NODES,
            "viewport": {"x": 0, "y": 0, "zoom": 0.9},
        },
    },
}


def prompt_md():
    """Тот же промпт в отдельном файле — чтобы копировать в Dify во время вебинара."""
    return f"""# Промпт для простого сценария (узлы 4, сборка за 5 минут)

Скопируйте блок ниже в узел **LLM → SYSTEM**, а второй — в **USER**.
Всё остальное в сценарии — три перетаскивания: Start, Doc Extractor, LLM, Answer.

## SYSTEM

```
{SIMPLE_SYSTEM}
```

## USER

```
{SIMPLE_USER}
```

## Что проверить после сборки

1. Start → переменная `contract_file`, тип **File**, формат `single file`, расширения `pdf, docx`.
2. Doc Extractor → `contract_file`, включить «Extract text from image files» только если нужны сканы.
3. LLM → модель `qwen3-6-35b-a3b`, temperature 0, `enable_thinking` выключен.
4. Answer → `{{{{#review.text#}}}}`.
5. Publish → загрузить `output/Договор_поставки_ВС-2026-0142_ТЕМПЛЕЙТ_ТехноЛайн.pdf`
   (ожидается «МОЖНО ПОДПИСЫВАТЬ»), затем `output/Договор_поставки_АТ-114_2026_Альфа-Трейд.pdf`
   (ожидается «НЕ ПОДПИСЫВАТЬ»: 100 % предоплата, валюта EUR, пени 0,01 %).
"""


def main():
    text = yaml.dump(APP_YAML, Dumper=base.LiteralDumper, allow_unicode=True,
                     sort_keys=False, width=120)
    OUT.write_text(text, encoding="utf-8")
    (base.ROOT / "dify" / "prompt_simple.md").write_text(prompt_md(), encoding="utf-8")
    print(f"OK: {OUT} ({len(text)} символов)")
    print(f"OK: {base.ROOT / 'dify' / 'prompt_simple.md'}")


if __name__ == "__main__":
    main()
