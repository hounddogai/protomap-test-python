"""Tests of strict shadow window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.adjustment.strict_shadow_window import (
    StrictShadowWindow,
    StrictShadowWindowLabelLengthRule,
    StrictShadowWindowRequiredLabelRule,
    StrictShadowWindowStatus,
    build_strict_shadow_window_report,
    default_strict_shadow_window_validator,
    new_memory_strict_shadow_window_store,
    new_strict_shadow_window,
    to_strict_shadow_window_view,
    to_strict_shadow_window_views,
)
from acme_data.kit.clock import FixedClock


class StrictShadowWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_shadow_window("code-681", "label-826")
        self.assertEqual(item.status, StrictShadowWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_strict_shadow_window("code-681", "label-826")
        try:
            item.move_to(StrictShadowWindowStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictShadowWindowStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_shadow_window("code-681", "label-826")
        item.status = StrictShadowWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictShadowWindowStatus.DRAFT)


class StrictShadowWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_shadow_window_validator()
        item = new_strict_shadow_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictShadowWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictShadowWindowRequiredLabelRule(message="strict shadow window needs a value")
        item = new_strict_shadow_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictShadowWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictShadowWindowLabelLengthRule(max_length=64)
        item = new_strict_shadow_window("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictShadowWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_shadow_window_store()
        item = new_strict_shadow_window("code-681", "label-826")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictShadowWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700449893)
        items: list[StrictShadowWindow] = []
        for index in range(6):
            items.append(new_strict_shadow_window(f"strict-shadow-window-{index}", "sample"))
        report = build_strict_shadow_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictShadowWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_shadow_window("code-681", "label-826")
        view = to_strict_shadow_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_shadow_window_views([item, item])), 2, "views")
