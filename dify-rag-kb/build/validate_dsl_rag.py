# -*- coding: utf-8 -*-
"""Валидатор Dify DSL для Сценария 2 (Корпоративный RAG) + unit-тесты Python-узлов.

Запуск:
    python build/validate_dsl_rag.py
"""
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
FILES = [
    ROOT / "dify" / "app_rag_simple.yml",
    ROOT / "dify" / "app_rag_extended.yml",
]

SYS_VARS = {"query", "files", "conversation_id", "user_id", "dialogue_count", "app_id", "workflow_id"}
PLACEHOLDER_RE = re.compile(r"\{\{#([a-zA-Z_][\w]*)(?:\.([\w.]+))?#\}\}")


def output_vars(nodes: dict, nid: str) -> set[str]:
    d = nodes[nid]["data"]
    t = d["type"]
    if t == "code":
        return set(d.get("outputs") or {})
    if t == "llm":
        return {"text", "usage", "reasoning_content"}
    if t == "knowledge-retrieval":
        return {"result"}
    if t == "start":
        return {v["variable"] for v in (d.get("variables") or [])}
    return set()


def check_selector(nodes: dict, owner: str, sel: list, errors: list[str]) -> None:
    if not isinstance(sel, list) or len(sel) < 2:
        errors.append(f"{owner}: некорректный селектор {sel!r}")
        return
    nid, var = sel[0], sel[1]
    if nid == "sys":
        if var not in SYS_VARS:
            errors.append(f"{owner}: неизвестная системная переменная sys.{var}")
        return
    if nid not in nodes:
        errors.append(f"{owner}: селектор на несуществующий узел {nid}")
    elif var not in output_vars(nodes, nid):
        errors.append(f"{owner}: у узла {nid} нет выхода {var}")


