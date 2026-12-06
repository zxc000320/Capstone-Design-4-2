"""
정규식 탐지(regex_detector.py) 테스트
실행: 저장소 맨 위 폴더에서  python -m unittest discover -s tests -p "test_*.py"
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from regex_detector import detect_text  # noqa: E402


def found(text):
    return [(r["type"], r["value"]) for r in detect_text(text)]


class TestFormat(unittest.TestCase):
    def test_result_format_unchanged(self):
        """연결 코드·마스킹 모듈이 쓰는 형식 그대로인지"""
        r = detect_text("주민번호: 990101-1234567")
        self.assertEqual(r, [{"type": "RRN", "value": "990101-1234567", "start": 6, "end": 20}])

    def test_value_matches_position(self):
        text = "연락처 010-9876-5432로, 계좌 110-123-456789이며 메일 a@b.com"
        for r in detect_text(text):
            self.assertEqual(text[r["start"]:r["end"]], r["value"])


class TestKoreanParticles(unittest.TestCase):
    """한글·조사가 번호에 바로 붙어 있는 경우"""
    def test_phone_with_particle(self):
        self.assertEqual(found("연락처 010-9876-5432로 안내"), [("PHONE", "010-9876-5432")])

    def test_phone_glued_before(self):
        self.assertEqual(found("담당자010-3333-4444"), [("PHONE", "010-3333-4444")])

    def test_account_with_particle(self):
        self.assertEqual(found("변경 계좌는 국민 123456-78-901234이며"),
                         [("BANK_ACCOUNT", "123456-78-901234")])

    def test_card_with_particle(self):
        self.assertEqual(found("카드 4321 8765 2109 6543의 승인"),
                         [("CARD_NUMBER", "4321 8765 2109 6543")])

    def test_rrn_glued(self):
        self.assertEqual(found("주민번호990101-1234567을"), [("RRN", "990101-1234567")])

    def test_email_glued_keeps_whole_id(self):
        self.assertEqual(found("담당자메일park.minsu@example.com"),
                         [("EMAIL", "park.minsu@example.com")])


class TestRRN(unittest.TestCase):
    def test_foreigner(self):
        self.assertEqual(found("외국인등록번호 900101-5123456"), [("RRN", "900101-5123456")])

    def test_no_hyphen(self):
        self.assertEqual(found("9505052345678"), [("RRN", "9505052345678")])

    def test_invalid_date_or_gender(self):
        self.assertEqual(found("991301-1234567"), [])   # 13월
        self.assertEqual(found("990101-9234567"), [])   # 성별자리 9

    def test_part_of_longer_number(self):
        self.assertEqual(found("12990101-12345678"), [])


class TestPhone(unittest.TestCase):
    def test_mobile_no_hyphen(self):
        self.assertEqual(found("01012345678"), [("PHONE", "01012345678")])

    def test_landline(self):
        self.assertEqual(found("대표 02-123-4567, 지점 031-1234-5678"),
                         [("PHONE", "02-123-4567"), ("PHONE", "031-1234-5678")])

    def test_phone_not_also_account(self):
        self.assertEqual([t for t, _ in found("010-1234-5678")], ["PHONE"])


class TestCardAndAccount(unittest.TestCase):
    def test_card_not_also_account(self):
        self.assertEqual(found("1234-5678-9012-3456"), [("CARD_NUMBER", "1234-5678-9012-3456")])

    def test_card_mixed_separator_rejected(self):
        self.assertEqual([t for t, _ in found("1234-5678 9012-3456")], [])

    def test_account_formats(self):
        self.assertEqual(found("신한 110-234-567890"), [("BANK_ACCOUNT", "110-234-567890")])
        self.assertEqual(found("농협 302-1234-5678-21"), [("BANK_ACCOUNT", "302-1234-5678-21")])

    def test_account_no_hyphen_needs_context(self):
        self.assertEqual(found("환불 계좌 110234567890"), [("BANK_ACCOUNT", "110234567890")])
        self.assertEqual(found("주문 수량 110234567890"), [])

    def test_reference_numbers_not_account(self):
        self.assertEqual(found("접수번호: 2026-1031-0457"), [])
        self.assertEqual(found("주문번호 2026-1127-000123"), [])

    def test_date_not_account(self):
        self.assertEqual(found("처리일 2026-10-31"), [])


class TestIP(unittest.TestCase):
    def test_ip(self):
        self.assertEqual(found("접속 192.168.0.15 에서"), [("IP_ADDRESS", "192.168.0.15")])
        self.assertEqual(found("서버 10.0.12.34."), [("IP_ADDRESS", "10.0.12.34")])

    def test_invalid_ip(self):
        self.assertEqual(found("버전 999.999.999.999"), [])
        self.assertEqual(found("버전 1.2.3.4.5"), [])


class TestAdded(unittest.TestCase):
    """2026-12-06 추가: 차량번호, 사업자등록번호, 비밀키"""
    def test_car_number(self):
        self.assertEqual(found("차량: 12가 3456"), [("CAR_NUMBER", "12가 3456")])
        self.assertEqual(found("123가4567 주차"), [("CAR_NUMBER", "123가4567")])

    def test_business_number_checksum(self):
        self.assertEqual(found("사업자등록번호 124-81-54325"), [("BUSINESS_NUMBER", "124-81-54325")])
        self.assertEqual(found("사업자 123-45-67890"), [])   # 검증번호 불일치

    def test_secrets(self):
        self.assertEqual(found('AWS_ACCESS_KEY_ID = "AKIA3F7QZLM2XKPVD9WR"'),
                         [("SECRET", "AKIA3F7QZLM2XKPVD9WR")])
        self.assertEqual(found('api_key: "sk_live_9f2a7c41bd83e0a6"'),
                         [("SECRET", "sk_live_9f2a7c41bd83e0a6")])
        self.assertEqual(found("DB_PASSWORD=Sup3rS3cret!"), [("SECRET", "Sup3rS3cret!")])

    def test_secret_needs_value(self):
        self.assertEqual(found("password를 입력하세요"), [])
        self.assertEqual(found("token = abc"), [])          # 6자 미만은 제외


if __name__ == "__main__":
    unittest.main()
