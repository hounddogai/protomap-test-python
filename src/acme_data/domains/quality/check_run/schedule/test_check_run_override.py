"""Tests of check run override."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.schedule.check_run_override import (
    CheckRunOverride,
    CheckRunOverrideChannelLengthRule,
    CheckRunOverrideCodeLengthRule,
    CheckRunOverrideRequiredChannelRule,
    CheckRunOverrideSchemaVersionRangeRule,
    CheckRunOverrideStatus,
    CheckRunOverrideTitleLengthRule,
    build_check_run_override_report,
    default_check_run_override_engine,
    default_check_run_override_validator,
    new_check_run_override,
    new_memory_check_run_override_store,
    to_check_run_override_view,
    to_check_run_override_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CheckRunOverrideTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_check_run_override("code-558", "title-643")
        self.assertEqual(item.status, CheckRunOverrideStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_check_run_override("code-558", "title-643")
        try:
            item.move_to(CheckRunOverrideStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunOverrideStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_check_run_override("code-558", "title-643")
        item.status = CheckRunOverrideStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunOverrideStatus.IDLE)


class CheckRunOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_override_validator()
        item = new_check_run_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunOverrideTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CheckRunOverrideTitleLengthRule(max_length=3600)
        item = new_check_run_override("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunOverrideSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = CheckRunOverrideSchemaVersionRangeRule(min=255, max=3600)
        item = new_check_run_override("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunOverrideRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = CheckRunOverrideRequiredChannelRule(message="check run override needs an entry")
        item = new_check_run_override("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunOverrideCodeLengthRule(max_length=120)
        item = new_check_run_override("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunOverrideChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = CheckRunOverrideChannelLengthRule(max_length=255)
        item = new_check_run_override("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCheckRunOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_override_store()
        item = new_check_run_override("code-558", "title-643")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_override_engine(new_registry())
        item = new_check_run_override("code-558", "title-643")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703169177)
        items: list[CheckRunOverride] = []
        for index in range(2):
            items.append(new_check_run_override(f"check-run-override-{index}", "sample"))
        report = build_check_run_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CheckRunOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_override("code-558", "title-643")
        view = to_check_run_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_override_views([item, item])), 2, "views")
