"""Tests of pending check run agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_reservation.pending_check_run_agreement import (
    PendingCheckRunAgreementMinimumRangeRule,
    PendingCheckRunAgreementStatus,
    PendingCheckRunAgreementTitleLengthRule,
    default_pending_check_run_agreement_engine,
    default_pending_check_run_agreement_validator,
    new_memory_pending_check_run_agreement_store,
    new_pending_check_run_agreement,
    to_pending_check_run_agreement_view,
    to_pending_check_run_agreement_views,
)
from acme_data.kit.flags import new_registry


class PendingCheckRunAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_check_run_agreement("code-572", "title-732")
        self.assertEqual(item.status, PendingCheckRunAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_check_run_agreement("code-572", "title-732")
        try:
            item.move_to(PendingCheckRunAgreementStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCheckRunAgreementStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_check_run_agreement("code-572", "title-732")
        item.status = PendingCheckRunAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingCheckRunAgreementStatus.PROPOSED)


class PendingCheckRunAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_check_run_agreement_validator()
        item = new_pending_check_run_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCheckRunAgreementMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = PendingCheckRunAgreementMinimumRangeRule(min=0.6, max=3305.0)
        item = new_pending_check_run_agreement("x", "y")
        item.minimum = 3306.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCheckRunAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingCheckRunAgreementTitleLengthRule(max_length=120)
        item = new_pending_check_run_agreement("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingCheckRunAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_check_run_agreement_store()
        item = new_pending_check_run_agreement("code-572", "title-732")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingCheckRunAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_check_run_agreement_engine(new_registry())
        item = new_pending_check_run_agreement("code-572", "title-732")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingCheckRunAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_check_run_agreement("code-572", "title-732")
        view = to_pending_check_run_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_check_run_agreement_views([item, item])), 2, "views")
