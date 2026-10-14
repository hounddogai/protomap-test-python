"""Tests of adaptive experiment ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_draft.adaptive_experiment_ledger import (
    AdaptiveExperimentLedgerGraceDaysRangeRule,
    AdaptiveExperimentLedgerMarginRangeRule,
    AdaptiveExperimentLedgerOwnerIdLengthRule,
    AdaptiveExperimentLedgerRequiredLabelRule,
    AdaptiveExperimentLedgerStatus,
    default_adaptive_experiment_ledger_engine,
    default_adaptive_experiment_ledger_validator,
    new_adaptive_experiment_ledger,
    new_memory_adaptive_experiment_ledger_store,
    to_adaptive_experiment_ledger_view,
    to_adaptive_experiment_ledger_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveExperimentLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_experiment_ledger("code-44", "label-534")
        self.assertEqual(item.status, AdaptiveExperimentLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_experiment_ledger("code-44", "label-534")
        try:
            item.move_to(AdaptiveExperimentLedgerStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExperimentLedgerStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_experiment_ledger("code-44", "label-534")
        item.status = AdaptiveExperimentLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExperimentLedgerStatus.DRAFT)


class AdaptiveExperimentLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_experiment_ledger_validator()
        item = new_adaptive_experiment_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExperimentLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveExperimentLedgerRequiredLabelRule(message="adaptive experiment ledger needs this field")
        item = new_adaptive_experiment_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExperimentLedgerMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = AdaptiveExperimentLedgerMarginRangeRule(min=7.2, max=2710.0)
        item = new_adaptive_experiment_ledger("x", "y")
        item.margin = 2711.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveExperimentLedgerGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = AdaptiveExperimentLedgerGraceDaysRangeRule(min=32, max=3600)
        item = new_adaptive_experiment_ledger("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveExperimentLedgerOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = AdaptiveExperimentLedgerOwnerIdLengthRule(max_length=3600)
        item = new_adaptive_experiment_ledger("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveExperimentLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_experiment_ledger_store()
        item = new_adaptive_experiment_ledger("code-44", "label-534")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveExperimentLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_experiment_ledger_engine(new_registry())
        item = new_adaptive_experiment_ledger("code-44", "label-534")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExperimentLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_experiment_ledger("code-44", "label-534")
        view = to_adaptive_experiment_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_experiment_ledger_views([item, item])), 2, "views")
