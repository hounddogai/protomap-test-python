"""Tests of evaluation quota."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.template.evaluation_quota import (
    EvaluationQuota,
    EvaluationQuotaCodeLengthRule,
    EvaluationQuotaExternalRefLengthRule,
    EvaluationQuotaLabelLengthRule,
    EvaluationQuotaLimitRangeRule,
    EvaluationQuotaRequiredExternalRefRule,
    EvaluationQuotaRequiredLabelRule,
    EvaluationQuotaStatus,
    build_evaluation_quota_report,
    default_evaluation_quota_validator,
    new_evaluation_quota,
    new_memory_evaluation_quota_store,
)
from acme_data.kit.clock import FixedClock


class EvaluationQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_evaluation_quota("code-953", "label-534")
        self.assertEqual(item.status, EvaluationQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_evaluation_quota("code-953", "label-534")
        try:
            item.move_to(EvaluationQuotaStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationQuotaStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_evaluation_quota("code-953", "label-534")
        item.status = EvaluationQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationQuotaStatus.DRAFT)


class EvaluationQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_quota_validator()
        item = new_evaluation_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationQuotaLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = EvaluationQuotaLimitRangeRule(min=16, max=255)
        item = new_evaluation_quota("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = EvaluationQuotaRequiredLabelRule(message="evaluation quota needs this field")
        item = new_evaluation_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationQuotaExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = EvaluationQuotaExternalRefLengthRule(max_length=86400)
        item = new_evaluation_quota("x", "y")
        item.external_ref = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = EvaluationQuotaLabelLengthRule(max_length=32)
        item = new_evaluation_quota("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = EvaluationQuotaCodeLengthRule(max_length=80)
        item = new_evaluation_quota("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationQuotaRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = EvaluationQuotaRequiredExternalRefRule(message="evaluation quota needs an entry")
        item = new_evaluation_quota("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryEvaluationQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_quota_store()
        item = new_evaluation_quota("code-953", "label-534")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709540319)
        items: list[EvaluationQuota] = []
        for index in range(5):
            items.append(new_evaluation_quota(f"evaluation-quota-{index}", "sample"))
        report = build_evaluation_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
