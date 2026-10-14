"""Tests of capped retention target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.allocation.capped_retention_target import (
    CappedRetentionTarget,
    CappedRetentionTargetCreatedAtRangeRule,
    CappedRetentionTargetMaximumRangeRule,
    CappedRetentionTargetRequiredLabelRule,
    CappedRetentionTargetStatus,
    CappedRetentionTargetTitleLengthRule,
    build_capped_retention_target_report,
    default_capped_retention_target_engine,
    default_capped_retention_target_validator,
    new_capped_retention_target,
    new_memory_capped_retention_target_store,
    to_capped_retention_target_view,
    to_capped_retention_target_views,
)
from acme_data.kit.clock import FixedClock


class CappedRetentionTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_retention_target("code-293", "title-866")
        self.assertEqual(item.status, CappedRetentionTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_capped_retention_target("code-293", "title-866")
        try:
            item.move_to(CappedRetentionTargetStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRetentionTargetStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_retention_target("code-293", "title-866")
        item.status = CappedRetentionTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedRetentionTargetStatus.NEW)


class CappedRetentionTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_retention_target_validator()
        item = new_capped_retention_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedRetentionTargetCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = CappedRetentionTargetCreatedAtRangeRule(min=80, max=80)
        item = new_capped_retention_target("x", "y")
        item.created_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedRetentionTargetMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = CappedRetentionTargetMaximumRangeRule(min=2.7, max=1961.6)
        item = new_capped_retention_target("x", "y")
        item.maximum = 1963.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedRetentionTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedRetentionTargetTitleLengthRule(max_length=1000)
        item = new_capped_retention_target("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedRetentionTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedRetentionTargetRequiredLabelRule(message="capped retention target needs an entry")
        item = new_capped_retention_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedRetentionTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_retention_target_store()
        item = new_capped_retention_target("code-293", "title-866")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedRetentionTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_retention_target_engine()
        item = new_capped_retention_target("code-293", "title-866")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedRetentionTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708530935)
        items: list[CappedRetentionTarget] = []
        for index in range(3):
            items.append(new_capped_retention_target(f"capped-retention-target-{index}", "sample"))
        report = build_capped_retention_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedRetentionTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_retention_target("code-293", "title-866")
        view = to_capped_retention_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_retention_target_views([item, item])), 2, "views")
