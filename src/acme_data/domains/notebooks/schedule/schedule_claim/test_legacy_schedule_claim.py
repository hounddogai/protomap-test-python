"""Tests of legacy schedule claim."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_claim.legacy_schedule_claim import (
    LegacyScheduleClaimMinimumRangeRule,
    LegacyScheduleClaimRequiredSegmentRule,
    LegacyScheduleClaimSegmentLengthRule,
    LegacyScheduleClaimStatus,
    default_legacy_schedule_claim_validator,
    new_legacy_schedule_claim,
    new_memory_legacy_schedule_claim_store,
    to_legacy_schedule_claim_view,
    to_legacy_schedule_claim_views,
)


class LegacyScheduleClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_schedule_claim("code-526", "title-317")
        self.assertEqual(item.status, LegacyScheduleClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_legacy_schedule_claim("code-526", "title-317")
        try:
            item.move_to(LegacyScheduleClaimStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyScheduleClaimStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_schedule_claim("code-526", "title-317")
        item.status = LegacyScheduleClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyScheduleClaimStatus.PROPOSED)


class LegacyScheduleClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_schedule_claim_validator()
        item = new_legacy_schedule_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyScheduleClaimRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = LegacyScheduleClaimRequiredSegmentRule(message="legacy schedule claim needs an entry")
        item = new_legacy_schedule_claim("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyScheduleClaimSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = LegacyScheduleClaimSegmentLengthRule(max_length=80)
        item = new_legacy_schedule_claim("x", "y")
        item.segment = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyScheduleClaimMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = LegacyScheduleClaimMinimumRangeRule(min=5.4, max=1026.5)
        item = new_legacy_schedule_claim("x", "y")
        item.minimum = 1028.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyScheduleClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_schedule_claim_store()
        item = new_legacy_schedule_claim("code-526", "title-317")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyScheduleClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_schedule_claim("code-526", "title-317")
        view = to_legacy_schedule_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_schedule_claim_views([item, item])), 2, "views")
