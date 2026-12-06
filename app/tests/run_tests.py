"""
테스트 (담당: 김진웅) — 실행:  python app/tests/run_tests.py

파이프라인·연결 코드·파일 입출력만 테스트한다.
팀원 모듈 자체의 탐지·마스킹 규칙은 각 담당자가 테스트한다.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import adapters
from pipeline import merge_entities, validate_entities


def _seg(text, seg_id="line_1"):
    return [{"seg_id": seg_id, "text": text, "meta": {}}]


# ---------- 연결 코드 (adapters.py) ----------
def test_regex_output_converted_to_common_format():
    segs = _seg("주민번호: 990101-1234567")
    ents = adapters.detect_regex(segs)
    assert ents == [{"seg_id": "line_1", "start": 6, "end": 20, "type": "RRN",
                     "text": "990101-1234567", "source": "regex"}], ents
    validate_entities(ents, segs, "regex_detector")   # 공통 형식 검사 통과


def test_type_names_converted():
    types = {e["type"] for e in adapters.detect_regex(_seg("계좌 110-123-456789 카드 1234-5678-9012-3456"))}
    assert "ACCOUNT" in types and "CARD" in types
    assert "BANK_ACCOUNT" not in types and "CARD_NUMBER" not in types


class _RecordMasking:
    """마스킹 모듈 대신 끼워서, 연결 코드가 무엇을 넘기는지 기록"""
    def __enter__(self):
        self.calls, self.original = [], adapters.masking.apply_masking
        def fake(text, results):
            self.calls.append((text, results))
            return "MASKED"
        adapters.masking.apply_masking = fake
        return self

    def __exit__(self, *a):
        adapters.masking.apply_masking = self.original


def test_masking_called_with_module_format():
    """마스킹 모듈에 탐지 항목마다 모듈 형식(value 키, 모듈 타입 이름)으로 넘기는지"""
    segs = _seg("주민 990101-1234567, 계좌 110-123-456789")
    ents = merge_entities(adapters.detect_regex(segs), [])
    with _RecordMasking() as rec:
        out = adapters.apply_masking(segs, ents)
    assert sorted((r[0]["type"], t) for t, r in rec.calls) == \
        [("BANK_ACCOUNT", "110-123-456789"), ("RRN", "990101-1234567")], rec.calls
    for t, results in rec.calls:
        assert results == [{"type": results[0]["type"], "value": t, "start": 0, "end": len(t)}]
    assert out == [{**segs[0], "text": "주민 MASKED, 계좌 MASKED"}]


def test_masking_skips_segments_without_entities():
    segs = _seg("개인정보 없음") + _seg("전화 010-1234-5678", "line_2")
    ents = merge_entities(adapters.detect_regex(segs), [])
    with _RecordMasking() as rec:
        out = adapters.apply_masking(segs, ents)
    assert [t for t, _ in rec.calls] == ["010-1234-5678"]   # 탐지 없는 줄은 모듈을 부르지 않음
    assert [s["text"] for s in out] == ["개인정보 없음", "전화 MASKED"]


def _run(text):
    segs = _seg(text)
    rx = adapters.detect_regex(segs)
    return adapters.apply_masking(segs, merge_entities(rx, adapters.detect_ner(segs, rx)))[0]["text"]


def test_card_spacing_kept():
    out = _run("카드 4321 8765 2109 6543의 승인")
    assert out == "카드 4321 87** **** 6543의 승인", out     # ISMS-P: 7~12번째, 띄어쓰기 유지


def test_org_not_masked():
    assert _run("한국은행 기준금리 발표") == "한국은행 기준금리 발표"
    assert _run("고객센터로 문의하세요") == "고객센터로 문의하세요"


def test_label_between_name_and_number():
    assert _run("하이픈 없는 주민번호: 9505052345678").startswith("하이픈 없는 주민번호: ")
    assert _run("김철수 010-1234-5678").startswith("김*수")         # 라벨 없이 붙은 번호 → 이름
    assert _run("성명: 박서준").endswith("박*준")                   # 라벨 근거는 그대로


def test_isms_p_display_limits():
    """ISMS-P 3.2.3 표시제한 예시와 같은 위치를 가리는지"""
    assert _run("연락처 010-1234-5678") == "연락처 010-****-5678"
    assert _run("카드 4558-1234-5678-3872") == "카드 4558-12**-****-3872"


def test_new_regex_types_masked():
    for text, raw in [("차량 12가 3456", "12가 3456"), ("사업자등록번호 124-81-54325", "124-81-54325"),
                      ('AWS_KEY = "AKIA3F7QZLM2XKPVD9WR"', "AKIA3F7QZLM2XKPVD9WR")]:
        assert raw not in _run(text), text


def test_every_type_has_masking_rule():
    """파이프라인의 모든 타입이 마스킹 모듈의 규칙 이름으로 연결되는지
    (실패하면 마스킹 쪽 이름이 바뀐 것 → adapters.PIPELINE_TO_MASKING 수정)"""
    rules = set(adapters.masking.MASK_FUNCTIONS)
    missing = [t for t in ["RRN", "PHONE", "EMAIL", "ACCOUNT", "CARD", "IP_ADDRESS", "NAME", "ADDRESS"]
               if adapters.PIPELINE_TO_MASKING.get(t, t) not in rules]
    assert not missing, f"마스킹 규칙과 연결되지 않은 타입: {missing}"


def test_card_and_ip_use_masking_rules():
    segs = _seg("카드 1234-5678-9012-3456 IP 192.168.0.15")
    out = adapters.apply_masking(segs, merge_entities(adapters.detect_regex(segs), []))[0]["text"]
    expected = ("카드 " + adapters.masking.MASK_FUNCTIONS["CREDIT_CARD"]("1234-5678-9012-3456")
                + " IP " + adapters.masking.MASK_FUNCTIONS["IP"]("192.168.0.15"))
    assert out == expected, out


def test_ner_connected_in_common_format():
    """이나연님 NER 결과가 공통 형식(이름 변환 포함)으로 넘어오는지"""
    segs = _seg("배송 주소: 서울특별시 가상구 테스트로 123")
    ents = adapters.detect_ner(segs, adapters.detect_regex(segs))
    validate_entities(ents, segs, "ner_detector")
    assert [(e["type"], e["text"], e["source"]) for e in ents] == \
        [("ADDRESS", "서울특별시 가상구 테스트로 123", "ner")], ents
    assert all(0 <= e["score"] <= 1 for e in ents)


def test_ner_types_have_masking_rule():
    rules = set(adapters.masking.MASK_FUNCTIONS)
    for t in ("NAME", "ADDRESS"):
        assert adapters.PIPELINE_TO_MASKING.get(t, t) in rules, t


def test_masked_output_hides_full_values():
    """규칙이 무엇이든 원래 번호가 통째로 남아 있으면 안 됨"""
    text = "주민 990101-1234567 전화 010-1234-5678 계좌 110-123-456789 메일 hong@example.com"
    segs = _seg(text)
    out = adapters.apply_masking(segs, merge_entities(adapters.detect_regex(segs), []))[0]["text"]
    for raw in ["990101-1234567", "010-1234-5678", "110-123-456789", "hong@example.com"]:
        assert raw not in out, out


# ---------- 결과 합치기 (pipeline.py) ----------
def test_merge_removes_overlap():
    # 같은 번호가 전화번호·계좌번호로 동시에 잡혀도 하나만 남음
    ents = merge_entities(adapters.detect_regex(_seg("연락처 010-1234-5678")), [])
    assert [e["type"] for e in ents] == ["PHONE"], ents


def test_merge_prefers_regex_for_structured():
    regex = [{"seg_id": "s", "start": 0, "end": 13, "type": "PHONE", "text": "x", "source": "regex"}]
    ner = [{"seg_id": "s", "start": 0, "end": 20, "type": "ADDRESS", "text": "x", "source": "ner"}]
    assert merge_entities(regex, ner) == regex


from test_fileio import *  # noqa: E402,F401,F403  파일 입출력·파이프라인 테스트


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_")]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  통과  {name}")
        except Exception as e:
            failed += 1
            print(f"  실패  {name}  {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} 통과")
    sys.exit(1 if failed else 0)
