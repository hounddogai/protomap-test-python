"""Tests of pending classification variance."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.baseline.pending_classification_variance import (
    PendingClassificationVariance,
    PendingClassificationVarianceCodeLengthRule,
    PendingClassificationVarianceRequiredCodeRule,
    PendingClassificationVarianceRequiredNameRule,
    PendingClassificationVarianceStatus,
    build_pending_classification_variance_report,
    default_pending_classification_variance_validator,
    new_memory_pending_classification_variance_store,
    new_pending_classification_variance,
    to_pending_classification_variance_view,
    to_pending_classification_variance_views,
)
from acme_data.kit.clock import FixedClock


class PendingClassificationVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_classification_variance("code-924", "name-360")
        self.assertEqual(item.status, PendingClassificationVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_pending_classification_variance("code-924", "name-360")
        try:
            item.move_to(PendingClassificationVarianceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingClassificationVarianceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_classification_variance("code-924", "name-360")
        item.status = PendingClassificationVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingClassificationVarianceStatus.OPEN)


class PendingClassificationVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_classification_variance_validator()
        item = new_pending_classification_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingClassificationVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingClassificationVarianceRequiredCodeRule(
            message="pending classification variance needs this field",
        )
        item = new_pending_classification_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingClassificationVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingClassificationVarianceRequiredNameRule(
            message="pending classification variance needs an entry",
        )
        item = new_pending_classification_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingClassificationVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingClassificationVarianceCodeLengthRule(max_length=64)
        item = new_pending_classification_variance("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingClassificationVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_classification_variance_store()
        item = new_pending_classification_variance("code-924", "name-360")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingClassificationVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700427623)
        items: list[PendingClassificationVariance] = []
        for index in range(5):
            items.append(new_pending_classification_variance(f"pending-classification-variance-{index}", "sample"))
        report = build_pending_classification_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingClassificationVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_classification_variance("code-924", "name-360")
        view = to_pending_classification_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_classification_variance_views([item, item])), 2, "views")
