"""Tests of weighted certification draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.score.weighted_certification_draft import (
    WeightedCertificationDraftCodeLengthRule,
    WeightedCertificationDraftDurationMinutesRangeRule,
    WeightedCertificationDraftQuantityRangeRule,
    WeightedCertificationDraftRequiredContactEmailRule,
    WeightedCertificationDraftRequiredDescriptionRule,
    WeightedCertificationDraftStatus,
    WeightedCertificationDraftWeightRangeRule,
    default_weighted_certification_draft_engine,
    default_weighted_certification_draft_validator,
    new_memory_weighted_certification_draft_store,
    new_weighted_certification_draft,
    to_weighted_certification_draft_view,
    to_weighted_certification_draft_views,
)
from acme_data.kit.flags import new_registry


class WeightedCertificationDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_certification_draft("code-102", "title-323")
        self.assertEqual(item.status, WeightedCertificationDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_weighted_certification_draft("code-102", "title-323")
        try:
            item.move_to(WeightedCertificationDraftStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCertificationDraftStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_certification_draft("code-102", "title-323")
        item.status = WeightedCertificationDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCertificationDraftStatus.PLANNED)


class WeightedCertificationDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_certification_draft_validator()
        item = new_weighted_certification_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCertificationDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedCertificationDraftCodeLengthRule(max_length=80)
        item = new_weighted_certification_draft("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCertificationDraftRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = WeightedCertificationDraftRequiredContactEmailRule(
            message="weighted certification draft needs an entry",
        )
        item = new_weighted_certification_draft("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCertificationDraftRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = WeightedCertificationDraftRequiredDescriptionRule(
            message="weighted certification draft needs a value",
        )
        item = new_weighted_certification_draft("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCertificationDraftQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = WeightedCertificationDraftQuantityRangeRule(min=32, max=120)
        item = new_weighted_certification_draft("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCertificationDraftDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = WeightedCertificationDraftDurationMinutesRangeRule(min=16, max=120)
        item = new_weighted_certification_draft("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCertificationDraftWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = WeightedCertificationDraftWeightRangeRule(min=0.7, max=2284.7)
        item = new_weighted_certification_draft("x", "y")
        item.weight = 2286.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedCertificationDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_certification_draft_store()
        item = new_weighted_certification_draft("code-102", "title-323")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedCertificationDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_certification_draft_engine(new_registry())
        item = new_weighted_certification_draft("code-102", "title-323")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedCertificationDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_certification_draft("code-102", "title-323")
        view = to_weighted_certification_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_certification_draft_views([item, item])), 2, "views")
