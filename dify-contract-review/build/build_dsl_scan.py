# -*- coding: utf-8 -*-
"""Собирает универсальный вариант приложения с распознаванием многостраничных скан-PDF и картинок.

Отличия от dify/app_contract_review.yml (см. build_dsl.py):
  * в Start оставлен ровно один входной параметр — contract_file (PDF, DOCX, TXT/MD/RTF/HTML
    или изображение PNG/JPG/WEBP/TIFF);
  * сначала Document Extractor пытается прочитать текстовый слой (PDF с текстом, DOCX, TXT...);
  * если текстовый слой пустой или нечитаемый, узел file_kind различает тип файла:
      - PDF → плагин kalochin/pdf_process (инструмент pdf_to_png) рендерит каждую страницу PDF
        в PNG-изображение, затем Итерация отправляет каждую страницу в vision-модель отдельным
        вызовом, а join_pages склеивает распознанный текст;
      - изображение (PNG/JPG/WEBP/TIFF) → узел vision_image напрямую передаёт картинку в
        vision-модель;
      - прочие нечитаемые файлы → идут в общую проверку и честно отдают «Не удалось прочитать».
Запуск: uv run --with pyyaml python build/build_dsl_scan.py
"""
import copy
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_dsl as base  # noqa: E402

OUT = base.ROOT / "dify" / "app_contract_review_scan.yml"

# ─────────────────────────────────────────────────────────────────────────────
# Плагин конвертации PDF → PNG (Dify Marketplace: kalochin/pdf_process)
# ─────────────────────────────────────────────────────────────────────────────

PDF_PROCESS_PLUGIN_ID = "kalochin/pdf_process"
PDF_PROCESS_PROVIDER_ID = "kalochin/pdf_process/pdf_process"
PDF_PROCESS_UNIQUE_ID = (
    "kalochin/pdf_process:1.0.0@052e5c10b080c86e949055c64575647737c2e14947b0b1bc87a44d1c6ed0f1de"
)
PDF_PROCESS_DEPENDENCY = {
    "current_identifier": None,
    "type": "marketplace",
    "value": {
        "marketplace_plugin_unique_identifier": PDF_PROCESS_UNIQUE_ID,
        "version": None,
    },
}

ALLOWED_EXTENSIONS = [
    "pdf", "docx", "doc", "txt", "md", "rtf", "html", "htm",
    "jpg", "jpeg", "png", "webp", "tif", "tiff",
]

# ─────────────────────────────────────────────────────────────────────────────
# Промпты ветки скана и упрощённые пользовательские промпты (без лишних полей Start)
# ─────────────────────────────────────────────────────────────────────────────

PAGE_VISION_SYSTEM = base.VISION_SYSTEM.split("\nФОРМАТ ОТВЕТА:")[0].rstrip()

PAGE_USER = """Перед тобой одна страница договора поставки — страница № {{#iteration_pages.index#}} (нумерация с 0).

Распознай её дословно по правилам из системного сообщения. Верни только текст этой страницы,
без заголовка «Страница N» и без своих комментариев. Если на странице нет текста (пустой бланк,
оборотная сторона, плохое качество) — верни пустую строку."""

IMAGE_USER = """Перед тобой изображение страницы договора поставки (скан или фотография).

Распознай весь текст на изображении дословно по правилам из системного сообщения, включая
нумерацию пунктов, числа, штампы, оттиски печатей и рукописные правки.

Верни только текст документа без своих комментариев. Если текст не читается — верни пустую строку."""

PAGES_JOIN = '''def main(pages: list) -> dict:
    """Склеивает распознанные страницы в один текст с разделителями."""
    chunks = []
    for i, page in enumerate(pages or [], start=1):
        text = page.strip() if isinstance(page, str) else ""
        if not text:
            chunks.append(f"=== Страница {i}: не читается ===")
        else:
            chunks.append(f"=== Страница {i} ===\\n{text}")
    return {
        "text": "\\n\\n".join(chunks),
        "pages": len(chunks),
        "empty_pages": sum(1 for c in chunks if "не читается" in c),
    }
'''

