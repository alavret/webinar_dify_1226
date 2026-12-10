# -*- coding: utf-8 -*-
"""Генератор импортируемых Dify DSL (YAML) для Сценария 2 — Корпоративный RAG.

Собирает два Chatflow-приложения (DSL version 0.7.0, Dify 1.19+):
1. dify/app_rag_simple.yml   — упрощённый (4 узла) для демонстрации на вебинаре:
       Start → 1. Поиск в базе знаний → 2. Ответ ассистента → Answer
2. dify/app_rag_extended.yml — расширенный (10 узлов) для продакшена и гайда:
       Start
         → 1. Переформулировка запроса (LLM + память диалога)
         → 1b. Нормализация запроса (Python: очистка <think>, fallback на sys.query)
         → 2. Гибридный поиск + Rerank (Knowledge Retrieval: bge-m3 + bge-reranker-v2-m3)
         → 3. Фильтрация и сборка контекста (Python: порог score, дедупликация, источники)
         → 4. Источники найдены? (IF/ELSE)
             ├─ ELSE → 4b. Нет в базе знаний (честный отказ + контакты, 0 токенов LLM)
             └─ IF   → 5. Синтез ответа со ссылками (LLM, temperature=0)
                     → 6. Форматирование и список документов (Python)
                     → 7. Answer

Запуск:
    python build/build_dsl_rag.py
"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DIFY_DIR = ROOT / "dify"
OUT_SIMPLE = DIFY_DIR / "app_rag_simple.yml"
OUT_EXTENDED = DIFY_DIR / "app_rag_extended.yml"

# ─────────────────────────────────────────────────────────────────────────────
# Константы моделей MWS Model Hub (как настроено в Dify)
# ─────────────────────────────────────────────────────────────────────────────

PROVIDER_ID = "langgenius/openai_api_compatible/openai_api_compatible"
LLM_MODEL = "qwen3-6-35b-a3b"
RERANK_MODEL = "bge-reranker-v2-m3"

PLUGIN_DEPENDENCY = {
    "current_identifier": None,
    "type": "marketplace",
    "value": {
        "marketplace_plugin_unique_identifier": (
            "langgenius/openai_api_compatible:0.0.84"
            "@e9731496bc4713033b1b404649598497232745fd12dbc665fc7481704f55dce8"
        ),
        "version": None,
    },
}


def llm_model(name: str = LLM_MODEL, temperature: float = 0.0, max_tokens: int = 2048) -> dict:
    return {
        "provider": PROVIDER_ID,
        "name": name,
        "mode": "chat",
        "completion_params": {
            "temperature": temperature,
            "max_tokens": max_tokens,
            "enable_thinking": False,
        },
    }


def make_node(id_: str, data: dict, pos: tuple[int, int]) -> dict:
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


def make_edge(src: str, dst: str, src_types: dict[str, str], source_handle: str = "source") -> dict:
    return {
        "data": {
            "isInIteration": False,
            "sourceType": src_types[src],
            "targetType": src_types[dst],
        },
        "id": f"e-{src}-{dst}-{source_handle}",
        "source": src,
        "sourceHandle": source_handle,
        "target": dst,
        "targetHandle": "target",
        "type": "custom",
        "zIndex": 0,
    }


def base_features(opening: str, suggested: list[str], retriever_resource: bool = True) -> dict:
    return {
        "file_upload": {
            "allowed_file_extensions": [".JPG", ".JPEG", ".PNG", ".GIF", ".WEBP", ".SVG"],
            "allowed_file_types": ["image"],
            "allowed_file_upload_methods": ["local_file", "remote_url"],
            "enabled": False,
            "fileUploadConfig": {
                "audio_file_size_limit": 50,
                "batch_count_limit": 5,
                "file_size_limit": 15,
                "image_file_size_limit": 10,
                "video_file_size_limit": 100,
                "workflow_file_upload_limit": 10,
            },
            "number_limits": 3,
        },
        "opening_statement": opening,
        "retriever_resource": {"enabled": retriever_resource},
        "sensitive_word_avoidance": {"enabled": False},
        "speech_to_text": {"enabled": False},
        "suggested_questions": suggested,
        "suggested_questions_after_answer": {"enabled": True},
        "text_to_speech": {"enabled": False, "language": "", "voice": ""},
    }


# ─────────────────────────────────────────────────────────────────────────────
# ВАРИАНТ 1: УПРОЩЁННЫЙ RAG (4 узла, для вебинара)
# ─────────────────────────────────────────────────────────────────────────────

SIMPLE_SYSTEM = """Ты — внутренний корпоративный ассистент ООО «Вектор-Снаб».
Ты отвечаешь на вопросы сотрудников строго на основании фрагментов корпоративной базы знаний ниже.

