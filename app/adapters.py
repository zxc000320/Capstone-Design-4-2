"""
모듈 연결 (담당: 김진웅)

팀원 모듈은 수정하지 않고 그대로 호출한다.
이 파일은 각 모듈의 입출력을 파이프라인 공통 형식으로 바꿔주는 역할만 한다.

    regex_detector.detect_text(text) → [{"type", "value", "start", "end"}]   (박주아)
    masking.apply_masking(text, results) → str                              (최동명)
    backup_history.history_manager.record_history(...)                      (김재민)
    pii.ner_engine.NerEngine.detect(text) → [pii.types.Entity]               (이나연)
    pii.fusion (corroborate, propagate_document_level, resolve_overlaps, decide) (이나연)

파이프라인 공통 형식 (Entity):
    {"seg_id", "start", "end", "type", "text", "source"}

모듈 쪽 형식이 바뀌면 이 파일만 맞춰 고치면 된다.
"""
import os
import sys

# 팀원 모듈은 app 폴더 바깥(저장소 맨 위)에 있으므로 그 위치를 import 경로에 추가
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

# 팀원 파일 옆에 __pycache__ 폴더가 생기지 않게
sys.dont_write_bytecode = True

import re  # noqa: E402

import regex_detector  # noqa: E402
import masking  # noqa: E402
from backup_history.history_manager import record_history, get_history, LOG_FILE  # noqa: E402

# 타입 이름은 모듈마다 다를 수 있으므로 모듈별로 따로 변환한다.
# 파이프라인 공통 이름: RRN, PHONE, EMAIL, ACCOUNT, CARD, IP_ADDRESS, NAME, ADDRESS

# 정규식 탐지(박주아)가 쓰는 이름 → 파이프라인 이름
DETECTOR_TO_PIPELINE = {
    "BANK_ACCOUNT": "ACCOUNT",
    "CARD_NUMBER": "CARD",
}

# 파이프라인 이름 → 마스킹(최동명) MASK_FUNCTIONS에 등록된 이름
PIPELINE_TO_MASKING = {
    "ACCOUNT": "BANK_ACCOUNT",
    "CARD": "CREDIT_CARD",
    "IP_ADDRESS": "IP",
}


def detect_regex(segments):
    """정규식 탐지: 문단·줄마다 detect_text()를 호출하고 공통 형식으로 변환"""
    entities = []
    for seg in segments:
        for r in regex_detector.detect_text(seg["text"]):
            entities.append({
                "seg_id": seg["seg_id"],
                "start": r["start"],
                "end": r["end"],
                "type": DETECTOR_TO_PIPELINE.get(r["type"], r["type"]),
                "text": r["value"],
                "source": "regex",
            })
    return entities


# ---------------------------------------------------------------- NER (이나연)
# 이나연님 판정 등급 중 마스킹할 등급. "자동처리"는 확실, "검토필요"는 사람 확인 권장.
# 이 프로그램에는 사람이 확인하는 화면이 없으므로, 놓치는 것보다 더 가리는 쪽을 택해 둘 다 마스킹한다.
NER_MASK_DECISIONS = ("자동처리", "검토필요")

# 이나연님 결과 중 넘기지 않을 종류. 기관명(ORG)은 이나연님 코드에서도 민감도 0(개인정보 아님)이고,
# 가리면 "한국은행", "고객센터" 같은 일반 명칭까지 지워져 문서가 망가진다.
NER_EXCLUDE_TYPES = ("ORG",)

# 이름 후보와 옆 번호 사이에 이 말이 있으면, 그 번호는 라벨의 것이지 이름 후보의 근거가 아니다.
# 예) "하이픈 없는 주민번호: 950505…" → '하이픈'은 이름이 아님 / "김철수 010-…" → 이름
_LABEL_BETWEEN = re.compile(
    r"주민|등록번호|외국인|전화|연락처|휴대|핸드폰|번호|계좌|카드|이메일|메일|주소|IP|생년|[:：]")

# 이름 판단 근거가 '성씨 사전 일치'와 '옆 번호(교차)'뿐인 약한 후보인지
_WEAK_EVIDENCE = ("사전:성씨", "교차:")

# 이나연님 EntityType 이름 → 파이프라인 이름
NER_TO_PIPELINE = {
    "PERSON": "NAME",
    "ADDRESS": "ADDRESS",
    "ORG": "ORG",
    "BIRTH": "BIRTH",
}

# 파이프라인 정형 정보 → 이나연님 EntityType 이름 (주변 방증으로만 사용)
PIPELINE_TO_NER_WITNESS = {
    "RRN": "RRN", "PHONE": "PHONE", "EMAIL": "EMAIL",
    "ACCOUNT": "ACCOUNT", "CARD": "CARD", "IP_ADDRESS": "IP",
}

_ner_engine = None


def _only_label_witness(entity, text, witnesses):
    """약한 이름 후보가 옆 번호 덕분에 올라왔는데, 그 번호와 후보 사이에 라벨이 끼어 있으면 True.

    이나연님 판정 규칙(fusion)은 그대로 두고, 연결 쪽에서 '그 번호가 정말 이 이름의 것인지'만 확인한다.
    """
    if not all(ev.startswith(_WEAK_EVIDENCE) for ev in entity.evidence):
        return False          # 호칭·직함·라벨 등 다른 근거가 있으면 그대로 둔다
    near = [w for w in witnesses if abs(w.start - entity.end) <= 40 or abs(entity.start - w.end) <= 40]
    if not near:
        return False
    for w in near:
        between = text[entity.end:w.start] if w.start >= entity.end else text[w.end:entity.start]
        if not _LABEL_BETWEEN.search(between):
            return False      # 라벨 없이 바로 이어진 번호가 하나라도 있으면 이름의 근거로 인정
    return True


