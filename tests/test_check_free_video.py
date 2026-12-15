import unittest

from scripts.check_free_video import check_video


def detail(**changes):
    fields = {"requires_payment": "false", "payment_type": "", "pay_preview": "false"}
    fields.update(changes)
    return {"ok": True, "data": [{"field": key, "value": value} for key, value in fields.items()]}


class FreeVideoTests(unittest.TestCase):
    def test_explicit_free(self):
        for value in (False, "false", 0, "0"):
            self.assertEqual(check_video(detail(requires_payment=value, pay_preview=value)), 0)

    def test_restrictions_take_priority(self):
        for value in (True, "true", 1, "1"):
            self.assertEqual(check_video(detail(requires_payment=value)), 1)
            self.assertEqual(check_video(detail(pay_preview=value)), 1)
        for kind in ("vip", "ugc_pay", "upower"):
            self.assertEqual(check_video(detail(payment_type=kind)), 1)

    def test_errors_and_missing_fields_are_not_free(self):
        for response in ({"ok": False}, {"ok": True, "data": []}, detail(pay_preview=None),
                         detail(requires_payment="unknown"), detail(payment_type=None)):
            self.assertEqual(check_video(response), 2)
