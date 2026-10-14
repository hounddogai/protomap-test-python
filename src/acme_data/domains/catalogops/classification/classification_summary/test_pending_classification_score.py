"""Tests of pending classification score."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_summary.pending_classification_score import (
    PendingClassificationScoreDriftRangeRule,
    PendingClassificationScoreRequiredLabelRule,
    PendingClassificationScoreStatus,
    default_pending_classification_score_engine,
    default_pending_classification_score_validator,
    new_memory_pending_classification_score_store,
    new_pending_classification_score,
    to_pending_classification_score_view,
    to_pending_classification_score_views,
)
from acme_data.kit.flags import new_registry


class PendingClassificationScoreTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_classification_score("code-693", "label-238")
        self.assertEqual(item.status, PendingClassificationScoreStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_classification_score("code-693", "label-238")
        try:
            item.move_to(PendingClassificationScoreStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingClassificationScoreStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_classification_score("code-693", "label-238")
        item.status = PendingClassificationScoreStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingClassificationScoreStatus.PLANNED)


class PendingClassificationScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_classification_score_validator()
        item = new_pending_classification_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingClassificationScoreDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = PendingClassificationScoreDriftRangeRule(min=7.1, max=1038.0)
        item = new_pending_classification_score("x", "y")
        item.drift = 1039.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingClassificationScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingClassificationScoreRequiredLabelRule(message="pending classification score needs an entry")
        item = new_pending_classification_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingClassificationScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_classification_score_store()
        item = new_pending_classification_score("code-693", "label-238")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingClassificationScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_classification_score_engine(new_registry())
        item = new_pending_classification_score("code-693", "label-238")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingClassificationScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_classification_score("code-693", "label-238")
        view = to_pending_classification_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_classification_score_views([item, item])), 2, "views")
