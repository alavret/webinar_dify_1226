# -*- coding: utf-8 -*-
"""Проверка собранного DSL: ссылки, плейсхолдеры, схемы, код узлов.

Запуск:
    python build/validate_dsl.py            # все три: _review.yml, _scan.yml, _simple.yml
    python build/validate_dsl.py <path.yml> # только указанный
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
FILES = [ROOT / "dify" / "app_contract_review.yml",
         ROOT / "dify" / "app_contract_review_scan.yml",
         ROOT / "dify" / "app_contract_review_simple.yml"]

FILE_UPLOAD_VARS = {"contract_file", "contract_pages"}
FILE_ATTRS = {"type", "size", "name", "mime_type", "transfer_method", "url", "extension", "related_id"}


def check(path: Path) -> list[str]:
    dsl = yaml.safe_load(path.read_text(encoding="utf-8"))
    errors: list[str] = []

    # 1. Верхний уровень
    for key in ("app", "kind", "version", "workflow"):
        if key not in dsl:
            errors.append(f"нет секции {key}")
    if dsl.get("kind") != "app":
        errors.append("kind != app")

    graph = dsl["workflow"]["graph"]
    nodes = {n["id"]: n for n in graph["nodes"]}
    if len(nodes) != len(graph["nodes"]):
        errors.append("дублируются id узлов")
    if sum(1 for n in nodes.values() if n["data"]["type"] == "start") != 1:
        errors.append("должен быть ровно один start")

    # 2. Рёбра
    for e in graph["edges"]:
        if e["source"] not in nodes:
            errors.append(f"ребро из несуществующего узла {e['source']}")
        if e["target"] not in nodes:
            errors.append(f"ребро в несуществующий узел {e['target']}")
        if nodes.get(e["source"], {}).get("data", {}).get("type") == "if-else":
            handles = {b["id"] for b in nodes[e["source"]]["data"]["_targetBranches"]}
            if e["sourceHandle"] not in handles:
                errors.append(f"{e['source']}: нет ветки {e['sourceHandle']}")

    # 3. Достижимость и наличие Answer
    seen, stack = set(), [n["id"] for n in graph["nodes"] if n["data"]["type"] == "start"]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        stack += [e["target"] for e in graph["edges"] if e["source"] == cur]
        if nodes[cur]["data"]["type"] == "iteration":
            # внутренние узлы итерации исполняются вместе с ней
            stack.append(nodes[cur]["data"]["start_node_id"])
            stack += [k for k, v in nodes.items() if v.get("parentId") == cur]
    for nid in nodes:
        if nid not in seen:
            errors.append(f"узел {nid} недостижим из start")
    if not any(n["data"]["type"] == "answer" for n in nodes.values()):
        errors.append("нет ни одного узла answer")

    # 4. Плейсхолдеры {{#node.var#}}
    def output_vars(nid):
        d = nodes[nid]["data"]
        t = d["type"]
        if t == "code":
            return set(d["outputs"])
        if t == "llm":
            return {"text", "usage"}
        if t == "document-extractor":
            return {"text"}
        if t == "tool":
            return {"text", "files", "json"}
        if t == "variable-aggregator":
            return {"output"}
        if t == "iteration":
            return {"output", "item", "index"}
        if t == "start":
            return {v["variable"] for v in d["variables"]}
        return set()

    dep_ids = {
        dep.get("value", {}).get("marketplace_plugin_unique_identifier")
        for dep in (dsl.get("dependencies") or [])
        if isinstance(dep, dict)
    }

    placeholder_re = re.compile(r"\{\{#([a-zA-Z_][\w]*)\.([\w.]+)#\}\}")
    for nid, n in nodes.items():
        d = n["data"]
        blobs = []
        for item in d.get("prompt_template", []) or []:
            blobs.append(item.get("text", ""))
        if d.get("answer"):
            blobs.append(d["answer"])
        for v in d.get("variables", []) or []:
            if isinstance(v, dict) and v.get("value_selector"):
                sel = v["value_selector"]
                if sel[0] not in nodes:
                    errors.append(f"{nid}: селектор на несуществующий узел {sel[0]}")
                elif sel[0] != "start" and sel[1] not in output_vars(sel[0]):
                    errors.append(f"{nid}: у узла {sel[0]} нет выхода {sel[1]}")
        for blob in blobs:
            for node_id, var in placeholder_re.findall(blob):
                if node_id not in nodes:
                    errors.append(f"{nid}: плейсхолдер на несуществующий узел {node_id}")
                elif var.split(".")[0] not in output_vars(node_id):
                    errors.append(f"{nid}: у узла {node_id} нет выхода {var}")
        if d["type"] == "if-else":
            for case in d["cases"]:
                for c in case["conditions"]:
                    sel = c["variable_selector"]
                    if sel[0] not in nodes or sel[1] not in output_vars(sel[0]):
                        errors.append(f"{nid}: условие ссылается на несуществующую переменную {sel}")
                    elif len(sel) == 3 and sel[2] not in FILE_ATTRS:
                        errors.append(f"{nid}: неизвестный атрибут файла в условии {sel}")
                    elif len(sel) > 3:
                        errors.append(f"{nid}: слишком длинный селектор в условии {sel}")
        if d["type"] == "tool":
            for req in ("provider_id", "provider_type", "provider_name", "tool_name",
                        "tool_parameters", "tool_configurations"):
                if req not in d:
                    errors.append(f"{nid}: у tool-узла нет поля {req}")
            puid = d.get("plugin_unique_identifier")
            if puid and puid not in dep_ids:
                errors.append(f"{nid}: плагин {puid} не объявлен в dependencies")
            for pname, pval in (d.get("tool_parameters") or {}).items():
                if isinstance(pval, dict) and pval.get("type") == "variable":
                    sel = pval.get("value")
                    if not isinstance(sel, list) or len(sel) < 2 or sel[0] not in nodes:
                        errors.append(f"{nid}: параметр {pname} ссылается на несуществующий узел {sel}")
                    elif sel[1] not in output_vars(sel[0]):
                        errors.append(f"{nid}: параметр {pname}: у узла {sel[0]} нет выхода {sel[1]}")
        if d["type"] == "variable-aggregator":
            for sel in d["variables"]:
                if sel[0] not in nodes or sel[1] not in output_vars(sel[0]):
                    errors.append(f"{nid}: агрегатор ссылается на {sel}")
        if d["type"] == "llm" and d.get("vision", {}).get("enabled"):
            sel = d["vision"]["configs"]["variable_selector"]
            if not isinstance(sel, list) or len(sel) != 2 or not all(isinstance(x, str) and x
                                                                     for x in sel):
                errors.append(f"{nid}: переменная vision должна быть списком [узел, переменная], "
                              f"а не {sel!r} — иначе Dify не даст опубликовать")
                continue
            if sel[0] != "start" and sel[0] not in nodes:
                errors.append(f"{nid}: vision смотрит на несуществующий узел {sel[0]}")
            elif sel[0] == "start" and sel[1] not in FILE_UPLOAD_VARS:
                errors.append(f"{nid}: vision смотрит не на файловую переменную: {sel}")
            if sel[0] in nodes and sel[0] != "start":
                it = nodes[sel[0]]["data"]
                if it["type"] != "iteration" or sel[1] != "item":
                    errors.append(f"{nid}: vision внутри итерации должен смотреть на item")
        if d["type"] == "llm":
            model = d.get("model") or {}
            if model.get("name") != "qwen3-6-35b-a3b" or "openai_api_compatible" not in str(
                    model.get("provider", "")):
                errors.append(f"{nid}: модель должна быть qwen3-6-35b-a3b через "
                              f"openai_api_compatible, сейчас {model.get('name')}")
            if model.get("completion_params", {}).get("enable_thinking") is not False:
                errors.append(f"{nid}: у qwen не выставлен enable_thinking: False")

        # 4a. Итерация: внутренние узлы на месте, ребро старта есть
        if d["type"] == "iteration":
            it_sel = d.get("iterator_selector") or []
            if len(it_sel) < 2 or it_sel[0] not in nodes or it_sel[1] not in output_vars(it_sel[0]):
                errors.append(f"{nid}: iterator_selector ссылается на несуществующий выход {it_sel}")
            inner = [k for k, v in nodes.items() if v.get("parentId") == nid]
            if not inner:
                errors.append(f"{nid}: в итерации нет внутренних узлов")
            if d["start_node_id"] not in nodes:
                errors.append(f"{nid}: start_node_id {d['start_node_id']} не существует")
            if d["output_selector"][0] not in inner:
                errors.append(f"{nid}: output_selector ссылается не на внутренний узел")
            if not any(e["source"] == d["start_node_id"] and e.get("data", {}).get("isInIteration")
                       for e in graph["edges"]):
                errors.append(f"{nid}: нет ребра от итерационного start")
        if n.get("parentId"):
            if nodes.get(n["parentId"], {}).get("data", {}).get("type") != "iteration":
                errors.append(f"{nid}: parentId указывает не на итерацию")

    # 5. Входные переменные start
    start_vars = {v["variable"] for v in nodes["start"]["data"]["variables"]}
    start_types = {v["variable"]: v["type"] for v in nodes["start"]["data"]["variables"]}
    for nid, n in nodes.items():
        for v in n["data"].get("variables", []) or []:
            if isinstance(v, dict) and v.get("value_selector", [None])[0] == "start":
                if v["value_selector"][1] not in start_vars:
                    errors.append(f"{nid}: нет входной переменной {v['value_selector'][1]}")
    # ни один Code-узел не должен получать файл (Dify: Type is not JSON serializable: File)
    for nid, n in nodes.items():
        if n["data"]["type"] == "code":
            for v in n["data"]["variables"]:
                sel = v["value_selector"]
                if sel[0] == "start" and start_types.get(sel[1]) in ("file", "file-list"):
                    errors.append(f"{nid}: файл передан в Code-узел — упадёт на сериализации")

    # Для простого демо-сценария (только Start → Extractor → LLM → Answer) проверок кода нет:
    # структурных проверок выше достаточно.
    if "text_stats" not in nodes:
        print(f"{path.name}: узлов {len(nodes)}, рёбер {len(graph['edges'])}, "
              f"плейсхолдеров {len(placeholder_re.findall(path.read_text(encoding='utf-8')))}")
        return errors

    # 6. Код узлов исполняется и даёт объявленные выходы
    def run_code(code, args):
        harness = code + "\n\nimport json,sys\nargs=json.loads(sys.argv[1])\nprint(json.dumps(main(**args), ensure_ascii=False))"
        return subprocess.run([sys.executable, "-c", harness, json.dumps(args)],
                              capture_output=True, text=True)

    r = run_code(nodes["text_stats"]["data"]["code"], {"text": "Договор поставки. Поставщик и Покупатель. " * 20})
    out = json.loads(r.stdout)
    if out["failed"]:
        errors.append(f"text_stats завалил нормальный текст: {out}")
    want = set(nodes["text_stats"]["data"]["outputs"])
    if set(out) != want:
        errors.append(f"text_stats выходы {sorted(out)} != схемы {sorted(want)}")
    r = run_code(nodes["text_stats"]["data"]["code"], {"text": ""})
    out = json.loads(r.stdout)
    if not out["failed"]:
        errors.append("text_stats не поймал пустой текст")

    if "join_pages" in nodes:
        r = run_code(nodes["join_pages"]["data"]["code"],
                     {"pages": ["Стр. 1: Поставщик обязуется.", None, "Стр. 3: Пени 0,05 %."]})
        if r.returncode:
            errors.append("join_pages: " + r.stderr.strip()[-300:])
        else:
            out = json.loads(r.stdout)
            if out["pages"] != 3 or out["empty_pages"] != 1:
                errors.append(f"join_pages считает страницы неверно: {out}")
            if "=== Страница 2: не читается ===" not in out["text"]:
                errors.append("join_pages не пометил пустую страницу")

    compliance_demo = {
        "findings": [
            {"rule_id": "P-13", "clause": "6.1", "status": "НАРУШЕНИЕ", "severity": "Критично",
             "confidence": 0.95, "recommendation": "протокол"},
            {"rule_id": "P-01", "clause": "2.4", "status": "ДОПУСТИМОЕ ОТКЛОНЕНИЕ",
             "severity": "Критично", "confidence": 0.95, "recommendation": "виза"},
            {"rule_id": "P-07", "clause": "3.5", "status": "НАРУШЕНИЕ", "severity": "Незначительно",
             "confidence": 0.9, "recommendation": "протокол"},
        ],
        "missing": ["P-21"],
        "deviations": [],
    }
    r = run_code(nodes["risk_score"]["data"]["code"],
                 {"compliance_json": "```json\n" + json.dumps(compliance_demo, ensure_ascii=False) + "\n```",
                  "strict_mode": "строгий"})
    if r.returncode:
        errors.append("risk_score: " + r.stderr.strip()[-300:])
    else:
        out = json.loads(r.stdout)
        if out["R"] != 12 or out["level"] != "НЕДОПУСТИМЫЙ" or out["verdict"] != "НЕ ПОДПИСЫВАТЬ":
            errors.append(f"risk_score считает неверно: {out}")
        r2 = run_code(nodes["risk_score"]["data"]["code"],
                      {"compliance_json": json.dumps(compliance_demo, ensure_ascii=False),
                       "strict_mode": "обычный"})
        out2 = json.loads(r2.stdout)
        if out2["R"] != 10:
            errors.append(f"risk_score в обычном режиме: {out2}")

        # 5b. Риск не должен «обнуляться» из-за вольных названий статусов модели:
        # 9 критичных + 7 существенных + 2 незначительных = 129 (Альфа-Трейд).
        risky = {"findings": [], "missing": ["P-08", "P-16", "P-18", "P-21"]}
        spellings = [{"status": "violation"}, {"status": "Нарушение"},
                     {"status": "не соответствует"}, {"status": "НЕ СООТВЕТСТВУЕТ"},
                     {"result": "нарушение политики"}, {}, {"verdict": "VIOLATION"}]
        for i in range(9):
            risky["findings"].append(dict(spellings[i % len(spellings)],
                                          rule_id=f"P-{i+1:02d}", severity="Критично"))
        for i in range(7):
            risky["findings"].append(dict(spellings[i % len(spellings)], rule_id=f"Q-{i:02d}",
                                          severity="major"))
        for i in range(2):
            risky["findings"].append(dict(spellings[i], rule_id=f"N-{i:02d}", severity="minor"))
        r5 = run_code(nodes["risk_score"]["data"]["code"],
                      {"compliance_json": json.dumps(risky, ensure_ascii=False),
                       "strict_mode": "строгий"})
        out5 = json.loads(r5.stdout)
        if out5["R"] != 129 or out5["level"] != "НЕДОПУСТИМЫЙ" or out5["critical_count"] != 9:
            errors.append(f"risk_score обнулил риск из-за непривычных статусов: {out5}")

        # 5c. Только допустимые отклонения (СнабРесурс) — не «СООТВЕТСТВУЕТ».
        devs = {"findings": [{"rule_id": "P-01", "status": "допустимое отклонение",
                              "severity": "Существенно", "confidence": 0.95}],
                "missing": [], "deviations": []}
        r6 = run_code(nodes["risk_score"]["data"]["code"],
                      {"compliance_json": json.dumps(devs, ensure_ascii=False),
                       "strict_mode": "строгий"})
        out6 = json.loads(r6.stdout)
        if out6["R"] != 0 or out6["verdict"] != "ДОПУСТИМЫЕ ОТКЛОНЕНИЯ" or out6["deviations"] != 1:
            errors.append(f"risk_score не отличает допустимое отклонение: {out6}")

    # 6a. Разбор ответа модели:  Thinking «думающей» модели, fences, мусор
    think_only = ("<think>\nHere's a thinking process:\n\n1. **Analyze User Input:**\n"
                  "   - **Role:** Senior contract lawyer.\n")
    r = run_code(nodes["parse_clauses"]["data"]["code"], {"text": think_only})
    if r.returncode:
        errors.append("parse_clauses: " + r.stderr.strip()[-400:])
    else:
        out = json.loads(r.stdout)
        if out["ok"]:
            errors.append(f"parse_clauses принял рассуждения за JSON: {out}")
        if out["json"] != "":
            errors.append("parse_clauses вернул json при ok=false")
    good = ("<think>\nсначала подумаю…\n</think>\n```json\n"
            + json.dumps({"meta": {"supplier": "ООО «ТехноЛайн»", "requisites_complete": True},
                          "clauses": [{"id": "4.5", "topic": "поставка", "quote": "q",
                                       "source": "text_layer"}]}, ensure_ascii=False) + "\n```")
    r = run_code(nodes["parse_clauses"]["data"]["code"], {"text": good})
    out = json.loads(r.stdout)
    if not out["ok"] or out["clauses"] != 1:
        errors.append(f"parse_clauses не достал JSON из ответа модели: {out}")

    etalon_text = next(iter((ROOT / "contracts" / "00_ideal_template").glob("*.md"))).read_text(encoding="utf-8")
    real = ("4.5. Покупатель вправе отказаться от соответствующей ТП полностью или частично "
            "либо уменьшить количество Товара в случае нарушения Поставщиком срока поставки "
            "более чем на 10 (десять) календарных дней")
    alt_cmp = json.dumps({"violations": [{"rule_id": "P-13", "clause": "6.1",
                                           "quote": real, "status": "НАРУШЕНИЕ",
                                           "severity": "Критично", "confidence": 0.95,
                                           "recommendation": "сверить"}],
                          "missing": ["P-21"]}, ensure_ascii=False)
    r = run_code(nodes["verify_findings"]["data"]["code"],
                 {"compliance_json": alt_cmp, "contract_text": etalon_text})
    out = json.loads(r.stdout)
    if not out["ok"] or out["verified"] != 1:
        errors.append(f"verify_findings не понял поле violations: {out}")
    empty_ok = json.dumps({"findings": [], "missing": [], "deviations": []}, ensure_ascii=False)
    r = run_code(nodes["verify_findings"]["data"]["code"],
                 {"compliance_json": empty_ok, "contract_text": etalon_text})
    if json.loads(r.stdout)["ok"] is not True:
        errors.append("verify_findings считает законный пустой ответ ошибкой")

    # 6b. Сверка находок с текстом (verify_findings) на реальном эталоне
    etalon = (ROOT / "contracts" / "00_ideal_template").glob("*.md")
    etalon_text = next(iter(etalon)).read_text(encoding="utf-8")
    real = ("4.5. Покупатель вправе отказаться от соответствующей ТП полностью или частично "
            "либо уменьшить количество Товара в случае нарушения Поставщиком срока поставки "
            "более чем на 10 (десять) календарных дней")
    presented = {  # ровно тот прогон, из-за которого появился лишний протокол
        "findings": [
            {"rule_id": "P-08", "clause": "4.2", "quote": "При просрочке поставки более 10 дней "
             "Покупатель вправе отказаться от партии без возмещения Поставщику убытков",
             "status": "НАРУШЕНИЕ", "severity": "Существенно", "confidence": 0.8,
             "recommendation": "протокол", "proposed_wording": "Пункт 4.2 — новая редакция"},
            {"rule_id": "P-12", "clause": "2.2", "quote": "Поставщик предоставляет полный комплект "
             "документов одновременно с каждой партией Товара", "status": "НАРУШЕНИЕ",
             "severity": "Существенно", "confidence": 0.8, "recommendation": "протокол"},
            {"rule_id": "P-13", "clause": "6.1", "quote": real, "status": "НАРУШЕНИЕ",
             "severity": "Критично", "confidence": 0.95, "recommendation": "сверить"},
            {"rule_id": "P-01", "clause": "2.4", "quote": real, "status": "СООТВЕТСТВУЕТ",
             "severity": "Критично", "confidence": 0.95, "recommendation": ""},
        ],
        "missing": [],
        "deviations": [],
    }
    r = run_code(nodes["verify_findings"]["data"]["code"],
                 {"compliance_json": json.dumps(presented, ensure_ascii=False),
                  "contract_text": etalon_text})
    if r.returncode:
        errors.append("verify_findings: " + r.stderr.strip()[-400:])
    else:
        out = json.loads(r.stdout)
        clean = json.loads(out["compliance_json"])
        if out["verified"] != 1 or out["unverified"] != 2:
            errors.append(f"verify_findings: неверный счёт сверки {out}")
        if len(clean["findings"]) != 3:
            errors.append("verify_findings: не отбросил СООТВЕТСТВУЕТ")
        good = next((f for f in clean["findings"] if f["rule_id"] == "P-13"), None)
        if not good or good.get("clause") != "4.5":
            errors.append(f"verify_findings: не восстановил номер пункта по цитате: {good}")
        bad = next((f for f in clean["findings"] if f["rule_id"] == "P-08"), None)
        if not bad or bad.get("confidence", 1) > 0.5:
            errors.append(f"verify_findings: выдуманная цитата не понижена: {bad}")
        elif not bad["recommendation"].startswith("Проверить вручную"):
            errors.append("verify_findings: нет пометки «Проверить вручную»")
        # находка, чья цитата подтверждена, должна снова считаться в балле
        r3 = run_code(nodes["risk_score"]["data"]["code"],
                      {"compliance_json": out["compliance_json"], "strict_mode": "строгий"})
        out3 = json.loads(r3.stdout)
        if out3["R"] != 10 or out3["violations"] != 1 or out3["low_confidence"] != 2:
            errors.append(f"risk_score не отделил неподтверждённые находки: {out3}")
        r4 = run_code(nodes["risk_score"]["data"]["code"],
                      {"compliance_json": json.dumps({"findings": [], "missing": [],
                                                      "deviations": []}), "strict_mode": "строгий"})
        out4 = json.loads(r4.stdout)
        if out4["R"] != 0 or out4["verdict"] != "СООТВЕТСТВУЕТ":
            errors.append(f"risk_score: чистый договор не даёт «СООТВЕТСТВУЕТ»: {out4}")

    # 6c. Мусор вместо JSON проверки не роняет цепочку
    r = run_code(nodes["verify_findings"]["data"]["code"],
                 {"compliance_json": think_only, "contract_text": etalon_text})
    out = json.loads(r.stdout)
    if out["ok"] is not False:
        errors.append(f"verify_findings не пометил отсутствие JSON: {out}")
    if json.loads(out["compliance_json"])["findings"] != []:
        errors.append("verify_findings не отдал пустой JSON при провале разбора")

    # 7. Схемы structured output
    for nid in ("extract_clauses", "compliance_check"):
        so = nodes[nid]["data"].get("structured_output")
        if not so or so["schema"].get("type") != "object":
            errors.append(f"{nid}: нет structured_output")
        else:
            missing_req = [k for k in so["schema"].get("required", []) if k not in so["schema"]["properties"]]
            if missing_req:
                errors.append(f"{nid}: required без properties {missing_req}")

    print(f"{path.name}: узлов {len(nodes)}, рёбер {len(graph['edges'])}, "
          f"плейсхолдеров {len(placeholder_re.findall(path.read_text(encoding='utf-8')))}")
    return errors


def main(argv):
    files = [Path(argv[1]).resolve()] if len(argv) > 1 else FILES
    failed = False
    for f in files:
        errors = check(f)
        if errors:
            failed = True
            print("ОШИБКИ:")
            for e in errors:
                print(" -", e)
    if failed:
        sys.exit(1)
    print("ПРОВЕРКА ПРОЙДЕНА")


if __name__ == "__main__":
    main(sys.argv)
