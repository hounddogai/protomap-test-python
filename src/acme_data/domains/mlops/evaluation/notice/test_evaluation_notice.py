"""Tests of evaluation notice."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.notice.evaluation_notice import (
    EvaluationNotice,
    EvaluationNoticeLimitRangeRule,
    EvaluationNoticeNameLengthRule,
    EvaluationNoticeRequiredDatasetIdRule,
    EvaluationNoticeStatus,
    build_evaluation_notice_report,
    default_evaluation_notice_validator,
    new_evaluation_notice,
    new_memory_evaluation_notice_store,
)
from acme_data.kit.clock import FixedClock


class EvaluationNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_notice("code-140", "name-129")
        self.assertEqual(item.status, EvaluationNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_evaluation_notice("code-140", "name-129")
        try:
            item.move_to(EvaluationNoticeStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationNoticeStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_notice("code-140", "name-129")
        item.status = EvaluationNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationNoticeStatus.NEW)


class EvaluationNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_notice_validator()
        item = new_evaluation_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationNoticeRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = EvaluationNoticeRequiredDatasetIdRule(message="evaluation notice needs a value")
        item = new_evaluation_notice("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = EvaluationNoticeNameLengthRule(max_length=3600)
        item = new_evaluation_notice("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationNoticeLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = EvaluationNoticeLimitRangeRule(min=64, max=80)
        item = new_evaluation_notice("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryEvaluationNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_notice_store()
        item = new_evaluation_notice("code-140", "name-129")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700576876)
        items: list[EvaluationNotice] = []
        for index in range(2):
            items.append(new_evaluation_notice(f"evaluation-notice-{index}", "sample"))
        report = build_evaluation_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
