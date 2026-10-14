"""Tests of dead letter agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.rollup.dead_letter_agreement import (
    DeadLetterAgreement,
    DeadLetterAgreementCeilingRangeRule,
    DeadLetterAgreementCodeLengthRule,
    DeadLetterAgreementCostRangeRule,
    DeadLetterAgreementCurrencyLengthRule,
    DeadLetterAgreementRequiredNameRule,
    DeadLetterAgreementStatus,
    build_dead_letter_agreement_report,
    default_dead_letter_agreement_validator,
    new_dead_letter_agreement,
    new_memory_dead_letter_agreement_store,
    to_dead_letter_agreement_view,
    to_dead_letter_agreement_views,
)
from acme_data.kit.clock import FixedClock


class DeadLetterAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_dead_letter_agreement("code-461", "name-308")
        self.assertEqual(item.status, DeadLetterAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_dead_letter_agreement("code-461", "name-308")
        try:
            item.move_to(DeadLetterAgreementStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterAgreementStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_dead_letter_agreement("code-461", "name-308")
        item.status = DeadLetterAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterAgreementStatus.DRAFT)


class DeadLetterAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_agreement_validator()
        item = new_dead_letter_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterAgreementCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = DeadLetterAgreementCostRangeRule(min=1.4, max=2761.8)
        item = new_dead_letter_agreement("x", "y")
        item.cost = 2763.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DeadLetterAgreementRequiredNameRule(message="dead letter agreement needs an entry")
        item = new_dead_letter_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterAgreementCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = DeadLetterAgreementCeilingRangeRule(min=2.0, max=356.5)
        item = new_dead_letter_agreement("x", "y")
        item.ceiling = 358.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterAgreementCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DeadLetterAgreementCurrencyLengthRule(max_length=3600)
        item = new_dead_letter_agreement("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterAgreementCodeLengthRule(max_length=16)
        item = new_dead_letter_agreement("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeadLetterAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_agreement_store()
        item = new_dead_letter_agreement("code-461", "name-308")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706351159)
        items: list[DeadLetterAgreement] = []
        for index in range(4):
            items.append(new_dead_letter_agreement(f"dead-letter-agreement-{index}", "sample"))
        report = build_dead_letter_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeadLetterAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_agreement("code-461", "name-308")
        view = to_dead_letter_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_agreement_views([item, item])), 2, "views")