ФРАГМЕНТЫ БАЗЫ ЗНАНИЙ:
{{#context#}}

ПРАВИЛА ОТВЕТА:
1. Используй ТОЛЬКО факты, числа, контакты, коды форм и регламенты из фрагментов выше.
2. Не додумывай правила, сроки, суммы и контакты, которых нет во фрагментах.
3. Если в предоставленных фрагментах нет ответа на вопрос, честно напиши:
   «В корпоративной базе знаний нет информации по этому вопросу. Рекомендую уточнить напрямую в профильном подразделении (ИТ Service Desk — доб. 1111, АХО — доб. 1200, HR — доб. 1305).»
4. Отвечай структурированно и кратко на русском языке: укажи пошаговые действия, нужную форму заявки, контакты ответственного и сроки, если они есть в документах.
5. Не выводи внутренние рассуждения и служебные теги — только готовый ответ сотруднику."""

SIMPLE_OPENING = (
    "Здравствуйте! Я корпоративный ассистент ООО «Вектор-Снаб».\n\n"
    "Отвечу по базе знаний компании: контакты сотрудников, ИТ-поддержка (VPN, ПО, печать), "
    "заказ оборудования, мебели, канцтоваров и оформление пропусков/парковки."
)

SIMPLE_SUGGESTED = [
    "Как заказать канцтовары и когда их выдают?",
    "При подключении к VPN возникает ошибка ERR-VPN-401 — что делать?",
    "Как оформить гостевой пропуск и парковку для клиента?",
    "Какой размер годовой премии в компании?",
]


def build_simple() -> dict:
    src_types = {
        "start": "start",
        "retrieve": "knowledge-retrieval",
        "llm_answer": "llm",
        "answer": "answer",
    }

    nodes = [
        make_node(
            "start",
            {
                "title": "Start",
                "type": "start",
                "variables": [],
            },
            (60, 300),
        ),
        make_node(
            "retrieve",
            {
                "title": "1. Поиск в базе знаний",
                "desc": "После импорта выберите созданную Базу знаний (6 PDF ООО «Вектор-Снаб»).",
                "type": "knowledge-retrieval",
                "dataset_ids": [],
                "query_variable_selector": ["sys", "query"],
                "query_attachment_selector": [],
                "retrieval_mode": "multiple",
                "multiple_retrieval_config": {
                    "top_k": 4,
                    "score_threshold": None,
                    "reranking_mode": "reranking_model",
                    "reranking_enable": True,
                    "reranking_model": {
                        "provider": PROVIDER_ID,
                        "model": RERANK_MODEL,
                    },
                },
                "metadata_filtering_mode": "disabled",
            },
            (360, 300),
        ),
        make_node(
            "llm_answer",
            {
                "title": "2. Ответ ассистента",
                "type": "llm",
                "model": llm_model(temperature=0.1, max_tokens=1500),
                "prompt_template": [
                    {"role": "system", "text": SIMPLE_SYSTEM},
                    {"role": "user", "text": "{{#sys.query#}}"},
                ],
                "context": {
                    "enabled": True,
                    "variable_selector": ["retrieve", "result"],
                },
                "vision": {"enabled": False, "configs": {"detail": "high", "variable_selector": []}},
                "memory": {
                    "query_prompt_template": "",
                    "role_prefix": {"assistant": "", "user": ""},
                    "window": {"enabled": False, "size": 6},
                },
                "structured_output_enabled": False,
                "structured_output": None,
                "error_strategy": "default-value",
                "default_value": [
                    {
                        "key": "text",
                        "type": "string",
                        "value": "Сервис временно не смог сформировать ответ. Попробуйте повторить запрос.",
                    }
                ],
            },
            (680, 300),
        ),
        make_node(
            "answer",
            {
                "title": "Answer",
                "type": "answer",
                "variables": [],
                "answer": "{{#llm_answer.text#}}",
            },
            (1000, 300),
        ),
    ]

    edges = [
        make_edge("start", "retrieve", src_types),
        make_edge("retrieve", "llm_answer", src_types),
        make_edge("llm_answer", "answer", src_types),
    ]

    return {
        "app": {
            "description": (
                "Упрощённый RAG-чатбот для вебинара: Start → Поиск в БЗ (bge-m3 + bge-reranker-v2-m3) "
                "→ LLM (qwen3-6-35b-a3b) → Answer."
            ),
            "icon": "📚",
            "icon_background": "#D1FADF",
            "mode": "advanced-chat",
            "name": "Корпоративный RAG — простой вариант",
            "use_icon_as_answer_icon": False,
        },
        "dependencies": [PLUGIN_DEPENDENCY],
        "kind": "app",
        "version": "0.7.0",
        "workflow": {
            "conversation_variables": [],
            "environment_variables": [],
            "features": base_features(SIMPLE_OPENING, SIMPLE_SUGGESTED, retriever_resource=True),
            "graph": {
                "edges": edges,
                "nodes": nodes,
                "viewport": {"x": 40, "y": 40, "zoom": 0.9},
            },
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# ВАРИАНТ 2: РАСШИРЕННЫЙ RAG (10 узлов, production-ready для гайда)
# ─────────────────────────────────────────────────────────────────────────────

REWRITE_SYSTEM = """Ты — модуль подготовки поискового запроса для корпоративной базы знаний ООО «Вектор-Снаб».
База знаний содержит 3 раздела:
1) Справочник сотрудников, оргструктура, отпуска, командировки, гибридный график;
2) ИТ-поддержка: учётные записи, 2FA, VPN (WireGuard/OpenVPN), почта, установка ПО, печать/МФУ, переговорные;
3) АХО: заказ оборудования, мебели, канцтоваров, пропуска СКУД, гости, парковка.

