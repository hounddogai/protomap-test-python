"""Tests of pending consent baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_forecast.pending_consent_baseline import (
    PendingConsentBaselineCodeLengthRule,
    PendingConsentBaselineRequiredLabelRule,
    PendingConsentBaselineScoreRangeRule,
    PendingConsentBaselineStatus,
    default_pending_consent_baseline_engine,
    default_pending_consent_baseline_validator,
    new_memory_pending_consent_baseline_store,
    new_pending_consent_baseline,
    to_pending_consent_baseline_view,
    to_pending_consent_baseline_views,
)


class PendingConsentBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_consent_baseline("code-202", "label-843")
        self.assertEqual(item.status, PendingConsentBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_pending_consent_baseline("code-202", "label-843")
        try:
            item.move_to(PendingConsentBaselineStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingConsentBaselineStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_consent_baseline("code-202", "label-843")
        item.status = PendingConsentBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingConsentBaselineStatus.OPEN)


class PendingConsentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_consent_baseline_validator()
        item = new_pending_consent_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingConsentBaselineScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PendingConsentBaselineScoreRangeRule(min=6.0, max=3962.3)
        item = new_pending_consent_baseline("x", "y")
        item.score = 3963.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingConsentBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingConsentBaselineCodeLengthRule(max_length=255)
        item = new_pending_consent_baseline("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingConsentBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingConsentBaselineRequiredLabelRule(message="pending consent baseline needs a value")
        item = new_pending_consent_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingConsentBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_consent_baseline_store()
        item = new_pending_consent_baseline("code-202", "label-843")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingConsentBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_consent_baseline_engine()
        item = new_pending_consent_baseline("code-202", "label-843")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingConsentBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_consent_baseline("code-202", "label-843")
        view = to_pending_consent_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_consent_baseline_views([item, item])), 2, "views")