EXTRACT_USER_SIMPLE = """Разбери договор поставки и верни структуру согласно схеме.

ТЕКСТ ДОГОВОРА:
\"\"\"
{{#merge_text.output#}}
\"\"\""""

COMPLIANCE_USER_SIMPLE = """Проверь договор по Политике ПЗ-2026.

МЕТА ДОГОВОРА И УСЛОВИЯ (JSON от узла «7. Условия договора» — черновик, может быть неполным):
{{#parse_clauses.json#}}

ПОЛНЫЙ ТЕКСТ ДОГОВОРА (главный источник истины — проверяй наличие условий по нему):
\"\"\"
{{#merge_text.output#}}
\"\"\"

Режим проверки: строгий"""

REPORT_USER_SIMPLE = """Сформируй заключение.

Режим проверки: строгий
Нужен протокол разногласий: да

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

ANSWER_BAD_TEXT = """⚠️ **Не удалось прочитать документ.**

Из файла извлечено {{#text_check.chars#}} символов — этого мало для договора поставки.

Что проверить:
1. Если это **многостраничный скан-PDF** — убедитесь, что в Dify установлен плагин
   **PDF Process** (`kalochin/pdf_process`, инструмент `pdf_to_png`), который переводит
   страницы PDF в PNG-изображения для vision-модели.
2. Если это **фото или скан** — проверьте, что текст на изображении читаемый (рекомендуется
   разрешение от 150 dpi, без сильного смаза и обрезанных краёв).
3. Если это **DOCX / текстовый документ** — убедитесь, что файл не повреждён и не защищён
   паролем (попробуйте пересохранить и загрузить заново)."""

# ─────────────────────────────────────────────────────────────────────────────
# Сборка графа
# ─────────────────────────────────────────────────────────────────────────────


def raw_node(id_, data, pos, **extra):
    """Узел со всеми полями, которые Dify пишет в экспорте (итерации, вложенные узлы, tool)."""
    pos_abs = extra.pop("positionAbsolute", {"x": pos[0], "y": pos[1]})
    n = {
        "data": {"desc": "", "selected": False, **data},
        "height": extra.pop("height", 100),
        "id": id_,
        "position": {"x": pos[0], "y": pos[1]},
        "positionAbsolute": pos_abs,
        "selected": False,
        "sourcePosition": "right",
        "targetPosition": "left",
        "type": extra.pop("type", "custom"),
        "width": extra.pop("width", 244),
        **extra,
    }
    return n


def build():
    nodes = {n["id"]: n for n in copy.deepcopy(base.NODES)}

    # 1. Упрощённый Start: только один параметр — файл договора
    nodes["start"]["data"]["variables"] = [{
        "label": "Файл договора",
        "variable": "contract_file",
        "type": "file",
        "required": True,
        "max_length": 15,
        "number_limits": 1,
        "allowed_file_types": ["document", "image"],
        "allowed_file_extensions": list(ALLOWED_EXTENSIONS),
        "allowed_file_upload_methods": ["local_file", "remote_url"],
        "allowed_upload_methods": ["local_file", "remote_url"],
    }]

    nodes["docs_extract"]["data"]["title"] = "1. Извлечение текста (PDF/DOCX/TXT)"

    # 2. Убираем ссылки на удалённые параметры Start из промптов и узла risk_score
    nodes["extract_clauses"]["data"]["prompt_template"] = base.prompt([
        ("system", base.EXTRACT_SYSTEM),
        ("user", EXTRACT_USER_SIMPLE),
    ])
    nodes["compliance_check"]["data"]["prompt_template"] = base.prompt([
        ("system", base.COMPLIANCE_SYSTEM),
        ("user", COMPLIANCE_USER_SIMPLE),
    ])
    nodes["risk_score"]["data"]["variables"] = [
        {"variable": "compliance_json", "value_selector": ["verify_findings", "compliance_json"]},
    ]
    nodes["report"]["data"]["prompt_template"] = base.prompt([
        ("system", base.REPORT_SYSTEM),
        ("user", REPORT_USER_SIMPLE),
    ])

    # 3. Вместо одного vision-узла — универсальная ветка:
    #    PDF → pdf_to_png → iteration_pages (page_vision) → join_pages
    #    Image → vision_image
    #    Else → merge_text (уйдёт в text_check → answer_bad_text)
    del nodes["vision_extract"]

    nodes["file_kind"] = raw_node("file_kind", {
        "title": "3b. PDF или изображение?",
        "type": "if-else",
        "cases": [
            {
                "case_id": "true",
                "logical_operator": "or",
                "conditions": [
                    {
                        "id": "cond-pdf-ext",
                        "comparison_operator": "is",
                        "value": ".pdf",
                        "varType": "string",
                        "variable_selector": ["start", "contract_file", "extension"],
                    },
                    {
                        "id": "cond-pdf-ext-upper",
                        "comparison_operator": "is",
                        "value": ".PDF",
                        "varType": "string",
                        "variable_selector": ["start", "contract_file", "extension"],
                    },
                    {
                        "id": "cond-pdf-ext-nodot",
                        "comparison_operator": "is",
                        "value": "pdf",
                        "varType": "string",
                        "variable_selector": ["start", "contract_file", "extension"],
                    },
                    {
                        "id": "cond-pdf-mime",
                        "comparison_operator": "is",
                        "value": "application/pdf",
                        "varType": "string",
                        "variable_selector": ["start", "contract_file", "mime_type"],
                    },
                ],
            },
            {
                "case_id": "is_image",
                "logical_operator": "or",
                "conditions": [
                    {
                        "id": "cond-img-type",
                        "comparison_operator": "is",
                        "value": "image",
                        "varType": "string",
                        "variable_selector": ["start", "contract_file", "type"],
                    },
                    {
                        "id": "cond-img-mime",
                        "comparison_operator": "start with",
                        "value": "image/",
                        "varType": "string",
                        "variable_selector": ["start", "contract_file", "mime_type"],
                    },
                ],
            },
        ],
        "_targetBranches": [
            {"id": "true", "name": "IF"},
            {"id": "is_image", "name": "ELIF"},
            {"id": "false", "name": "ELSE"},
        ],
    }, (1260, 160))

    nodes["pdf_to_png"] = raw_node("pdf_to_png", {
        "title": "3c. PDF → PNG (страницы)",
        "type": "tool",
        "provider_id": PDF_PROCESS_PROVIDER_ID,
        "provider_name": PDF_PROCESS_PROVIDER_ID,
        "provider_type": "builtin",
        "plugin_id": PDF_PROCESS_PLUGIN_ID,
        "plugin_unique_identifier": PDF_PROCESS_UNIQUE_ID,
        "tool_name": "pdf_to_png",
        "tool_label": "PDF to PNG Converter",
        "tool_node_version": "2",
        "tool_configurations": {},
        "tool_parameters": {
            "pdf_content": {
                "type": "variable",
                "value": ["start", "contract_file"],
            },
            "zoom": {
                "type": "constant",
                "value": 2,
            },
        },
        "error_strategy": "default-value",
        "default_value": [
            {"key": "files", "type": "array[file]", "value": []},
            {"key": "text", "type": "string", "value": ""},
            {"key": "json", "type": "array[object]", "value": []},
        ],
    }, (1560, 60))

    iter_x, iter_y = 1880, 20
    nodes["iteration_pages"] = raw_node("iteration_pages", {
        "title": "3d. Каждая страница — отдельно",
        "type": "iteration",
        "iterator_selector": ["pdf_to_png", "files"],
        "iterator_input_type": "array[file]",
        "output_selector": ["page_vision", "text"],
        "output_type": "array[string]",
        "is_parallel": True,
        "parallel_nums": 3,
        "error_handle_mode": "continue-on-error",
        "flatten_output": True,
        "start_node_id": "iteration_pagesstart",
        "height": 178,
        "width": 388,
    }, (iter_x, iter_y), width=388, height=178, zIndex=1)

    nodes["iteration_pagesstart"] = raw_node("iteration_pagesstart", {
        "title": "",
        "type": "iteration-start",
        "isInIteration": True,
    }, (24, 68),
        positionAbsolute={"x": iter_x + 24, "y": iter_y + 68},
        type="custom-iteration-start", width=44, height=48,
        parentId="iteration_pages", draggable=False, selectable=False, zIndex=1002)

    nodes["page_vision"] = raw_node("page_vision", {
        "title": "Прочитать страницу",
        "type": "llm",
        "isInIteration": True,
        "iteration_id": "iteration_pages",
        "model": base.llm_model(temperature=0.0, max_tokens=4000),
        "prompt_template": base.prompt([("system", PAGE_VISION_SYSTEM), ("user", PAGE_USER)]),
        "context": {"enabled": False, "variable_selector": []},
        "vision": {"enabled": True, "configs": {"detail": "high",
                                                "variable_selector": ["iteration_pages", "item"]}},
        "error_strategy": "default-value",
        "default_value": [{"key": "text", "type": "string", "value": ""}],
        "memory": {"role_prefix": {"user": "", "assistant": ""},
                   "query_prompt_template": "", "window": {"enabled": False, "size": 10}},
    }, (120, 68),
        positionAbsolute={"x": iter_x + 120, "y": iter_y + 68},
        parentId="iteration_pages", zIndex=1002)

    nodes["join_pages"] = raw_node("join_pages", {
        "title": "3e. Склейка страниц",
        "type": "code",
        "code_language": "python3",
        "code": PAGES_JOIN,
        "variables": [
            {"variable": "pages", "value_selector": ["iteration_pages", "output"]},
        ],
        "outputs": {
            "text": {"type": "string", "children": None},
            "pages": {"type": "number", "children": None},
            "empty_pages": {"type": "number", "children": None},
        },
    }, (2340, 60))

    nodes["vision_image"] = raw_node("vision_image", {
        "title": "3f. Распознать изображение (vision)",
        "type": "llm",
        "model": base.llm_model(temperature=0.0, max_tokens=4000),
        "prompt_template": base.prompt([("system", PAGE_VISION_SYSTEM), ("user", IMAGE_USER)]),
        "context": {"enabled": False, "variable_selector": []},
        "vision": {"enabled": True, "configs": {"detail": "high",
                                                "variable_selector": ["start", "contract_file"]}},
        "error_strategy": "default-value",
        "default_value": [{"key": "text", "type": "string", "value": ""}],
        "memory": {"role_prefix": {"user": "", "assistant": ""},
                   "query_prompt_template": "", "window": {"enabled": False, "size": 10}},
    }, (1880, 280))

    # 4. Агрегатор: сначала результаты vision (чтобы мусорный текст из docs_extract
    #    не перебил распознанный скан), затем docs_extract для текстовых файлов
    nodes["merge_text"]["data"]["variables"] = [
        ["join_pages", "text"],
        ["vision_image", "text"],
        ["docs_extract", "text"],
    ]

    # 5. Ровная раскладка без пересечений
    layout = {
        "start": (60, 360),
        "docs_extract": (360, 360),
        "text_stats": (660, 360),
        "guard": (960, 360),
        "merge_text": (2660, 360),
        "text_check": (2960, 360),
        "guard2": (3260, 360),
        "answer_bad_text": (3260, 620),
        "extract_clauses": (3560, 360),
        "parse_clauses": (3860, 360),
        "guard_json": (4160, 360),
        "answer_no_json": (4460, 620),
        "compliance_check": (4460, 360),
        "verify_findings": (4760, 360),
        "guard_cmp": (5060, 360),
        "risk_score": (5360, 360),
        "report": (5660, 360),
        "answer": (5960, 360),
    }
    for nid, pos in layout.items():
        nodes[nid]["position"] = {"x": pos[0], "y": pos[1]}
        nodes[nid]["positionAbsolute"] = {"x": pos[0], "y": pos[1]}

    nodes["answer_bad_text"]["data"]["answer"] = ANSWER_BAD_TEXT

    ordered = [nodes[k] for k in nodes]

    base.SRC_TYPE.update({
        "file_kind": "if-else",
        "pdf_to_png": "tool",
        "iteration_pages": "iteration",
        "iteration_pagesstart": "iteration-start",
        "page_vision": "llm",
        "join_pages": "code",
        "vision_image": "llm",
    })

    edges = [
        base.edge("start", "docs_extract"),
        base.edge("docs_extract", "text_stats"),
        base.edge("text_stats", "guard"),
        base.edge("guard", "file_kind", "true"),
        base.edge("guard", "merge_text", "false"),
        base.edge("file_kind", "pdf_to_png", "true"),
        base.edge("file_kind", "vision_image", "is_image"),
        base.edge("file_kind", "merge_text", "false"),
        base.edge("pdf_to_png", "iteration_pages"),
        base.edge("iteration_pages", "join_pages"),
        base.edge("join_pages", "merge_text"),
        base.edge("vision_image", "merge_text"),
        base.edge("merge_text", "text_check"),
        base.edge("text_check", "guard2"),
        base.edge("guard2", "answer_bad_text", "true"),
        base.edge("guard2", "extract_clauses", "false"),
        base.edge("extract_clauses", "parse_clauses"),
        base.edge("parse_clauses", "guard_json"),
        base.edge("guard_json", "answer_no_json", "true"),
        base.edge("guard_json", "compliance_check", "false"),
        base.edge("compliance_check", "verify_findings"),
        base.edge("verify_findings", "guard_cmp"),
        base.edge("guard_cmp", "answer_no_json", "true"),
        base.edge("guard_cmp", "risk_score", "false"),
        base.edge("risk_score", "report"),
        base.edge("report", "answer"),
    ]
    # ребро внутри итерации: стартовый узел → чтение страницы
    inner = base.edge("iteration_pagesstart", "page_vision")
    inner["data"] = {
        "isInIteration": True,
        "isInLoop": False,
        "iteration_id": "iteration_pages",
        "sourceType": "iteration-start",
        "targetType": "llm",
    }
    inner["id"] = "iteration_pagesstart-source-page_vision-target"
    inner["zIndex"] = 1002
    edges.insert(9, inner)

    app = copy.deepcopy(base.APP_YAML)
    app["app"]["name"] = "Проверка договоров поставки (сканы и документы)"
    app["app"]["icon"] = "🧾"
    app["app"]["description"] = (
        "Универсальная проверка договоров поставки по политике ПЗ-2026: принимает PDF "
        "(текстовый и многостраничный скан), DOCX, TXT и изображения. Многостраничные скан-PDF "
        "автоматически конвертируются в PNG и распознаются постранично vision-моделью "
        "(включая рукописные правки)."
    )
    app["dependencies"] = [
        copy.deepcopy(base.QWEN_DEPENDENCY),
        copy.deepcopy(PDF_PROCESS_DEPENDENCY),
    ]
    feat = app["workflow"]["features"]
    feat["file_upload"]["allowed_file_types"] = ["document", "image"]
    feat["file_upload"]["allowed_file_extensions"] = list(ALLOWED_EXTENSIONS)
    feat["file_upload"]["number_limits"] = 1
    feat["file_upload"]["fileUploadConfig"]["workflow_file_upload_limit"] = 10
    feat["opening_statement"] = (
        "Загрузите файл договора (**PDF**, **DOCX**, **TXT** или скан/фото в **PNG/JPG**). "
        "Файлы с текстовым слоем прочитаю напрямую, многостраничный скан-PDF автоматически "
        "разобью на страницы и распознаю vision-моделью, затем проверю условия по политике ПЗ-2026."
    )
    feat["suggested_questions"] = [
        "Какую строку договора прочитала модель со страницы 2?",
        "Почему пени признаны нарушением, а не допустимым отклонением?",
        "Что нужно исправить в первую очередь?",
    ]
    app["workflow"]["graph"] = {
        "edges": edges,
        "nodes": ordered,
        "viewport": {"x": 0, "y": 0, "zoom": 0.45},
    }
    return app


def main():
    app = build()
    text = yaml.dump(app, Dumper=base.LiteralDumper, allow_unicode=True,
                     sort_keys=False, width=120, default_flow_style=False)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    ids = [n["id"] for n in app["workflow"]["graph"]["nodes"]]
    print(f"OK: {OUT} ({len(text)} символов, {len(ids)} узлов)")


if __name__ == "__main__":
    main()