def _get_ner_engine():
    """NER 엔진은 한 번만 만든다. 사전·규칙 방식만 사용 (AI 모델은 별도 설치가 필요해 끔)."""
    global _ner_engine
    if _ner_engine is None:
        from pii.ner_engine import build_engine
        _ner_engine = build_engine(use_model=False)
    return _ner_engine


def detect_ner(segments, regex_entities=()):
    """NER 탐지: 이나연님 엔진과 판정 규칙을 그대로 사용

    1. 문단·줄마다 NerEngine.detect()로 이름·주소 등 후보를 찾는다.
    2. 같은 문단의 정규식 탐지 결과를 '주변 방증'으로 넘겨 신뢰도를 보강한다 (corroborate).
    3. 문서 전체에서 확정된 표현은 다른 위치에도 같은 판정을 적용한다 (propagate_document_level).
    4. 문단마다 겹침을 정리하고 판정(decide)해서 NER_MASK_DECISIONS 등급만 넘긴다.
    정규식 방증은 신뢰도 계산에만 쓰고, 정형 정보 자체는 정규식 결과(박주아)를 그대로 쓴다.
    """
    from pii.fusion import (FusionConfig, corroborate, decide,
                            propagate_document_level, resolve_overlaps)
    from pii.types import Entity as NerEntity, EntityType

    engine = _get_ner_engine()
    cfg = FusionConfig()

    witnesses_by_seg = {}
    for e in regex_entities:
        name = PIPELINE_TO_NER_WITNESS.get(e["type"])
        if name:
            witnesses_by_seg.setdefault(e["seg_id"], []).append(NerEntity(
                start=e["start"], end=e["end"], text=e["text"], etype=EntityType[name],
                confidence=0.9, engines={"regex"}))

    seg_text = {seg["seg_id"]: seg["text"] for seg in segments}
    pools, ner_ids = {}, set()
    for seg in segments:
        found = engine.detect(seg["text"])
        if not found:
            continue
        ner_ids.update(id(x) for x in found)
        pools[seg["seg_id"]] = corroborate(witnesses_by_seg.get(seg["seg_id"], []) + found)

    propagate_document_level([x for pool in pools.values() for x in pool])

    entities = []
    for seg_id, pool in pools.items():
        for x in resolve_overlaps(pool):
            if id(x) not in ner_ids or decide(x, cfg).value not in NER_MASK_DECISIONS:
                continue
            if x.etype.name in NER_EXCLUDE_TYPES:
                continue
            if x.etype.name == "PERSON" and _only_label_witness(x, seg_text[seg_id],
                                                                witnesses_by_seg.get(seg_id, [])):
                continue
            entities.append({
                "seg_id": seg_id,
                "start": x.start,
                "end": x.end,
                "type": NER_TO_PIPELINE.get(x.etype.name, x.etype.name),
                "text": x.text,
                "source": "ner",
                "score": round(x.confidence, 3),
            })
    return entities


def apply_masking(segments, entities):
    """마스킹: 문단·줄마다 apply_masking()을 호출. 모듈이 쓰는 형식(value, 타입 이름)으로 되돌려 넘긴다.

    반환: 마스킹된 segments (순서·seg_id는 입력과 동일)
    """
    by_seg = {}
    for e in entities:
        by_seg.setdefault(e["seg_id"], []).append({
            "type": PIPELINE_TO_MASKING.get(e["type"], e["type"]),
            "value": e["text"],
            "start": e["start"],
            "end": e["end"],
        })

    new_segments = []
    for seg in segments:
        results = by_seg.get(seg["seg_id"])
        text = seg["text"]
        # 뒤에서부터 하나씩 바꿔야 앞쪽 위치가 밀리지 않는다
        for r in sorted(results or [], key=lambda r: r["start"], reverse=True):
            masked = masking.apply_masking(r["value"], [{**r, "start": 0, "end": len(r["value"])}])
            text = text[:r["start"]] + _keep_separators(r["value"], masked) + text[r["end"]:]
        new_segments.append({**seg, "text": text})
    return new_segments


def _keep_separators(original, masked):
    """마스킹 결과에서 원래 있던 띄어쓰기·하이픈이 빠졌으면 같은 자리에 다시 넣는다.
    예) "4321 8765 2109 6543" → 모듈 결과 "43218765****6543" → "4321 8765 **** 6543"
    글자 수가 딱 맞을 때만 복원하고, 아니면 모듈 결과를 그대로 쓴다."""
    seps = " -"
    core = [c for c in original if c not in seps]
    if masked == original or len(masked) != len(core) or any(c in seps for c in masked):
        return masked
    chars = iter(masked)
    return "".join(c if c in seps else next(chars) for c in original)


def save_history(input_path, output_path, detection_count, check_only, status, error=None):
    """이력 기록: 김재민님 record_history()를 그 모듈의 README에 적힌 규칙대로 호출

    - 처리 방식: 마스킹은 "masking", 점검만은 "check"
    - 상태: "success" 또는 "failed"
    - 오류 메시지에는 개인정보 원문을 넣지 않는다 (파이프라인 오류 메시지는 원문을 포함하지 않음)
    이력은 실행 위치 기준 logs/history.jsonl에 쌓인다 (run.bat은 저장소 맨 위에서 실행)
    """
    return record_history(
        original_file=input_path,
        output_path=output_path,
        detection_count=detection_count,
        processing_type="check" if check_only else "masking",
        status=status,
        error_message=error,
    )


def load_history():
    """이력 조회: 김재민님 get_history() 그대로 호출 (기록한 순서대로 반환)"""
    return get_history()


def history_file_path():
    """이력 파일 위치 (실행 위치 기준 logs/history.jsonl)"""
    return os.path.abspath(str(LOG_FILE))