def check_file(path: Path) -> list[str]:
    dsl = yaml.safe_load(path.read_text(encoding="utf-8"))
    errors: list[str] = []

    for key in ("app", "kind", "version", "workflow"):
        if key not in dsl:
            errors.append(f"нет секции {key}")
    if dsl.get("kind") != "app":
        errors.append("kind != app")
    if dsl.get("app", {}).get("mode") != "advanced-chat":
        errors.append("mode != advanced-chat")

    graph = dsl["workflow"]["graph"]
    nodes = {n["id"]: n for n in graph["nodes"]}
    if len(nodes) != len(graph["nodes"]):
        errors.append("дублируются id узлов")
    if sum(1 for n in nodes.values() if n["data"]["type"] == "start") != 1:
        errors.append("должен быть ровно один узел start")

    # Проверка рёбер и веток if-else
    for e in graph["edges"]:
        if e["source"] not in nodes:
            errors.append(f"ребро из несуществующего узла {e['source']}")
        if e["target"] not in nodes:
            errors.append(f"ребро в несуществующий узел {e['target']}")
        src_data = nodes.get(e["source"], {}).get("data", {})
        if src_data.get("type") == "if-else":
            handles = {b["id"] for b in src_data.get("_targetBranches", [])}
            if e["sourceHandle"] not in handles:
                errors.append(f"{e['source']}: нет ветки {e['sourceHandle']}")

    # Достижимость из start
    seen, stack = set(), [n["id"] for n in graph["nodes"] if n["data"]["type"] == "start"]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(e["target"] for e in graph["edges"] if e["source"] == cur)
    for nid in nodes:
        if nid not in seen:
            errors.append(f"узел {nid} недостижим из start")
    if not any(n["data"]["type"] == "answer" for n in nodes.values()):
        errors.append("нет ни одного узла answer")
    # Нативные цитаты Dify (блок CITATIONS) строятся только из LLM-узла с включённым context
    if not any(
        n["data"]["type"] == "llm" and (n["data"].get("context") or {}).get("enabled")
        for n in nodes.values()
    ):
        errors.append("ни один LLM-узел не включает context — Dify не покажет кликабельные цитаты")

    # Проверка узлов
    for nid, n in nodes.items():
        d = n["data"]
        t = d["type"]

        # Текстовые шаблоны
        blobs = []
        for item in d.get("prompt_template") or []:
            blobs.append(item.get("text", ""))
        if d.get("memory", {}).get("query_prompt_template"):
            blobs.append(d["memory"]["query_prompt_template"])
        if d.get("answer"):
            blobs.append(d["answer"])

        for blob in blobs:
            for m_node, m_var in PLACEHOLDER_RE.findall(blob):
                if m_node == "context" and not m_var:
                    if not d.get("context", {}).get("enabled"):
                        errors.append(f"{nid}: используется {{{{#context#}}}}, но context.enabled=False")
                    continue
                if m_node == "sys":
                    if m_var not in SYS_VARS:
                        errors.append(f"{nid}: неизвестная системная переменная sys.{m_var}")
                    continue
                if m_node not in nodes:
                    errors.append(f"{nid}: плейсхолдер на несуществующий узел {m_node}")
                elif not m_var or m_var.split(".")[0] not in output_vars(nodes, m_node):
                    errors.append(f"{nid}: у узла {m_node} нет выхода {m_var}")

        if t == "knowledge-retrieval":
            check_selector(nodes, nid, d.get("query_variable_selector"), errors)
            mrc = d.get("multiple_retrieval_config") or {}
            rm = mrc.get("reranking_model") or {}
            if mrc.get("reranking_enable") and rm.get("model") != "bge-reranker-v2-m3":
                errors.append(f"{nid}: ожидается reranker bge-reranker-v2-m3, сейчас {rm.get('model')}")

        if t == "llm":
            model = d.get("model") or {}
            if model.get("name") != "qwen3-6-35b-a3b":
                errors.append(f"{nid}: модель LLM != qwen3-6-35b-a3b")
            if model.get("completion_params", {}).get("enable_thinking") is not False:
                errors.append(f"{nid}: у qwen не выставлен enable_thinking: False")
            ctx = d.get("context") or {}
            if ctx.get("enabled"):
                check_selector(nodes, nid, ctx.get("variable_selector"), errors)

        if t == "code":
            for v in d.get("variables") or []:
                check_selector(nodes, nid, v.get("value_selector"), errors)
            try:
                compile(d.get("code", ""), f"<{nid}>", "exec")
            except SyntaxError as exc:
                errors.append(f"{nid}: синтаксическая ошибка Python: {exc}")

        if t == "if-else":
            for case in d.get("cases") or []:
                for cond in case.get("conditions") or []:
                    check_selector(nodes, nid, cond.get("variable_selector"), errors)

    return errors


