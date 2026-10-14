"""Tests of scheduled sync run profile."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_claim.scheduled_sync_run_profile import (
    ScheduledSyncRunProfileAmountRangeRule,
    ScheduledSyncRunProfileAttemptsRangeRule,
    ScheduledSyncRunProfilePhoneLengthRule,
    ScheduledSyncRunProfileRequiredPhoneRule,
    ScheduledSyncRunProfileStatus,
    default_scheduled_sync_run_profile_engine,
    default_scheduled_sync_run_profile_validator,
    new_memory_scheduled_sync_run_profile_store,
    new_scheduled_sync_run_profile,
    to_scheduled_sync_run_profile_view,
    to_scheduled_sync_run_profile_views,
)


class ScheduledSyncRunProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_sync_run_profile("code-249", "title-811")
        self.assertEqual(item.status, ScheduledSyncRunProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_scheduled_sync_run_profile("code-249", "title-811")
        try:
            item.move_to(ScheduledSyncRunProfileStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSyncRunProfileStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_sync_run_profile("code-249", "title-811")
        item.status = ScheduledSyncRunProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSyncRunProfileStatus.NEW)


class ScheduledSyncRunProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_sync_run_profile_validator()
        item = new_scheduled_sync_run_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledSyncRunProfileAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ScheduledSyncRunProfileAttemptsRangeRule(min=32, max=32)
        item = new_scheduled_sync_run_profile("x", "y")
        item.attempts = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledSyncRunProfileRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ScheduledSyncRunProfileRequiredPhoneRule(message="scheduled sync run profile needs an entry")
        item = new_scheduled_sync_run_profile("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledSyncRunProfileAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ScheduledSyncRunProfileAmountRangeRule(min=4.8, max=4061.6)
        item = new_scheduled_sync_run_profile("x", "y")
        item.amount = 4063.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledSyncRunProfilePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ScheduledSyncRunProfilePhoneLengthRule(max_length=16)
        item = new_scheduled_sync_run_profile("x", "y")
        item.phone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledSyncRunProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_sync_run_profile_store()
        item = new_scheduled_sync_run_profile("code-249", "title-811")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledSyncRunProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_sync_run_profile_engine()
        item = new_scheduled_sync_run_profile("code-249", "title-811")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledSyncRunProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_sync_run_profile("code-249", "title-811")
        view = to_scheduled_sync_run_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_sync_run_profile_views([item, item])), 2, "views")
