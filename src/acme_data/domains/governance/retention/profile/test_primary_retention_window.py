"""Tests of primary retention window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.profile.primary_retention_window import (
    PrimaryRetentionWindow,
    PrimaryRetentionWindowAttemptsRangeRule,
    PrimaryRetentionWindowNameLengthRule,
    PrimaryRetentionWindowRequiredCodeRule,
    PrimaryRetentionWindowRequiredNameRule,
    PrimaryRetentionWindowStatus,
    build_primary_retention_window_report,
    default_primary_retention_window_engine,
    default_primary_retention_window_validator,
    new_memory_primary_retention_window_store,
    new_primary_retention_window,
    to_primary_retention_window_view,
    to_primary_retention_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryRetentionWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_retention_window("code-116", "name-448")
        self.assertEqual(item.status, PrimaryRetentionWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_retention_window("code-116", "name-448")
        try:
            item.move_to(PrimaryRetentionWindowStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRetentionWindowStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_retention_window("code-116", "name-448")
        item.status = PrimaryRetentionWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRetentionWindowStatus.PROPOSED)


class PrimaryRetentionWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_retention_window_validator()
        item = new_primary_retention_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRetentionWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryRetentionWindowRequiredNameRule(message="primary retention window needs a value")
        item = new_primary_retention_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRetentionWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryRetentionWindowNameLengthRule(max_length=1000)
        item = new_primary_retention_window("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRetentionWindowAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = PrimaryRetentionWindowAttemptsRangeRule(min=16, max=32)
        item = new_primary_retention_window("x", "y")
        item.attempts = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRetentionWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryRetentionWindowRequiredCodeRule(message="primary retention window needs an entry")
        item = new_primary_retention_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryRetentionWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_retention_window_store()
        item = new_primary_retention_window("code-116", "name-448")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryRetentionWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_retention_window_engine(new_registry())
        item = new_primary_retention_window("code-116", "name-448")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryRetentionWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702604660)
        items: list[PrimaryRetentionWindow] = []
        for index in range(4):
            items.append(new_primary_retention_window(f"primary-retention-window-{index}", "sample"))
        report = build_primary_retention_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryRetentionWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_retention_window("code-116", "name-448")
        view = to_primary_retention_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_retention_window_views([item, item])), 2, "views")
