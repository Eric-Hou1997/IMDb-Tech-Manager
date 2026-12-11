#!/usr/bin/env python3
"""Compare new Rust pure functions with the unchanged legacy Python engine.

Only repository fixtures and in-memory requests are used. No HTTP or credentials.
Build `cargo build -p itm-core --example characterize` in rewrite/src-tauri first.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("legacy", ROOT / "macos/engine/mac-engine.py")
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)
binary = Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "rewrite/src-tauri/target")) / "debug/examples/characterize"


def rust(value):
    return json.loads(subprocess.check_output([str(binary)], input=json.dumps(value, ensure_ascii=False), text=True))


for fixture in sorted((ROOT / "macos/tests/fixtures").glob("*.nfo")):
    raw = fixture.read_bytes().decode("utf-8-sig")
    actual = rust({"mode": "nfo", "raw": raw})
    identity = legacy.inspect_nfo(raw)
    assert actual["title"] == identity["title"], fixture.name
    assert actual["year"] == identity["year"], fixture.name
    assert actual["imdb"] == legacy.imdb_id(raw), fixture.name
    old = legacy.existing_tech_object(raw)
    old_tags=legacy._tag_rows(raw,old)
    assert [(t['value'],t['ownership']) for t in actual['tags']]==[(t['value'],t['ownership']) for t in old_tags],fixture.name
    if old:
        expected = {k: v for k, v in old["specs"].items() if v}
        assert actual["specs"] == expected, (fixture.name, actual["specs"], expected)
    print("PASS NFO identity and effective specs:", fixture.name)

specs = {"Camera": ["ARRI (IMAX)", "Sony"], "Runtime": ["124 min"], "Sound mix": ["Dolby Atmos"]}
for protocol in ("openai", "anthropic"):
    cfg = {"protocol": protocol, "provider": "qwen", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-plus", "prompt": legacy.DEFAULT_AI_PROMPT, "output_language": "zh-CN", "temperature": 0, "top_p": 1, "max_tokens": 2000, "thinking_mode": "off", "prompt_cache_mode": "on", "json_mode": True, "extra_body": {}}
    old_cfg = {**cfg, "api_protocol": protocol, "extra_body": "{}"}
    producer = legacy._build_openai_request if protocol == "openai" else legacy._build_anthropic_request
    expected = producer(specs, old_cfg, True, True, [])
    actual = rust({"mode": "request", "config": cfg, "specs": specs})
    # JSON key ordering in the compact user payload is not a semantic change.
    index = 1 if protocol == "openai" else 0
    expected["messages"][index]["content"] = json.loads(expected["messages"][index]["content"])
    actual["messages"][index]["content"] = json.loads(actual["messages"][index]["content"])
    assert actual == expected, protocol
    print("PASS request, default prompt and thinking/cache policy:", protocol)

payload = {"runtimes": {"edges": [{"node": {"displayableProperty": {"value": {"plainText": "2h 4m"}}, "seconds": 7440}}]}, "technicalSpecifications": {"cameras": {"items": [{"camera": "ARRI", "attributes": [{"text": "IMAX"}]}, {"camera": "Sony"}, {"camera": "Sony"}]}}}
source = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(payload) + '</script>'
expected, found = legacy.parse_next_data_specs(source)
assert found
assert rust({"mode": "next-data", "data": payload}) == expected
print("PASS structured IMDb parser:", "ten fields and separate bullets")
entity_payload = {"runtimes":{"edges":[]},"technicalSpecifications":{"cameras":{"items":[{"camera":"Bausch &amp; Lomb","attributes":[{"text":"scope &amp; format"}]}]},"soundMixes":{"items":[{"text":"Mono &amp; Stereo"}]}}}
entity_old, _ = legacy.parse_next_data_specs('<script id="__NEXT_DATA__">'+json.dumps(entity_payload)+'</script>')
assert rust({"mode":"next-data","data":entity_payload}) == entity_old
print('PASS structured source HTML entities: values and attributes')

for case in json.loads((ROOT / 'tools/rewrite/fixtures/imdb-html-lines.json').read_text()):
    source = '<link rel="canonical" href="https://www.imdb.com/title/tt1234567/technical/">' + case['body']
    expected, _, parser = legacy.extract_specs(source)
    assert parser == case.get('legacy_parser','html-lines'), (case['name'],parser)
    assert {k:v for k,v in expected.items() if v} == case.get('legacy_expected',case['expected']), case['name']
    actual = rust({'mode':'html-page','page':source})
    assert {k:v for k,v in actual.items() if v} == case['expected'], case['name']
    if 'legacy_expected' not in case:
        assert actual == expected, case['name']
    else:
        print('KNOWN OLD BUG corrected:', case['known_old_bug'])
    print('PASS actual legacy HTML text fallback:', case['name'])

rule_cases = [
    "Panavision B- and C-Series Lenses",
    "Panavision C-, D-, E- and H-Series Lenses, Sony Venice (aerial shots)",
    "Zeiss Ultra Prime and Angenieux Optimo Lenses",
    "ARRI ALEXA (IMAX, scenes), Canon C300 (underwater shots)",
    "Bell and Howell 2709, Sony F65",
    "Arri Alexa Mini, Panavision Primo, Retro C-, E-, G- and T-Series Lenses",
    "Arri Alexa XT Plus, Panavision Primo, Retro C-, E-, G- T-Series, ATZ and AWZ2 Lenses",
    "中文品牌 [镜头, 备注]; Sony &amp; Canon Lenses",
    "STRASSE, Straße, ARRI&nbsp;Alexa",
]
for value in rule_cases:
    specs = {"Camera": [value], "Sound mix": ["DTS (DTS:X)", "Dolby Atmos (theatrical)"], "Aspect ratio": ["2.39 : 1 (theatrical)"], "Negative Format": ["35 mm"]}
    assert rust({"mode": "rules", "specs": specs}) == legacy.local_tag_entries(specs), value
    print("PASS local rules, provenance and order:", value)

# Cache identity must match the actual old encoder, not just equivalent JSON.
# In particular 0.0 != 0 and extra_body is an exact string in the Python hash.
for protocol in ("openai", "anthropic"):
    for temperature in (0.0, -0.0, 1.0, 0.7, 0.0001, 0.00001, 1e-7, 1.234567890123456e-12):
        extra = '{ "stream": false, "nested": {"中文": [1, 2]} }'
        cfg = {"protocol": protocol, "provider": "qwen", "base_url": "https://provider.example/v1", "model": "qwen-plus", "prompt": "  自定义提示词\n保留内容  ", "output_language": "zh-CN", "temperature": temperature, "top_p": 1.0, "max_tokens": 2000, "thinking_mode": "off", "prompt_cache_mode": "auto", "json_mode": True, "extra_body": json.loads(extra)}
        old_cfg = {**cfg, "api_protocol": protocol, "extra_body": extra, "json_mode": "auto"}
        specs = {"Camera": ["ARRI 中文"], "Runtime": ["999 min"]}
        existing = [{"value": "原始标签", "source": "ai"}, {"value": "Rule tag", "source": "rules"}]
        expected = legacy._ai_cache_key(specs, old_cfg, existing)
        actual = rust({"mode": "legacy-ai-cache-key", "settings": {"config": cfg, "json_mode": "auto"}, "specs": specs, "existing": existing, "extra_body": extra})
        assert actual == expected, (protocol, temperature, actual, expected)
        path="/fixture/中文电影.nfo"
        expected_failure=legacy._failure_fingerprint(path,specs,old_cfg,"schema-invalid")
        actual_failure=rust({"mode":"legacy-ai-failure-fingerprint","path":path,"kind":"schema-invalid","settings":{"config":cfg,"json_mode":"auto"},"specs":specs,"extra_body":extra})
        assert actual_failure==expected_failure,(protocol,temperature,actual_failure,expected_failure)
    print("PASS exact legacy AI cache key: protocol, Unicode, floats and raw extra_body:", protocol)
    print("PASS exact legacy AI failure fingerprint: full specs, endpoint and retry parameters:",protocol)

connection_specs=json.loads((ROOT/'rewrite/src-tauri/core/assets/ai-connection-test-specs.json').read_text())
assert rust({'mode':'connection-specs'})=={k:connection_specs.get(k,[]) for k in legacy.SECTIONS}
print('PASS connection-test specs: same ten-field sample as actual legacy ai_test characterization')
