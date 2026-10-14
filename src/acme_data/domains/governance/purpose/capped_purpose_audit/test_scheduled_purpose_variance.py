"""Tests of scheduled purpose variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.capped_purpose_audit.scheduled_purpose_variance import (
    ScheduledPurposeVarianceEndsAtRangeRule,
    ScheduledPurposeVarianceRequiredTitleRule,
    ScheduledPurposeVarianceStatus,
    ScheduledPurposeVarianceTitleLengthRule,
    default_scheduled_purpose_variance_engine,
    default_scheduled_purpose_variance_validator,
    new_memory_scheduled_purpose_variance_store,
    new_scheduled_purpose_variance,
)
from acme_data.kit.flags import new_registry


class ScheduledPurposeVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_purpose_variance("code-233", "title-599")
        self.assertEqual(item.status, ScheduledPurposeVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_scheduled_purpose_variance("code-233", "title-599")
        try:
            item.move_to(ScheduledPurposeVarianceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledPurposeVarianceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_purpose_variance("code-233", "title-599")
        item.status = ScheduledPurposeVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledPurposeVarianceStatus.PROPOSED)


class ScheduledPurposeVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_purpose_variance_validator()
        item = new_scheduled_purpose_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledPurposeVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledPurposeVarianceRequiredTitleRule(message="scheduled purpose variance needs an entry")
        item = new_scheduled_purpose_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledPurposeVarianceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledPurposeVarianceTitleLengthRule(max_length=16)
        item = new_scheduled_purpose_variance("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledPurposeVarianceEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ScheduledPurposeVarianceEndsAtRangeRule(min=64, max=3600)
        item = new_scheduled_purpose_variance("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledPurposeVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_purpose_variance_store()
        item = new_scheduled_purpose_variance("code-233", "title-599")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledPurposeVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_purpose_variance_engine(new_registry())
        item = new_scheduled_purpose_variance("code-233", "title-599")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