ТВОЯ ЗАДАЧА:
Преобразовать последнее сообщение пользователя (с учётом истории диалога, если это уточняющий вопрос)
в один самодостаточный, точный поисковый запрос на русском языке для гибридного поиска (вектор + BM25).

ПРАВИЛА:
1. Если вопрос уже самодостаточный — оставь его смысл почти без изменений, убери лишние вводные слова.
2. Если вопрос ссылается на контекст («а сколько ждать?», «кто это согласует?», «а если потерял?») —
   подставь конкретный объект из истории диалога.
3. ОБЯЗАТЕЛЬНО сохраняй дословно все коды ошибок, артикулы, номера форм, порты, фамилии и названия
   (например: ERR-VPN-401, ERR-VPN-504, ERR-MAIL-421, C6000, TK-8345, AHO-EQ, AHO-FURN, AHO-STAT,
   AHO-GUEST, IT-SW, М-15, Follow-Me, WireGuard).
4. Не отвечай на сам вопрос и не придумывай факты.
5. Верни ТОЛЬКО одну строку поискового запроса без кавычек, без пояснений и без тегов <think>."""

CODE_CLEAN_QUERY = r'''import re

THINK_RE = re.compile(r"<think(?:ing)?[^>]*>.*?(?:</think(?:ing)?>|$)", re.S | re.I)
PREFIX_RE = re.compile(r"^(?:поисковый\s+запрос|запрос|query)\s*[:\-—]\s*", re.I)


def main(rewritten: str, original_query: str) -> dict:
    """Очищает переформулированный запрос от <think>, кавычек и мусора; при сбое откатывается на исходный."""
    orig = (original_query or "").strip()
    text = THINK_RE.sub(" ", rewritten or "").strip()
    # Берём первую непустую строку
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    q = lines[0] if lines else ""
    q = PREFIX_RE.sub("", q).strip()
    q = q.strip('"' + "'" + '«»` ')
    q = re.sub(r"\s+", " ", q).strip()

    # Защита от слишком короткого или слишком длинного/сломанного вывода
    if len(q) < 3 or len(q) > 400:
        q = orig

    return {"query": q or orig}
'''

CODE_FILTER_CTX = '''import json
import re

MIN_SCORE = 0.30
MAX_CHUNKS = 6
MAX_CHARS_PER_CHUNK = 2200


def _extract_meta(item):
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    doc_name = (
        meta.get("document_name")
        or item.get("title")
        or meta.get("title")
        or meta.get("dataset_name")
        or "Документ базы знаний"
    )
    score = meta.get("score")
    if score is None:
        score = item.get("score")
    try:
        score_val = float(score) if score is not None else None
    except (TypeError, ValueError):
        score_val = None
    content = (item.get("content") or meta.get("content") or "").strip()
    page = meta.get("page")
    dataset_id = meta.get("dataset_id")
    document_id = meta.get("document_id")
    return str(doc_name).strip(), score_val, content, page, dataset_id, document_id


def _doc_url(dataset_id, document_id):
    """Ссылка на документ в консоли Dify — тот же адрес, что и в попапе цитат."""
    if dataset_id and document_id:
        return f"/datasets/{dataset_id}/documents/{document_id}"
    return ""


def main(results: list) -> dict:
    """Фильтрует чанки по порогу, дедуплицирует и собирает контекст, список источников и карту ссылок."""
    empty = {
        "found": False,
        "chunks_count": 0,
        "max_score": 0.0,
        "context_text": "",
        "sources_md": "",
        "sources_links": "{}",
    }
    if not isinstance(results, list) or not results:
        return empty

    kept = []
    seen_fingerprints = set()

    for raw in results:
        if not isinstance(raw, dict):
            continue
        doc_name, score_val, content, page, dataset_id, document_id = _extract_meta(raw)
        if not content:
            continue
        # Если reranker/retriever вернул score — отсекаем шум ниже порога
        if score_val is not None and score_val < MIN_SCORE:
            continue
        fp = re.sub(r"\\s+", " ", content[:180].lower())
        if fp in seen_fingerprints:
            continue
        seen_fingerprints.add(fp)
        kept.append((doc_name, score_val, content[:MAX_CHARS_PER_CHUNK], page, dataset_id, document_id))

    # Сортируем по убыванию score (если score есть)
    kept.sort(key=lambda x: (x[1] is not None, x[1] or 0.0), reverse=True)
    kept = kept[:MAX_CHUNKS]

    if not kept:
        return empty

    # Нумеруем ИСТОЧНИКИ (документы), а не чанки: [Источник N] всегда указывает на документ N.
    doc_numbers = {}
    doc_order = []
    doc_best = {}

    blocks = []
    for doc_name, score_val, content, page, dataset_id, document_id in kept:
        if doc_name not in doc_numbers:
            doc_numbers[doc_name] = len(doc_numbers) + 1
            doc_order.append((doc_name, _doc_url(dataset_id, document_id)))
            doc_best[doc_name] = score_val
        elif score_val is not None and (doc_best.get(doc_name) is None or score_val > doc_best[doc_name]):
            doc_best[doc_name] = score_val

        n = doc_numbers[doc_name]
        page_str = f", стр. {page}" if page else ""
        score_str = f", релевантность {score_val:.2f}" if score_val is not None else ""
        blocks.append(f"[Источник {n}: {doc_name}{page_str}{score_str}]\\n{content}")

    source_lines = []
    links = {}
    for doc_name, url in doc_order:
        n = doc_numbers[doc_name]
        best = doc_best.get(doc_name)
        score_note = f" (макс. релевантность: {best:.2f})" if best is not None else ""
        source_lines.append(f"{n}. {doc_name}{score_note}")
        # Карта «номер источника → ссылка на документ»: по ней format_answer отличает
        # реальные источники от номеров, которые модель придумала сама.
        links[str(n)] = url or ""

    scores = [x[1] for x in kept if x[1] is not None]
    max_score = round(max(scores), 4) if scores else 1.0

    return {
        "found": True,
        "chunks_count": len(kept),
        "max_score": max_score,
        "context_text": "\\n\\n---\\n\\n".join(blocks),
        "sources_md": "\\n".join(source_lines),
        "sources_links": json.dumps(links, ensure_ascii=False),
    }
'''

ANSWER_NOT_FOUND = """В корпоративной базе знаний ООО «Вектор-Снаб» не найдено релевантных документов по вашему запросу.

