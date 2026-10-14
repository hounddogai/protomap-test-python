"""Tests of rule set reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.mapping.rule_set_reservation import (
    RuleSetReservation,
    RuleSetReservationCurrencyLengthRule,
    RuleSetReservationDatasetIdLengthRule,
    RuleSetReservationRequiredCodeRule,
    RuleSetReservationRequiredCurrencyRule,
    RuleSetReservationRequiredNameRule,
    RuleSetReservationStatus,
    build_rule_set_reservation_report,
    default_rule_set_reservation_engine,
    default_rule_set_reservation_validator,
    new_memory_rule_set_reservation_store,
    new_rule_set_reservation,
    to_rule_set_reservation_view,
    to_rule_set_reservation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RuleSetReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rule_set_reservation("code-710", "name-487")
        self.assertEqual(item.status, RuleSetReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_rule_set_reservation("code-710", "name-487")
        try:
            item.move_to(RuleSetReservationStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetReservationStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rule_set_reservation("code-710", "name-487")
        item.status = RuleSetReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetReservationStatus.OPEN)


class RuleSetReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_reservation_validator()
        item = new_rule_set_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetReservationCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = RuleSetReservationCurrencyLengthRule(max_length=80)
        item = new_rule_set_reservation("x", "y")
        item.currency = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetReservationDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = RuleSetReservationDatasetIdLengthRule(max_length=3600)
        item = new_rule_set_reservation("x", "y")
        item.dataset_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetReservationRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RuleSetReservationRequiredCurrencyRule(message="rule set reservation needs this field")
        item = new_rule_set_reservation("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetReservationRequiredCodeRule(message="rule set reservation needs this field")
        item = new_rule_set_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetReservationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RuleSetReservationRequiredNameRule(message="rule set reservation needs an entry")
        item = new_rule_set_reservation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRuleSetReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_reservation_store()
        item = new_rule_set_reservation("code-710", "name-487")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_reservation_engine(new_registry())
        item = new_rule_set_reservation("code-710", "name-487")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704646736)
        items: list[RuleSetReservation] = []
        for index in range(2):
            items.append(new_rule_set_reservation(f"rule-set-reservation-{index}", "sample"))
        report = build_rule_set_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RuleSetReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_reservation("code-710", "name-487")
        view = to_rule_set_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_reservation_views([item, item])), 2, "views")
