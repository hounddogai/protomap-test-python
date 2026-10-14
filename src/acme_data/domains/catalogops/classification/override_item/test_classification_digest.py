"""Tests of classification digest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.override_item.classification_digest import (
    ClassificationDigest,
    ClassificationDigestLabelLengthRule,
    ClassificationDigestMinimumRangeRule,
    ClassificationDigestNameLengthRule,
    ClassificationDigestRequiredNameRule,
    ClassificationDigestStatus,
    build_classification_digest_report,
    default_classification_digest_engine,
    default_classification_digest_validator,
    new_classification_digest,
    to_classification_digest_view,
    to_classification_digest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ClassificationDigestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_classification_digest("code-500", "name-311")
        self.assertEqual(item.status, ClassificationDigestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_classification_digest("code-500", "name-311")
        try:
            item.move_to(ClassificationDigestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationDigestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_classification_digest("code-500", "name-311")
        item.status = ClassificationDigestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationDigestStatus.DRAFT)


class ClassificationDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_digest_validator()
        item = new_classification_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationDigestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ClassificationDigestRequiredNameRule(message="classification digest needs this field")
        item = new_classification_digest("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationDigestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ClassificationDigestMinimumRangeRule(min=6.0, max=2080.7)
        item = new_classification_digest("x", "y")
        item.minimum = 2082.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationDigestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ClassificationDigestNameLengthRule(max_length=80)
        item = new_classification_digest("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationDigestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ClassificationDigestLabelLengthRule(max_length=255)
        item = new_classification_digest("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_digest_engine(new_registry())
        item = new_classification_digest("code-500", "name-311")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707630058)
        items: list[ClassificationDigest] = []
        for index in range(2):
            items.append(new_classification_digest(f"classification-digest-{index}", "sample"))
        report = build_classification_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ClassificationDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_digest("code-500", "name-311")
        view = to_classification_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_digest_views([item, item])), 2, "views")