Я не угадываю правила и не придумываю регламенты — чтобы получить точный ответ, обратитесь напрямую в профильное подразделение:

| Тема вопроса | Подразделение / контакт | Телефон / канал |
|---|---|---|
| Учётные записи, VPN, ПО, техника, печать | ИТ Service Desk | доб. **1111**, `servicedesk@vektor-snab.ru`, портал `help.vektor-snab.ru` |
| Информационная безопасность, доступы | Отдел ИБ (Кузнецов Д.В.) | доб. **1150**, `sec@vektor-snab.ru` |
| Оборудование, мебель, канцтовары, пропуска, парковка | АХО (Морозова О.И.) | доб. **1200**, `aho@vektor-snab.ru`, каб. 402 |
| Отпуска, справки, компенсации, кадры | Отдел персонала (Волкова Н.П.) | доб. **1305**, `hr@vektor-snab.ru`, каб. 412 |
| Командировки, авансовые отчёты, выплаты | Бухгалтерия (Зайцева И.А.) | доб. **1320**, `buh@vektor-snab.ru`, каб. 415 |

Если вопрос относится к внутренним регламентам (ИТ, АХО, кадры, справочник сотрудников), попробуйте уточнить формулировку или указать код ошибки / название заявки."""

SYNTH_SYSTEM = """Ты — корпоративный RAG-ассистент ООО «Вектор-Снаб».
Ты отвечаешь на вопросы сотрудников СТРОГО по проверенным фрагментам из базы знаний.