def test_python_nodes(path: Path) -> list[str]:
    """Исполняет и тестирует Python-узлы расширенного workflow на граничных случаях."""
    dsl = yaml.safe_load(path.read_text(encoding="utf-8"))
    nodes = {n["id"]: n["data"] for n in dsl["workflow"]["graph"]["nodes"]}
    errors: list[str] = []

    def load_fn(nid: str):
        ns: dict = {}
        exec(nodes[nid]["code"], ns)
        return ns["main"]

    # 1. clean_query
    fn_clean = load_fn("clean_query")
    r1 = fn_clean('<think>думаю...</think>\nЗапрос: "Ошибка ERR-VPN-401 при WireGuard"', "ERR-VPN-401?")
    if r1["query"] != "Ошибка ERR-VPN-401 при WireGuard":
        errors.append(f"clean_query не очистил think/префикс: {r1}")
    r2 = fn_clean("<think>только мысли</think>", "Как заказать канцтовары?")
    if r2["query"] != "Как заказать канцтовары?":
        errors.append(f"clean_query не откатился на original_query: {r2}")

    # 2. filter_ctx — пустой и ниже порога
    fn_filter = load_fn("filter_ctx")
    if fn_filter([])["found"] is not False:
        errors.append("filter_ctx([]) должен вернуть found=False")
    low = [{"content": "какой-то шум", "title": "doc.pdf", "metadata": {"document_name": "doc.pdf", "score": 0.12}}]
    if fn_filter(low)["found"] is not False:
        errors.append("filter_ctx(score=0.12) должен вернуть found=False")

    # 2b. filter_ctx — валидные + дубликат + сортировка
    sample = [
        {
            "content": "Ошибка ERR-VPN-401 возникает при смене пароля AD.",
            "title": "03_VPN.pdf",
            "metadata": {
                "document_name": "03_ИТ_Подключение_VPN.pdf",
                "score": 0.89,
                "page": 2,
                "dataset_id": "ds-1",
                "document_id": "doc-vpn",
            },
        },
        {
            "content": "Ошибка ERR-VPN-401 возникает при смене пароля AD.",
            "title": "03_VPN.pdf",
            "metadata": {
                "document_name": "03_ИТ_Подключение_VPN.pdf",
                "score": 0.85,
                "page": 2,
                "dataset_id": "ds-1",
                "document_id": "doc-vpn",
            },
        },
        {
            "content": "Несвязанный фрагмент",
            "metadata": {"document_name": "06_АХО.pdf", "score": 0.19},
        },
        {
            "content": "Если не помогает — звоните в Service Desk доб. 1111.",
            "metadata": {"document_name": "01_Справочник.pdf", "score": 0.62},
        },
        {
            "content": "Сброс пароля выполняется на портале help.vektor-snab.ru.",
            "metadata": {
                "document_name": "03_ИТ_Подключение_VPN.pdf",
                "score": 0.55,
                "dataset_id": "ds-1",
                "document_id": "doc-vpn",
            },
        },
    ]
    res = fn_filter(sample)
    if not res["found"] or res["chunks_count"] != 3 or res["max_score"] != 0.89:
        errors.append(f"filter_ctx(sample) неожиданный результат: {res}")
    if "[Источник 1: 03_ИТ_Подключение_VPN.pdf, стр. 2, релевантность 0.89]" not in res["context_text"]:
        errors.append(f"filter_ctx: некорректный заголовок источника: {res['context_text'][:200]}")
    # Источники нумеруются по документам, а не по чанкам: 3 чанка из 2 документов -> [Источник 1] и [Источник 2]
    if "[Источник 2: 01_Справочник.pdf" not in res["context_text"]:
        errors.append(f"filter_ctx: документы должны нумероваться, а не чанки: {res['context_text'][:300]}")
    if "[Источник 3:" in res["context_text"]:
        errors.append("filter_ctx: источник пронумерован по чанку, а не по документу")
    # Список источников — простые названия файлов, без длинных URL
    if "(/datasets/" in res["sources_md"]:
        errors.append(f"filter_ctx: в списке источников остались длинные ссылки: {res['sources_md']}")
    if "1. 03_ИТ_Подключение_VPN.pdf" not in res["sources_md"]:
        errors.append(f"filter_ctx: нет названия документа в списке: {res['sources_md']}")
    if '"1":' not in res["sources_links"]:
        errors.append(f"filter_ctx: некорректная карта ссылок: {res['sources_links']}")

    # 3. format_answer
    fn_fmt = load_fn("format_answer")
    out = fn_fmt(
        "Сбросьте пароль AD [Источник 1]. Дополнительно смотрите [Источник 3].",
        res["sources_md"],
        "ERR-VPN-401",
        res["sources_links"],
    )
    if "03_ИТ_Подключение_VPN.pdf" not in out["final_text"]:
        errors.append(f"format_answer сломан: {out}")
    if "[Источник 1]" not in out["final_text"] or "[Источник 3]" in out["final_text"]:
        errors.append(f"format_answer не вырезал ссылку на несуществующий источник: {out['final_text'][:200]}")
    if "](/datasets/" in out["final_text"]:
        errors.append(f"format_answer оставил длинную ссылку в тексте: {out['final_text'][:200]}")
    if "Использованные документы базы знаний" not in out["final_text"]:
        errors.append("format_answer не приложил список источников")

    return errors


def main() -> None:
    any_err = False
    for path in FILES:
        errs = check_file(path)
        if path.name == "app_rag_extended.yml":
            errs.extend(test_python_nodes(path))
        if errs:
            any_err = True
            print(f"FAIL {path.name}:")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"OK   {path.name}")
    sys.exit(1 if any_err else 0)


if __name__ == "__main__":
    main()
