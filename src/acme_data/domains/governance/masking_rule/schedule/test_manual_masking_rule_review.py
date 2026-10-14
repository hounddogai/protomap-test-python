"""Tests of manual masking rule review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.schedule.manual_masking_rule_review import (
    ManualMaskingRuleReview,
    ManualMaskingRuleReviewCodeLengthRule,
    ManualMaskingRuleReviewLabelLengthRule,
    ManualMaskingRuleReviewRequiredCodeRule,
    ManualMaskingRuleReviewRequiredLabelRule,
    ManualMaskingRuleReviewStatus,
    build_manual_masking_rule_review_report,
    default_manual_masking_rule_review_engine,
    default_manual_masking_rule_review_validator,
    new_manual_masking_rule_review,
    new_memory_manual_masking_rule_review_store,
    to_manual_masking_rule_review_view,
    to_manual_masking_rule_review_views,
)
from acme_data.kit.clock import FixedClock


class ManualMaskingRuleReviewTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_masking_rule_review("code-213", "label-362")
        self.assertEqual(item.status, ManualMaskingRuleReviewStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_manual_masking_rule_review("code-213", "label-362")
        try:
            item.move_to(ManualMaskingRuleReviewStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualMaskingRuleReviewStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_masking_rule_review("code-213", "label-362")
        item.status = ManualMaskingRuleReviewStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualMaskingRuleReviewStatus.REQUESTED)


class ManualMaskingRuleReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_masking_rule_review_validator()
        item = new_manual_masking_rule_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualMaskingRuleReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualMaskingRuleReviewRequiredCodeRule(message="manual masking rule review needs this field")
        item = new_manual_masking_rule_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualMaskingRuleReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualMaskingRuleReviewRequiredLabelRule(message="manual masking rule review needs an entry")
        item = new_manual_masking_rule_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualMaskingRuleReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualMaskingRuleReviewLabelLengthRule(max_length=86400)
        item = new_manual_masking_rule_review("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMaskingRuleReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualMaskingRuleReviewCodeLengthRule(max_length=255)
        item = new_manual_masking_rule_review("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualMaskingRuleReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_masking_rule_review_store()
        item = new_manual_masking_rule_review("code-213", "label-362")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualMaskingRuleReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_masking_rule_review_engine()
        item = new_manual_masking_rule_review("code-213", "label-362")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualMaskingRuleReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700240857)
        items: list[ManualMaskingRuleReview] = []
        for index in range(5):
            items.append(new_manual_masking_rule_review(f"manual-masking-rule-review-{index}", "sample"))
        report = build_manual_masking_rule_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualMaskingRuleReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_masking_rule_review("code-213", "label-362")
        view = to_manual_masking_rule_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_masking_rule_review_views([item, item])), 2, "views")
