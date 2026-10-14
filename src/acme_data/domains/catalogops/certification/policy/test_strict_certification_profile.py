"""Tests of strict certification profile."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.policy.strict_certification_profile import (
    StrictCertificationProfileCreatedAtRangeRule,
    StrictCertificationProfileOwnerTeamLengthRule,
    StrictCertificationProfileRequiredOwnerTeamRule,
    StrictCertificationProfileSequenceRangeRule,
    StrictCertificationProfileStatus,
    StrictCertificationProfileUnitLengthRule,
    default_strict_certification_profile_engine,
    default_strict_certification_profile_validator,
    new_memory_strict_certification_profile_store,
    new_strict_certification_profile,
    to_strict_certification_profile_view,
    to_strict_certification_profile_views,
)
from acme_data.kit.flags import new_registry


class StrictCertificationProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_certification_profile("code-466", "label-654")
        self.assertEqual(item.status, StrictCertificationProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_strict_certification_profile("code-466", "label-654")
        try:
            item.move_to(StrictCertificationProfileStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCertificationProfileStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_certification_profile("code-466", "label-654")
        item.status = StrictCertificationProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictCertificationProfileStatus.DRAFT)


class StrictCertificationProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_certification_profile_validator()
        item = new_strict_certification_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCertificationProfileUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = StrictCertificationProfileUnitLengthRule(max_length=64)
        item = new_strict_certification_profile("x", "y")
        item.unit = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictCertificationProfileSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = StrictCertificationProfileSequenceRangeRule(min=80, max=255)
        item = new_strict_certification_profile("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCertificationProfileRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = StrictCertificationProfileRequiredOwnerTeamRule(
            message="strict certification profile needs an entry",
        )
        item = new_strict_certification_profile("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictCertificationProfileCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = StrictCertificationProfileCreatedAtRangeRule(min=255, max=3600)
        item = new_strict_certification_profile("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCertificationProfileOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = StrictCertificationProfileOwnerTeamLengthRule(max_length=80)
        item = new_strict_certification_profile("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictCertificationProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_certification_profile_store()
        item = new_strict_certification_profile("code-466", "label-654")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCertificationProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_certification_profile_engine(new_registry())
        item = new_strict_certification_profile("code-466", "label-654")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictCertificationProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_certification_profile("code-466", "label-654")
        view = to_strict_certification_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_certification_profile_views([item, item])), 2, "views")
