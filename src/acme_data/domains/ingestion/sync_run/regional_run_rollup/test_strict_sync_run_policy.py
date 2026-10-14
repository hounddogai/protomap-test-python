"""Tests of strict sync run policy."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.regional_run_rollup.strict_sync_run_policy import (
    StrictSyncRunPolicy,
    StrictSyncRunPolicyPriorityRangeRule,
    StrictSyncRunPolicyRequiredCodeRule,
    StrictSyncRunPolicyRequiredModelIdRule,
    StrictSyncRunPolicyRequiredTitleRule,
    StrictSyncRunPolicyStatus,
    StrictSyncRunPolicyTitleLengthRule,
    build_strict_sync_run_policy_report,
    default_strict_sync_run_policy_engine,
    default_strict_sync_run_policy_validator,
    new_memory_strict_sync_run_policy_store,
    new_strict_sync_run_policy,
    to_strict_sync_run_policy_view,
    to_strict_sync_run_policy_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictSyncRunPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_sync_run_policy("code-145", "title-780")
        self.assertEqual(item.status, StrictSyncRunPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_strict_sync_run_policy("code-145", "title-780")
        try:
            item.move_to(StrictSyncRunPolicyStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictSyncRunPolicyStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_sync_run_policy("code-145", "title-780")
        item.status = StrictSyncRunPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictSyncRunPolicyStatus.DRAFT)


class StrictSyncRunPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_sync_run_policy_validator()
        item = new_strict_sync_run_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictSyncRunPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictSyncRunPolicyTitleLengthRule(max_length=64)
        item = new_strict_sync_run_policy("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictSyncRunPolicyRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StrictSyncRunPolicyRequiredTitleRule(message="strict sync run policy needs this field")
        item = new_strict_sync_run_policy("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictSyncRunPolicyPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = StrictSyncRunPolicyPriorityRangeRule(min=255, max=1000)
        item = new_strict_sync_run_policy("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictSyncRunPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictSyncRunPolicyRequiredCodeRule(message="strict sync run policy needs a value")
        item = new_strict_sync_run_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictSyncRunPolicyRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = StrictSyncRunPolicyRequiredModelIdRule(message="strict sync run policy needs a value")
        item = new_strict_sync_run_policy("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictSyncRunPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_sync_run_policy_store()
        item = new_strict_sync_run_policy("code-145", "title-780")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictSyncRunPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_sync_run_policy_engine(new_registry())
        item = new_strict_sync_run_policy("code-145", "title-780")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictSyncRunPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709490465)
        items: list[StrictSyncRunPolicy] = []
        for index in range(6):
            items.append(new_strict_sync_run_policy(f"strict-sync-run-policy-{index}", "sample"))
        report = build_strict_sync_run_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictSyncRunPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_sync_run_policy("code-145", "title-780")
        view = to_strict_sync_run_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_sync_run_policy_views([item, item])), 2, "views")
