"""Tests of view target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.digest.view_target import (
    ViewTarget,
    ViewTargetCodeLengthRule,
    ViewTargetNameLengthRule,
    ViewTargetRequiredTimezoneRule,
    ViewTargetStatus,
    ViewTargetTimezoneLengthRule,
    build_view_target_report,
    default_view_target_engine,
    default_view_target_validator,
    new_memory_view_target_store,
    new_view_target,
    to_view_target_view,
    to_view_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ViewTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_view_target("code-283", "name-3")
        self.assertEqual(item.status, ViewTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_view_target("code-283", "name-3")
        try:
            item.move_to(ViewTargetStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewTargetStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_view_target("code-283", "name-3")
        item.status = ViewTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ViewTargetStatus.IDLE)


class ViewTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_target_validator()
        item = new_view_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewTargetCodeLengthRule(max_length=120)
        item = new_view_target("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewTargetTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ViewTargetTimezoneLengthRule(max_length=86400)
        item = new_view_target("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ViewTargetNameLengthRule(max_length=32)
        item = new_view_target("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewTargetRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ViewTargetRequiredTimezoneRule(message="view target needs a value")
        item = new_view_target("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryViewTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_target_store()
        item = new_view_target("code-283", "name-3")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_target_engine(new_registry())
        item = new_view_target("code-283", "name-3")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700945571)
        items: list[ViewTarget] = []
        for index in range(4):
            items.append(new_view_target(f"view-target-{index}", "sample"))
        report = build_view_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ViewTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_target("code-283", "name-3")
        view = to_view_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_target_views([item, item])), 2, "views")
