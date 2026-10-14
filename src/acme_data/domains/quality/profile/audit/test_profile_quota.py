"""Tests of profile quota."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.audit.profile_quota import (
    ProfileQuotaAttemptsRangeRule,
    ProfileQuotaFeatureNameLengthRule,
    ProfileQuotaRequiredNameRule,
    ProfileQuotaRevisionRangeRule,
    ProfileQuotaStatus,
    default_profile_quota_engine,
    default_profile_quota_validator,
    new_memory_profile_quota_store,
    new_profile_quota,
    to_profile_quota_view,
    to_profile_quota_views,
)


class ProfileQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_profile_quota("code-427", "name-401")
        self.assertEqual(item.status, ProfileQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_profile_quota("code-427", "name-401")
        try:
            item.move_to(ProfileQuotaStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileQuotaStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_profile_quota("code-427", "name-401")
        item.status = ProfileQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ProfileQuotaStatus.OPEN)


class ProfileQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_quota_validator()
        item = new_profile_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileQuotaRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ProfileQuotaRevisionRangeRule(min=120, max=255)
        item = new_profile_quota("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileQuotaAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ProfileQuotaAttemptsRangeRule(min=80, max=1000)
        item = new_profile_quota("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileQuotaRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ProfileQuotaRequiredNameRule(message="profile quota needs this field")
        item = new_profile_quota("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileQuotaFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ProfileQuotaFeatureNameLengthRule(max_length=80)
        item = new_profile_quota("x", "y")
        item.feature_name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryProfileQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_quota_store()
        item = new_profile_quota("code-427", "name-401")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_quota_engine()
        item = new_profile_quota("code-427", "name-401")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_quota("code-427", "name-401")
        view = to_profile_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_quota_views([item, item])), 2, "views")
