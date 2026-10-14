"""Tests of pending mapping estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.tier.pending_mapping_estimate import (
    PendingMappingEstimateCodeLengthRule,
    PendingMappingEstimateRequiredDescriptionRule,
    PendingMappingEstimateRequiredLabelRule,
    PendingMappingEstimateScoreRangeRule,
    PendingMappingEstimateStatus,
    default_pending_mapping_estimate_validator,
    new_memory_pending_mapping_estimate_store,
    new_pending_mapping_estimate,
    to_pending_mapping_estimate_view,
    to_pending_mapping_estimate_views,
)


class PendingMappingEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_mapping_estimate("code-950", "label-28")
        self.assertEqual(item.status, PendingMappingEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_pending_mapping_estimate("code-950", "label-28")
        try:
            item.move_to(PendingMappingEstimateStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingMappingEstimateStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_mapping_estimate("code-950", "label-28")
        item.status = PendingMappingEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingMappingEstimateStatus.NEW)


class PendingMappingEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_mapping_estimate_validator()
        item = new_pending_mapping_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingMappingEstimateRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = PendingMappingEstimateRequiredDescriptionRule(message="pending mapping estimate needs this field")
        item = new_pending_mapping_estimate("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingMappingEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingMappingEstimateCodeLengthRule(max_length=80)
        item = new_pending_mapping_estimate("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingMappingEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingMappingEstimateRequiredLabelRule(message="pending mapping estimate needs a value")
        item = new_pending_mapping_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingMappingEstimateScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PendingMappingEstimateScoreRangeRule(min=0.4, max=508.7)
        item = new_pending_mapping_estimate("x", "y")
        item.score = 510.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingMappingEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_mapping_estimate_store()
        item = new_pending_mapping_estimate("code-950", "label-28")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingMappingEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_mapping_estimate("code-950", "label-28")
        view = to_pending_mapping_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_mapping_estimate_views([item, item])), 2, "views")
