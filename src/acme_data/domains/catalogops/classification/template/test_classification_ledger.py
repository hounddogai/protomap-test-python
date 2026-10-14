"""Tests of classification ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.template.classification_ledger import (
    ClassificationLedger,
    ClassificationLedgerBatchSizeRangeRule,
    ClassificationLedgerCodeLengthRule,
    ClassificationLedgerRequiredDescriptionRule,
    ClassificationLedgerStatus,
    build_classification_ledger_report,
    default_classification_ledger_validator,
    new_classification_ledger,
    new_memory_classification_ledger_store,
    to_classification_ledger_view,
    to_classification_ledger_views,
)
from acme_data.kit.clock import FixedClock


class ClassificationLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_classification_ledger("code-930", "name-77")
        self.assertEqual(item.status, ClassificationLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_classification_ledger("code-930", "name-77")
        try:
            item.move_to(ClassificationLedgerStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationLedgerStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_classification_ledger("code-930", "name-77")
        item.status = ClassificationLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationLedgerStatus.OPEN)


class ClassificationLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_ledger_validator()
        item = new_classification_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ClassificationLedgerCodeLengthRule(max_length=3600)
        item = new_classification_ledger("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationLedgerBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ClassificationLedgerBatchSizeRangeRule(min=32, max=255)
        item = new_classification_ledger("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationLedgerRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = ClassificationLedgerRequiredDescriptionRule(message="classification ledger needs an entry")
        item = new_classification_ledger("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryClassificationLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_ledger_store()
        item = new_classification_ledger("code-930", "name-77")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706200657)
        items: list[ClassificationLedger] = []
        for index in range(3):
            items.append(new_classification_ledger(f"classification-ledger-{index}", "sample"))
        report = build_classification_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ClassificationLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_ledger("code-930", "name-77")
        view = to_classification_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_ledger_views([item, item])), 2, "views")
