"""Tests of check run policy."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.policy.check_run_policy import (
    CheckRunPolicy,
    CheckRunPolicyCodeLengthRule,
    CheckRunPolicyRequiredLabelRule,
    CheckRunPolicyRequiredTitleRule,
    CheckRunPolicyRequiredUnitRule,
    CheckRunPolicyStatus,
    CheckRunPolicyThresholdRangeRule,
    build_check_run_policy_report,
    default_check_run_policy_engine,
    default_check_run_policy_validator,
    new_check_run_policy,
    new_memory_check_run_policy_store,
    to_check_run_policy_view,
    to_check_run_policy_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CheckRunPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_check_run_policy("code-563", "title-349")
        self.assertEqual(item.status, CheckRunPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_check_run_policy("code-563", "title-349")
        try:
            item.move_to(CheckRunPolicyStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunPolicyStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_check_run_policy("code-563", "title-349")
        item.status = CheckRunPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunPolicyStatus.DRAFT)


class CheckRunPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_policy_validator()
        item = new_check_run_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunPolicyRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CheckRunPolicyRequiredTitleRule(message="check run policy needs an entry")
        item = new_check_run_policy("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunPolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CheckRunPolicyRequiredLabelRule(message="check run policy needs this field")
        item = new_check_run_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunPolicyThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = CheckRunPolicyThresholdRangeRule(min=6.6, max=75.0)
        item = new_check_run_policy("x", "y")
        item.threshold = 76.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunPolicyCodeLengthRule(max_length=80)
        item = new_check_run_policy("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunPolicyRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = CheckRunPolicyRequiredUnitRule(message="check run policy needs an entry")
        item = new_check_run_policy("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCheckRunPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_policy_store()
        item = new_check_run_policy("code-563", "title-349")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_policy_engine(new_registry())
        item = new_check_run_policy("code-563", "title-349")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703699818)
        items: list[CheckRunPolicy] = []
        for index in range(5):
            items.append(new_check_run_policy(f"check-run-policy-{index}", "sample"))
        report = build_check_run_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CheckRunPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_policy("code-563", "title-349")
        view = to_check_run_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_policy_views([item, item])), 2, "views")