ЖЕСТКИЕ ПРАВИЛА (НАРУШАТЬ НЕЛЬЗЯ):
1. Опирайся ТОЛЬКО на переданные ниже фрагменты. Каждый фрагмент начинается заголовком
   `[Источник N: имя файла, ...]`. Любые суммы, сроки, контакты, коды ошибок, номера кабинетов
   и формы заявок бери строго из текста фрагментов.
2. Номера источников бери ТОЛЬКО из этих заголовков. Если в контексте один источник — во всём
   ответе используй только `[Источник 1]`. Никогда не придумывай номера, которых нет в заголовках,
   и не нумеруй пункты своего ответа как источники.
3. Если вопрос состоит из нескольких частей и по одной из частей в источниках НЕТ информации —
   честно ответь на найденную часть и отдельно напиши: «По части вопроса о <...> информации в базе знаний нет».
4. Если переданные источники вообще не содержат ответа на вопрос — НЕ фантазируй, прямо напиши,
   что в найденных документах нет ответа на этот вопрос, и укажи, к какому подразделению обратиться.
5. Форматируй ответ на русском языке ясно и практично: короткий прямой ответ + нумерованные шаги
   или таблица (если уместно).
6. Не добавляй в конце собственный раздел «Использованные документы» — он добавится автоматически.
7. Не выводи рассуждения, теги <think> и служебные комментарии — только готовый ответ."""

SYNTH_USER = """ВОПРОС СОТРУДНИКА:
{{#sys.query#}}

ПЕРЕФОРМУЛИРОВАННЫЙ ПОИСКОВЫЙ ЗАПРОС:
{{#clean_query.query#}}

НАЙДЕННЫЕ ФРАГМЕНТЫ БАЗЫ ЗНАНИЙ:
{{#filter_ctx.context_text#}}"""

CODE_FORMAT_ANSWER = '''import json
import re

THINK_RE = re.compile(r"<think(?:ing)?[^>]*>.*?(?:</think(?:ing)?>|$)", re.S | re.I)
SRC_RE = re.compile(r"\\[([^\\[\\]]*?Источник[^\\[\\]]*?)\\]")


def _valid_numbers(sources_md: str, sources_links: str) -> set:
    """Номера источников, которые реально есть в контексте (по карте ссылок или по списку)."""
    numbers = set()
    if sources_links:
        try:
            loaded = json.loads(sources_links)
            if isinstance(loaded, dict):
                numbers = {str(k) for k in loaded}
        except (ValueError, TypeError):
            numbers = set()
    if not numbers and sources_md:
        numbers = set(re.findall(r"^\\s*(\\d+)\\.", sources_md, re.M))
    return numbers


def _clean_markers(answer_text: str, valid: set) -> str:
    """Оставляет [Источник N] только для реально найденных документов."""
    def repl(match):
        found = []
        for num in re.findall(r"Источник\\s*(\\d+)", match.group(1)):
            if num in valid and num not in found:
                found.append(num)
        return " ".join(f"[Источник {n}]" for n in found)

    text = SRC_RE.sub(repl, answer_text)
    text = re.sub(r"[ \\t]+([.,;:!?])", r"\\1", text)
    text = re.sub(r"(?<!\\.)\\.\\.(?!\\.)", ".", text)
    text = re.sub(r"[ \\t]{2,}", " ", text)
    text = re.sub(r"\\n{3,}", "\\n\\n", text)
    return text.strip()


def main(answer_text: str, sources_md: str, search_query: str, sources_links: str = "") -> dict:
    """Чистит  thinking, вырезает ссылки на несуществующие источники и прикладывает список документов."""
    clean = THINK_RE.sub("", answer_text or "").strip()
    if not clean:
        clean = "Не удалось сформировать ответ. Попробуйте повторить запрос."

    clean = _clean_markers(clean, _valid_numbers(sources_md, sources_links))

    footer_parts = []
    if sources_md and sources_md.strip():
        footer_parts.append(
            "---\\n**Использованные документы базы знаний:**\\n" + sources_md.strip()
        )
    if search_query and search_query.strip():
        footer_parts.append(f"*Поисковый запрос: «{search_query.strip()}»*")

    final_text = clean + ("\\n\\n" + "\\n\\n".join(footer_parts) if footer_parts else "")
    return {"final_text": final_text}
'''

EXTENDED_OPENING = (
    "Здравствуйте! Я корпоративный RAG-ассистент ООО «Вектор-Снаб» (расширенная версия).\n\n"
    "Умею учитывать контекст диалога, искать по точным кодам ошибок и регламентам "
    "(`bge-m3` + `bge-reranker-v2-m3`), указывать источники и честно сообщать, если данных нет в базе."
)

EXTENDED_SUGGESTED = [
    "У меня ошибка ERR-VPN-401 при подключении к WireGuard — как исправить?",
    "Хочу заказать второй монитор за 32 000 руб. — с кем согласовывать и какая форма?",
    "К нам завтра едет клиент на машине, нужно оформить пропуск и парковку — к кому идти?",
    "Какой размер годовой премии и как получить SSH к продовой БД?",
]


def build_extended() -> dict:
    src_types = {
        "start": "start",
        "rewrite": "llm",
        "clean_query": "code",
        "retrieve": "knowledge-retrieval",
        "filter_ctx": "code",
        "guard_found": "if-else",
        "answer_not_found": "answer",
        "synthesize": "llm",
        "format_answer": "code",
        "answer": "answer",
    }

    nodes = [
        make_node(
            "start",
            {
                "title": "Start",
                "type": "start",
                "variables": [],
            },
            (60, 320),
        ),
        make_node(
            "rewrite",
            {
                "title": "1. Переформулировка запроса",
                "desc": "Разрешает местоимения и уточнения из истории диалога, сохраняя коды ошибок и формы.",
                "type": "llm",
                "model": llm_model(temperature=0.0, max_tokens=200),
                "prompt_template": [
                    {"role": "system", "text": REWRITE_SYSTEM},
                ],
                "context": {"enabled": False, "variable_selector": []},
                "vision": {"enabled": False, "configs": {"detail": "high", "variable_selector": []}},
                "memory": {
                    "query_prompt_template": (
                        "Текущее сообщение сотрудника: {{#sys.query#}}\n"
                        "Сформируй один самодостаточный поисковый запрос:"
                    ),
                    "role_prefix": {"assistant": "", "user": ""},
                    "window": {"enabled": True, "size": 6},
                },
                "structured_output_enabled": False,
                "structured_output": None,
                "error_strategy": "default-value",
                "default_value": [{"key": "text", "type": "string", "value": ""}],
            },
            (350, 320),
        ),
        make_node(
            "clean_query",
            {
                "title": "1b. Нормализация запроса",
                "desc": "Удаляет теги <think>/кавычки и откатывается на исходный sys.query при сбое.",
                "type": "code",
                "code_language": "python3",
                "code": CODE_CLEAN_QUERY,
                "variables": [
                    {"variable": "rewritten", "value_selector": ["rewrite", "text"]},
                    {"variable": "original_query", "value_selector": ["sys", "query"]},
                ],
                "outputs": {
                    "query": {"type": "string", "children": None},
                },
            },
            (640, 320),
        ),
        make_node(
            "retrieve",
            {
                "title": "2. Гибридный поиск + Rerank",
                "desc": "После импорта привяжите Базу знаний (Hybrid Search: bge-m3 + BM25, Rerank: bge-reranker-v2-m3).",
                "type": "knowledge-retrieval",
                "dataset_ids": [],
                "query_variable_selector": ["clean_query", "query"],
                "query_attachment_selector": [],
                "retrieval_mode": "multiple",
                "multiple_retrieval_config": {
                    "top_k": 6,
                    "score_threshold": 0.35,
                    "reranking_mode": "reranking_model",
                    "reranking_enable": True,
                    "reranking_model": {
                        "provider": PROVIDER_ID,
                        "model": RERANK_MODEL,
                    },
                },
                "metadata_filtering_mode": "disabled",
            },
            (930, 320),
        ),
        make_node(
            "filter_ctx",
            {
                "title": "3. Фильтр и сборка контекста",
                "desc": "Отсекает шум (score < 0.30), дедуплицирует чанки, нумерует источники по документам и собирает карту ссылок на них.",
                "type": "code",
                "code_language": "python3",
                "code": CODE_FILTER_CTX,
                "variables": [
                    {"variable": "results", "value_selector": ["retrieve", "result"]},
                ],
                "outputs": {
                    "found": {"type": "boolean", "children": None},
                    "chunks_count": {"type": "number", "children": None},
                    "max_score": {"type": "number", "children": None},
                    "context_text": {"type": "string", "children": None},
                    "sources_md": {"type": "string", "children": None},
                    "sources_links": {"type": "string", "children": None},
                },
            },
            (1220, 320),
        ),
        make_node(
            "guard_found",
            {
                "title": "4. Источники найдены?",
                "desc": "Если релевантных фрагментов нет — сразу честный ответ без вызова LLM.",
                "type": "if-else",
                "cases": [
                    {
                        "case_id": "true",
                        "logical_operator": "and",
                        "conditions": [
                            {
                                "id": "cond-found",
                                "comparison_operator": "=",
                                "value": True,
                                "varType": "boolean",
                                "variable_selector": ["filter_ctx", "found"],
                            }
                        ],
                    }
                ],
                "_targetBranches": [
                    {"id": "true", "name": "IF"},
                    {"id": "false", "name": "ELSE"},
                ],
            },
            (1510, 320),
        ),
        make_node(
            "answer_not_found",
            {
                "title": "4b. Нет в базе знаний",
                "type": "answer",
                "variables": [],
                "answer": ANSWER_NOT_FOUND,
            },
            (1820, 520),
        ),
        make_node(
            "synthesize",
            {
                "title": "5. Синтез ответа со ссылками",
                "desc": "Строгий ответ по отфильтрованным источникам. Context включён — Dify сам строит нативные цитаты (CITATIONS).",
                "type": "llm",
                "model": llm_model(temperature=0.0, max_tokens=2048),
                "prompt_template": [
                    {"role": "system", "text": SYNTH_SYSTEM},
                    {"role": "user", "text": SYNTH_USER},
                ],
                "context": {"enabled": True, "variable_selector": ["retrieve", "result"]},
                "vision": {"enabled": False, "configs": {"detail": "high", "variable_selector": []}},
                "memory": {
                    "query_prompt_template": "",
                    "role_prefix": {"assistant": "", "user": ""},
                    "window": {"enabled": False, "size": 6},
                },
                "structured_output_enabled": False,
                "structured_output": None,
                "error_strategy": "default-value",
                "default_value": [
                    {
                        "key": "text",
                        "type": "string",
                        "value": "Модель не смогла сформировать ответ. Попробуйте повторить запрос.",
                    }
                ],
            },
            (1820, 160),
        ),
        make_node(
            "format_answer",
            {
                "title": "6. Форматирование и источники",
                "desc": "Чистит  thinking, вырезает [Источник N] для несуществующих документов и прикладывает список источников.",
                "type": "code",
                "code_language": "python3",
                "code": CODE_FORMAT_ANSWER,
                "variables": [
                    {"variable": "answer_text", "value_selector": ["synthesize", "text"]},
                    {"variable": "sources_md", "value_selector": ["filter_ctx", "sources_md"]},
                    {"variable": "search_query", "value_selector": ["clean_query", "query"]},
                    {"variable": "sources_links", "value_selector": ["filter_ctx", "sources_links"]},
                ],
                "outputs": {
                    "final_text": {"type": "string", "children": None},
                },
            },
            (2120, 160),
        ),
        make_node(
            "answer",
            {
                "title": "7. Answer",
                "type": "answer",
                "variables": [],
                "answer": "{{#format_answer.final_text#}}",
            },
            (2410, 160),
        ),
    ]

    edges = [
        make_edge("start", "rewrite", src_types),
        make_edge("rewrite", "clean_query", src_types),
        make_edge("clean_query", "retrieve", src_types),
        make_edge("retrieve", "filter_ctx", src_types),
        make_edge("filter_ctx", "guard_found", src_types),
        make_edge("guard_found", "synthesize", src_types, source_handle="true"),
        make_edge("guard_found", "answer_not_found", src_types, source_handle="false"),
        make_edge("synthesize", "format_answer", src_types),
        make_edge("format_answer", "answer", src_types),
    ]

    return {
        "app": {
            "description": (
                "Расширенный корпоративный RAG для ООО «Вектор-Снаб»: переформулировка с памятью диалога, "
                "гибридный поиск + bge-reranker-v2-m3, фильтр по порогу score (защита от галлюцинаций) "
                "и гарантированные ссылки на документы."
            ),
            "icon": "🧭",
            "icon_background": "#D1E9FF",
            "mode": "advanced-chat",
            "name": "Корпоративный RAG — расширенный",
            "use_icon_as_answer_icon": False,
        },
        "dependencies": [PLUGIN_DEPENDENCY],
        "kind": "app",
        "version": "0.7.0",
        "workflow": {
            "conversation_variables": [],
            "environment_variables": [],
            "features": base_features(EXTENDED_OPENING, EXTENDED_SUGGESTED, retriever_resource=True),
            "graph": {
                "edges": edges,
                "nodes": nodes,
                "viewport": {"x": 40, "y": 40, "zoom": 0.75},
            },
        },
    }


def write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=110)
    path.write_text(text, encoding="utf-8")
    n_nodes = len(data["workflow"]["graph"]["nodes"])
    n_edges = len(data["workflow"]["graph"]["edges"])
    print(f"OK: {path.relative_to(ROOT)} ({n_nodes} узлов, {n_edges} рёбер, {len(text)} байт)")


def main() -> None:
    write_yaml(OUT_SIMPLE, build_simple())
    write_yaml(OUT_EXTENDED, build_extended())


if __name__ == "__main__":
    main()
