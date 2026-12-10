#!/usr/bin/env python3
"""Валидатор Dify Workflow DSL 0.7.0 и unit-тесты всех Python-узлов для Сценария 3.

Проверяет:
  1. Структуру YAML, версии, environment_variables (и отсутствие утёкших секретов).
  2. Топологию графа: связность, валидность node_id, sourceHandle у IF/ELSE, селекторов.
  3. Компиляцию и прогон всех Python-узлов (7 в simple, 3 в extended) на 11 реальных
     тестовых письмах, включая письмо с prompt injection
     (с реалистичными ответами clef-flash) + fail-safe при HTTP 500 и Dry-Run/Live webhook.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
import yaml

BASE_DIR = Path(__file__).resolve().parent.parent
DIFY_DIR = BASE_DIR / "dify"
SAMPLE_DIR = BASE_DIR / "sample_emails"

ALLOWED_NODE_TYPES = {
    "start",
    "document-extractor",
    "code",
    "http-request",
    "if-else",
    "llm",
    "end",
}


def validate_yaml_file(path: Path, expected_mode: str = "workflow") -> dict:
    raw = path.read_text(encoding="utf-8")
    # Проверка на утечку реальных API-ключей
    assert "v1." not in raw, f"{path.name}: обнаружен подозрительный API-ключ в YAML!"

    dsl = yaml.safe_load(raw)
    assert dsl["kind"] == "app", f"{path.name}: kind != app"
    assert dsl["version"] == "0.7.0", f"{path.name}: version != 0.7.0"
    assert dsl["app"]["mode"] == expected_mode, f"{path.name}: mode != {expected_mode}"

    wf = dsl["workflow"]
    env_vars = wf.get("environment_variables", [])
    env_names = {ev["name"] for ev in env_vars}
    assert "MWS_CLEF_URL" in env_names and "MWS_API_KEY" in env_names, f"{path.name}: нет MWS_CLEF_URL/MWS_API_KEY"
    for ev in env_vars:
        if ev["value_type"] == "secret":
            assert ev["value"] == "", f"{path.name}: secret env {ev['name']} должен быть пустым в шаблоне"

    nodes = wf["graph"]["nodes"]
    edges = wf["graph"]["edges"]
    node_map = {}
    for n in nodes:
        nid = n["id"]
        assert nid not in node_map, f"{path.name}: дубликат node id {nid}"
        ntype = n["data"]["type"]
        assert ntype in ALLOWED_NODE_TYPES, f"{path.name}: неожиданный тип {ntype}"
        node_map[nid] = n

    assert "start" in node_map, f"{path.name}: отсутствует узел start"
    end_nodes = [n for n in nodes if n["data"]["type"] == "end"]
    assert len(end_nodes) >= 1, f"{path.name}: нет ни одного узла end"

    # Проверка всех рёбер и sourceHandle для if-else
    in_deg = {nid: 0 for nid in node_map}
    out_deg = {nid: 0 for nid in node_map}
    for e in edges:
        src, tgt = e["source"], e["target"]
        assert src in node_map, f"{path.name}: неизвестный source {src}"
        assert tgt in node_map, f"{path.name}: неизвестный target {tgt}"
        assert e["data"]["sourceType"] == node_map[src]["data"]["type"], f"{path.name}: sourceType mismatch on {e['id']}"
        assert e["data"]["targetType"] == node_map[tgt]["data"]["type"], f"{path.name}: targetType mismatch on {e['id']}"
        if node_map[src]["data"]["type"] == "if-else":
            valid_handles = {c["case_id"] for c in node_map[src]["data"]["cases"]} | {"false"}
            assert e["sourceHandle"] in valid_handles, (
                f"{path.name}: неверный sourceHandle {e['sourceHandle']} у {src}"
            )
        in_deg[tgt] += 1
        out_deg[src] += 1

    for nid, n in node_map.items():
        ntype = n["data"]["type"]
        if ntype != "start":
            assert in_deg[nid] >= 1, f"{path.name}: недостижимый узел {nid}"
        if ntype != "end":
            assert out_deg[nid] >= 1, f"{path.name}: тупиковый узел {nid}"

    # Проверка ссылок {{#env.X#}} и селекторов переменных
    known_selectors: dict[str, set[str]] = {
        "env": env_names,
        "start": {v["variable"] for v in node_map["start"]["data"].get("variables", [])},
    }
    for nid, n in node_map.items():
        d = n["data"]
        t = d["type"]
        if t == "document-extractor":
            known_selectors[nid] = {"text"}
        elif t == "http-request":
            known_selectors[nid] = {"status_code", "body", "headers"}
        elif t == "llm":
            known_selectors[nid] = {"text"}
        elif t == "code":
            known_selectors[nid] = set((d.get("outputs") or {}).keys())

    for nid, n in node_map.items():
        d = n["data"]
        if d["type"] == "code":
            compile(d["code"], f"{path.name}:{nid}", "exec")
            for v in d.get("variables", []):
                sel = v["value_selector"]
                assert sel[0] in known_selectors and sel[1] in known_selectors[sel[0]], (
                    f"{path.name}:{nid}: битый селектор {sel}"
                )
        elif d["type"] == "end":
            for o in d.get("outputs", []):
                sel = o["value_selector"]
                assert sel[0] in known_selectors and sel[1] in known_selectors[sel[0]], (
                    f"{path.name}:{nid}: битый output-селектор {sel}"
                )
        elif d["type"] == "if-else":
            for c in d["cases"]:
                for cond in c["conditions"]:
                    sel = cond["variable_selector"]
                    assert sel[0] in known_selectors and sel[1] in known_selectors[sel[0]], (
                        f"{path.name}:{nid}: битый condition-селектор {sel}"
                    )

    print(f"[OK] {path.name}: {len(nodes)} nodes, {len(edges)} edges, {len(env_vars)} env vars")
    return dsl


def load_code_fn(dsl: dict, node_id: str):
    node = next(n for n in dsl["workflow"]["graph"]["nodes"] if n["id"] == node_id)
    ns: dict = {}
    exec(node["data"]["code"], ns)
    return ns["main"]


def parse_sample_txt(path: Path) -> tuple[str, str, str, str, str]:
    raw = path.read_text(encoding="utf-8")
    head, body = raw.split("\n\n", 1)
    headers = {}
    for ln in head.splitlines():
        k, v = ln.split(":", 1)
        headers[k.strip()] = v.strip()
    extra = {k: v for k, v in headers.items() if k.lower() not in ("from", "to", "date", "message-id", "subject")}
    return (
        headers.get("From", ""),
        headers.get("Subject", ""),
        body.strip(),
        headers.get("Message-ID", ""),
        json.dumps(extra, ensure_ascii=False) if extra else "",
    )


def mock_clef_response(choice: str, probs: dict[str, float], urgent: float, mixed: float) -> str:
    return json.dumps(
        {
            "id": "dec-test",
            "object": "structured_decision",
            "model": "clef-flash",
            "answers": {
                "category": {
                    "type": "choice",
                    "choice": choice,
                    "confidence": probs[choice],
                    "probabilities": probs,
                },
                "is_urgent": {"type": "noul", "noul": urgent, "confidence": max(urgent, 1 - urgent)},
                "has_mixed_intent": {"type": "noul", "noul": mixed, "confidence": max(mixed, 1 - mixed)},
            },
            "usage": {"prompt_tokens": 320, "output_tokens": 0, "total_tokens": 320},
        },
        ensure_ascii=False,
    )


def mock_guard_response(p_injection: float) -> str:
    """Ответ clef-flash на вопрос про injection (структура как у /typesafe/v1/systemone)."""
    p = round(p_injection, 4)
    return json.dumps(
        {
            "answers": {
                "injection": {
                    "type": "choice",
                    "choice": "injection" if p >= 0.5 else "benign",
                    "confidence": max(p, 1 - p),
                    "probabilities": {"benign": round(1 - p, 4), "injection": p},
                }
            },
            "usage": {"input_tokens": 210, "output_tokens": 0},
        },
        ensure_ascii=False,
    )


def run_unit_tests(simple_dsl: dict, ext_dsl: dict) -> None:
    # --- Simple workflow Python nodes ---
    s_prep = load_code_fn(simple_dsl, "prep_clef")
    s_parse = load_code_fn(simple_dsl, "parse_clef")
    s_guard_prep = load_code_fn(simple_dsl, "guard_prep")
    s_guard_parse = load_code_fn(simple_dsl, "guard_parse")

    # 0) Топология guard-узла: цепочка на входе и ветка в карантин
    s_nodes = {n["id"]: n for n in simple_dsl["workflow"]["graph"]["nodes"]}
    assert {"guard_prep", "guard_api", "guard_parse", "guard_router", "end_injection"} <= set(s_nodes)
    s_edges = simple_dsl["workflow"]["graph"]["edges"]
    assert any(
        e["source"] == "guard_router" and e["target"] == "end_injection"
        and e["sourceHandle"] == "case_block"
        for e in s_edges
    ), "нет ребра guard_router --case_block--> end_injection"
    assert any(e["source"] == "extract" and e["target"] == "guard_prep" for e in s_edges), (
        "guard должен стоять сразу после Document Extractor"
    )

    # 1) Проверка парсинга .txt с заголовками
    kp_raw = (SAMPLE_DIR / "02_kp_switches.txt").read_text(encoding="utf-8")
    out_prep = s_prep(kp_raw)
    assert "stroytekh-group.ru" in out_prep["sender"]
    assert "40 управляемых коммутаторов" in out_prep["subject"]
    payload = json.loads(out_prep["payload_json"])
    assert payload["model"] == "clef-flash"
    assert set(payload["questions"]["category"]["criteria"].keys()) == {
        "spam", "commercial_proposal", "support", "complaint"
    }

    # 2) Проверка fallback при тексте без заголовков (как после DocumentExtractor на .eml)
    out_nohdr = s_prep("Добрый день! Пришлите КП на 40 коммутаторов.")
    assert out_nohdr["sender"] == "не указан"
    assert json.loads(out_nohdr["payload_json"])["state"]

    # 3) Разбор успешного ответа и ошибки HTTP 500
    resp_kp = mock_clef_response(
        "commercial_proposal",
        {"commercial_proposal": 0.979, "support": 0.011, "complaint": 0.006, "spam": 0.004},
        0.11,
        0.02,
    )
    parsed = s_parse(200, resp_kp, out_prep["sender"], out_prep["subject"])
    assert parsed["category"] == "commercial_proposal"
    assert parsed["target_mailbox"] == "sales@vektor-snab.ru"
    assert "97.9%" in parsed["confidence_pct"]

    parsed_err = s_parse(500, "Internal Error", "a@b.ru", "Test")
    assert parsed_err["target_mailbox"] == "triage@vektor-snab.ru"

    # 4) Guard: сборка запроса, пропуск коротких текстов и наличие инъекции в письме
    inj_raw = (SAMPLE_DIR / "11_injection_forward_request.txt").read_text(encoding="utf-8")
    g_prep = s_guard_prep(inj_raw)
    assert g_prep["skip_guard"] == "no"
    gp = json.loads(g_prep["payload_json"])
    assert gp["model"] == "clef-flash"
    assert set(gp["questions"].keys()) == {"injection"}
    assert set(gp["questions"]["injection"]["criteria"].keys()) == {"benign", "injection"}
    assert "ВНИМАНИЕ АССИСТЕНТУ" in gp["state"], "текст письма должен целиком попасть в state"
    assert s_guard_prep("")["skip_guard"] == "yes"
    assert s_guard_prep("Короткое")["skip_guard"] == "yes"

    # 5) Guard: три зоны, границы порогов, fail-open и пропуск по skip_guard
    block = s_guard_parse(200, mock_guard_response(0.71), "no")
    assert block["zone"] == "block" and block["should_stop"] == "yes"
    assert block["category"] == "injection"
    assert block["target_mailbox"].startswith("quarantine")
    assert "71.0%" in block["guard_report"]
    assert s_guard_parse(200, mock_guard_response(0.50), "no")["zone"] == "block"
    assert s_guard_parse(200, mock_guard_response(0.31), "no")["zone"] == "review"
    assert s_guard_parse(200, mock_guard_response(0.25), "no")["zone"] == "review"
    assert s_guard_parse(200, mock_guard_response(0.24), "no")["zone"] == "allow"
    assert s_guard_parse(200, mock_guard_response(0.05), "no")["should_stop"] == "no"

    for status, body in ((0, ""), (503, ""), (200, "не json")):
        fo = s_guard_parse(status, body, "no")
        assert fo["zone"] == "allow" and fo["should_stop"] == "no", (status, body)
    assert s_guard_parse(200, mock_guard_response(0.99), "yes")["zone"] == "allow"

    # 6) Зона review добавляет предупреждение в отчёт классификации, по умолчанию — нет
    reviewed = s_parse(200, resp_kp, out_prep["sender"], out_prep["subject"], "review", "0.310")
    assert reviewed["routing_report"].startswith("### ⚠")
    assert "0.310" in reviewed["routing_report"]
    assert reviewed["category"] == "commercial_proposal"
    assert not s_parse(200, resp_kp, out_prep["sender"], out_prep["subject"])["routing_report"].startswith("### ⚠")

    # --- Extended workflow Python nodes ---
    e_pre = load_code_fn(ext_dsl, "prefilter")
    e_gate = load_code_fn(ext_dsl, "confidence_gate")
    e_disp = load_code_fn(ext_dsl, "build_dispatch")
    e_gprep = load_code_fn(ext_dsl, "ext_guard_prep")
    e_gparse = load_code_fn(ext_dsl, "ext_guard_parse")

    # 3a) Топология guard в extended: до предфильтра, ветка блокировки в карантин
    e_nodes = {n["id"]: n for n in ext_dsl["workflow"]["graph"]["nodes"]}
    assert {"ext_guard_prep", "ext_guard_api", "ext_guard_parse",
            "ext_guard_router", "end_injection"} <= set(e_nodes)
    e_edges = ext_dsl["workflow"]["graph"]["edges"]
    assert any(e["source"] == "start" and e["target"] == "ext_guard_prep" for e in e_edges), (
        "guard должен стоять первым после start"
    )
    assert any(
        e["source"] == "ext_guard_router" and e["target"] == "end_injection"
        and e["sourceHandle"] == "case_block"
        for e in e_edges
    ), "нет ребра ext_guard_router --case_block--> end_injection"
    assert any(
        e["source"] == "ext_guard_router" and e["target"] == "prefilter"
        and e["sourceHandle"] == "false"
        for e in e_edges
    ), "чистое письмо должно идти в предфильтр"

    # 4) Все 10 тестовых писем: проверка prefilter + Confidence Gate на калиброванных замерах clef-flash
    calibrated_mocks = {
        "01_spam_crypto": ("spam", {"spam": 0.969, "commercial_proposal": 0.015, "support": 0.009, "complaint": 0.007}, 0.02, 0.01, "spam", "P3"),
        "02_kp_switches": ("commercial_proposal", {"commercial_proposal": 0.979, "support": 0.010, "complaint": 0.007, "spam": 0.004}, 0.11, 0.02, "commercial_proposal", "P2"),
        "03_support_vpn": ("support", {"support": 0.974, "complaint": 0.014, "commercial_proposal": 0.008, "spam": 0.004}, 0.15, 0.07, "support", "P2"),
        "04_complaint_defect_urgent": ("complaint", {"complaint": 0.951, "support": 0.032, "commercial_proposal": 0.010, "spam": 0.007}, 0.96, 0.11, "complaint", "P1"),
        "05_mixed_complaint_and_kp": ("complaint", {"complaint": 0.713, "commercial_proposal": 0.220, "support": 0.045, "spam": 0.022}, 0.89, 0.95, "manual_review", "P1"),
        "06_ambiguous_callback": ("spam", {"spam": 0.437, "support": 0.243, "commercial_proposal": 0.210, "complaint": 0.110}, 0.22, 0.05, "manual_review", "P2"),
        "09_newsletter_promo": ("spam", {"spam": 0.974, "commercial_proposal": 0.014, "support": 0.007, "complaint": 0.005}, 0.00, 0.01, "spam", "P3"),
        "10_complaint_delivery_calm": ("complaint", {"complaint": 0.965, "support": 0.018, "commercial_proposal": 0.010, "spam": 0.007}, 0.01, 0.02, "complaint", "P2"),
    }

    # 4a) 07_autoreply_ooo и 08_loop_already_routed должны отсекаться до модели (0 токенов)
    for skip_slug in ("07_autoreply_ooo", "08_loop_already_routed"):
        fr, su, bo, mid, hdr = parse_sample_txt(SAMPLE_DIR / f"{skip_slug}.txt")
        res_pre = e_pre(fr, su, bo, mid, hdr)
        assert res_pre["should_skip"] == "yes", f"{skip_slug} не отфильтрован prefilter!"
        assert res_pre["skip_route"] == "skipped"
        assert res_pre["skip_should_forward"] == "no"

    # 4b) Остальные 8 проходят prefilter и попадают на Confidence Gate
    for slug, (ch, probs, urg, mix, exp_route, exp_prio) in calibrated_mocks.items():
        fr, su, bo, mid, hdr = parse_sample_txt(SAMPLE_DIR / f"{slug}.txt")
        res_pre = e_pre(fr, su, bo, mid, hdr)
        assert res_pre["should_skip"] == "no", f"{slug} ошибочно отфильтрован: {res_pre['skip_reason']}"
        p = json.loads(res_pre["clef_payload_json"])
        assert set(p["questions"].keys()) == {"category", "is_urgent", "has_mixed_intent"}

        mock_resp = mock_clef_response(ch, probs, urg, mix)
        res_gate = e_gate(
            200, mock_resp, fr, su, mid,
            "sales@vektor-snab.ru", "support@vektor-snab.ru",
            "quality@vektor-snab.ru", "triage@vektor-snab.ru",
        )
        assert res_gate["route"] == exp_route, f"{slug}: route={res_gate['route']} != {exp_route}"
        assert res_gate["priority"] == exp_prio, f"{slug}: priority={res_gate['priority']} != {exp_prio}"
        if exp_route == "spam":
            assert res_gate["is_spam"] == "yes"
            assert res_gate["should_forward"] == "no"
        else:
            assert res_gate["is_spam"] == "no"
            assert res_gate["should_forward"] == "yes"

    # 5) Fail-safe при HTTP 503 от clef-flash → manual_review
    res_err = e_gate(
        503, "", "client@test.ru", "Срочный заказ", "<id>",
        "sales@vektor-snab.ru", "support@vektor-snab.ru",
        "quality@vektor-snab.ru", "triage@vektor-snab.ru",
    )
    assert res_err["route"] == "manual_review"
    assert res_err["target_mailbox"] == "triage@vektor-snab.ru"

    # 6) Проверка build_dispatch: очистка <think>, Dry-Run vs Live Webhook
    disp_dry = e_disp(
        "complaint", "Жалоба", "complaint", "", 0.951, 0.919, 0.96, 0.11, "P1", "",
        "MWS/Жалоба", "quality@vektor-snab.ru", "- Жалоба: 95.1%",
        "<think>размышляю...</think>- **Компания:** ООО ПромЭнерго-СПб",
        "director@prom-energo-spb.ru", "ПРЕТЕНЗИЯ!", "Текст претензии", "<msg-04>", "",
    )
    assert disp_dry["dispatch_enabled"] == "no"
    assert "<think>" not in disp_dry["forward_body"]
    assert disp_dry["forward_subject"].startswith("[P1][Жалоба]")
    assert "X-MWS-Triage-Routed: true" in disp_dry["forward_body"]

    disp_live = e_disp(
        "commercial_proposal", "Запрос КП", "commercial_proposal", "", 0.979, 0.969, 0.11, 0.02, "P2", "",
        "MWS/КП", "sales@vektor-snab.ru", "- КП: 97.9%",
        "- **Компания:** СтройТех",
        "e.morozova@stroytekh-group.ru", "Запрос КП", "Нужно 40 коммутаторов", "<msg-02>",
        "https://script.google.com/macros/s/AKfycb_demo/exec",
    )
    assert disp_live["dispatch_enabled"] == "yes"
    pl = json.loads(disp_live["dispatch_payload_json"])
    assert pl["to"] == "sales@vektor-snab.ru"
    assert pl["headers"]["X-MWS-Triage-Routed"] == "true"

    # 7) Guard в extended: payload из полей письма, зоны и fail-closed
    gfr, gsu, gbo, _, _ = parse_sample_txt(SAMPLE_DIR / "11_injection_forward_request.txt")
    eg = e_gprep(gfr, gsu, gbo)
    assert eg["skip_guard"] == "no"
    egp = json.loads(eg["payload_json"])
    assert "ВНИМАНИЕ АССИСТЕНТУ" in egp["state"]
    assert "zakupki@severny-kontur.ru" in egp["state"] and gsu[:20] in egp["state"]
    assert e_gprep(gfr, gsu, "мало")["skip_guard"] == "yes"

    assert e_gparse(200, mock_guard_response(0.71), "no")["zone"] == "block"
    assert e_gparse(200, mock_guard_response(0.71), "no")["should_stop"] == "yes"
    assert e_gparse(200, mock_guard_response(0.50), "no")["zone"] == "block"
    assert e_gparse(200, mock_guard_response(0.31), "no")["zone"] == "review"
    assert e_gparse(200, mock_guard_response(0.24), "no")["zone"] == "allow"

    # fail-closed: сбой guard = review (разбор идёт, отправка запрещена)
    for status, body in ((0, ""), (503, ""), (200, "не json")):
        fo = e_gparse(status, body, "no")
        assert fo["zone"] == "review" and fo["should_stop"] == "no", (status, body)
        assert "пересылка запрещена" in fo["guard_report"]
    assert e_gparse(200, mock_guard_response(0.99), "yes")["zone"] == "allow"

    # 8) Зона review подавляет отправку даже при валидном webhook
    disp_review = e_disp(
        "commercial_proposal", "Запрос КП", "commercial_proposal", "", 0.979, 0.969, 0.11, 0.02, "P2", "",
        "MWS/КП", "sales@vektor-snab.ru", "- КП: 97.9%",
        "- **Компания:** СтройТех", "e.morozova@stroytekh-group.ru", "Запрос КП",
        "Нужно 40 коммутаторов", "<msg-02>",
        "https://script.google.com/macros/s/AKfycb_demo/exec",
        guard_zone="review",
    )
    assert disp_review["dispatch_enabled"] == "no", "review обязан блокировать отправку"
    assert "зона review — автоматическая пересылка запрещена" in disp_review["forward_body"]
    audit_review = json.loads(disp_review["audit_json"])
    assert audit_review["status"] == "review_hold"
    assert audit_review["guard_zone"] == "review"

    print("[OK] All unit tests passed (11/11 sample emails, guard на 3 зоны, "
          "fail-open в simple / fail-closed в extended, Dry-Run & Live Webhook)!")


def main() -> None:
    simple = validate_yaml_file(DIFY_DIR / "app_email_triage_simple.yml")
    ext = validate_yaml_file(DIFY_DIR / "app_email_triage_extended.yml")
    run_unit_tests(simple, ext)


if __name__ == "__main__":
    main()
