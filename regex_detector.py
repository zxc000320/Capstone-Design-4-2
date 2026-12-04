"""
정규식 기반 개인정보 탐지

작성·관리 이력
    - 박주아: 최초 작성 (2026-09-28, 커밋 bb46a85 · 6c722bd)
              → 이 버전 이후로는 박주아가 수정하지 않음 (취업으로 2026-11 팀 활동 종료)
    - 김진웅: 2026-11-27부터 이어받아 수정·관리 (아래 "바뀐 점" 전부)

detect_text(text) -> [{"type", "value", "start", "end"}, ...]
    type: RRN, PHONE, EMAIL, BANK_ACCOUNT, CARD_NUMBER, IP_ADDRESS
    (함수 이름·결과 형식·타입 이름은 처음 버전과 같다. 연결 코드와 마스킹 모듈이 이 형식을 쓴다.)

박주아 최종 버전(6c722bd)에서 바뀐 점 (김진웅 수정)
    - \\b 대신 앞뒤 숫자 여부로 경계를 판단: 한글·조사에 붙은 번호도 탐지
      (예: "010-9876-5432로", "담당자010-3333-4444", "담당자메일park.minsu@example.com")
    - 주민등록번호: 외국인등록번호(성별 자리 5~8)와 하이픈 없는 번호까지 탐지
    - 전화번호: 하이픈 없는 휴대폰 번호, 유선전화(02-, 031- 등) 추가
    - 카드번호: 구분자가 섞인 숫자(1234-5678 9012-3456 등)는 제외
    - 계좌번호: 전화·카드·날짜와 겹치지 않게 자릿수(10~14자리)로 제한하고,
      "접수번호", "주문번호" 같은 말 바로 뒤의 번호는 제외.
      "계좌", "입금", 은행 이름 바로 뒤에서는 하이픈 없는 번호도 탐지
    - IP 주소: 각 자리가 0~255인 경우만
    - 같은 위치를 여러 종류로 잡으면 하나만 남김 (주민번호 > 카드 > 전화 > 이메일 > IP > 계좌)
"""
import re

_OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"

# 탐지할 개인정보 정규식 패턴 모음 (계좌번호는 아래 별도 함수로 판단)
PATTERNS = {
    # 주민등록번호·외국인등록번호: 생년월일 6자리 + (하이픈/공백) + 성별자리 1~8 + 6자리
    "RRN": r"(?<![\d-])\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[- ]?[1-8]\d{6}(?![\d-])",
    # 휴대폰(하이픈 있음/없음) + 유선전화(하이픈 필수: 02, 031~064, 070)
    "PHONE": r"(?<![\d-])(?:01[016789]-?\d{3,4}-?\d{4}"
             r"|0(?:2|3[1-3]|4[1-4]|5[1-5]|6[1-4]|70)-\d{3,4}-\d{4})(?![\d-])",
    # 이메일: 앞에 한글이 붙어 있어도 아이디 전체를 잡는다
    "EMAIL": r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z])",
    # 카드번호: 4-4-4-4, 구분자(하이픈/공백/없음)는 한 가지로 통일된 경우만
    "CARD_NUMBER": r"(?<![\d-])\d{4}([- ]?)\d{4}\1\d{4}\1\d{4}(?![\d-])",
    # IP 주소: 각 자리 0~255
    "IP_ADDRESS": rf"(?<![\d.]){_OCTET}(?:\.{_OCTET}){{3}}(?!\.?\d)",
}

# 계좌번호 후보: 숫자 덩어리 3~4개를 하이픈으로 연결 (예: 110-123-456789, 123456-12-123456)
_ACCOUNT_HYPHEN = re.compile(r"(?<![\d-])\d{2,6}(?:-\d{2,6}){2,3}(?![\d-])")
# "계좌"·은행 이름 바로 뒤의 하이픈 없는 계좌번호
_ACCOUNT_PLAIN = re.compile(r"(?<![\d-])\d{10,14}(?![\d-])")

_BANKS = ("국민|신한|우리|하나|농협|기업|산업|수협|씨티|SC제일|제일|카카오뱅크|카카오|케이뱅크|토스뱅크|토스"
          "|우체국|새마을금고|신협|부산|대구|광주|전북|경남|제주|IBK|KB|NH")
# 이 말이 번호 바로 앞(15자 이내)에 있으면 계좌번호로 본다
_ACCOUNT_CONTEXT = re.compile(rf"(계좌|입금|송금|이체|환불|{_BANKS})[^\n]{{0,15}}$")
# 이 말이 번호 바로 앞에 있으면 계좌번호가 아니다
_NOT_ACCOUNT_CONTEXT = re.compile(
    r"(접수|주문|사건|문서|관리|송장|운송장|예약|신청|등록|일련|제품|모델|품목|티켓|요청|민원|결재|발급|회원|사번|학번)"
    r"\s*(번호|No\.?|NO\.?)?\s*[:：]?\s*$")

# 같은 위치를 여러 종류로 잡았을 때 남길 순서
_PRIORITY = {"RRN": 6, "CARD_NUMBER": 5, "PHONE": 4, "EMAIL": 3, "IP_ADDRESS": 2, "BANK_ACCOUNT": 1}

_COMPILED = {t: re.compile(p) for t, p in PATTERNS.items()}


def _find_accounts(text):
    for m in _ACCOUNT_HYPHEN.finditer(text):
        before = text[max(0, m.start() - 15):m.start()]
        if not 10 <= len(m.group().replace("-", "")) <= 14:   # 날짜(8자리)·카드(16자리) 제외
            continue
        if _NOT_ACCOUNT_CONTEXT.search(before) and not _ACCOUNT_CONTEXT.search(before):
            continue
        yield m
    for m in _ACCOUNT_PLAIN.finditer(text):
        if _ACCOUNT_CONTEXT.search(text[max(0, m.start() - 15):m.start()]):
            yield m


def detect_text(text):
    """텍스트 내 개인정보 위치 및 값 탐지"""
    candidates = []
    for info_type, pattern in _COMPILED.items():
        for match in pattern.finditer(text):
            candidates.append({"type": info_type, "value": match.group(),
                               "start": match.start(), "end": match.end()})
    for match in _find_accounts(text):
        candidates.append({"type": "BANK_ACCOUNT", "value": match.group(),
                           "start": match.start(), "end": match.end()})

    # 겹치는 탐지는 우선순위가 높고 긴 것 하나만 남긴다
    candidates.sort(key=lambda r: (_PRIORITY[r["type"]], r["end"] - r["start"]), reverse=True)
    results = []
    for r in candidates:
        if all(r["end"] <= k["start"] or k["end"] <= r["start"] for k in results):
            results.append(r)
    results.sort(key=lambda r: r["start"])
    return results


def detect_file(file_path):
    """파일(txt, log, py 등) 읽어서 탐지"""
    try:
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
        return detect_text(content)
    except Exception as e:
        print(f"파일 읽기 에러 ({file_path}): {e}")
        return []
