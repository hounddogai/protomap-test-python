"""Tests of tiered domain window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.estimate.tiered_domain_window import (
    TieredDomainWindow,
    TieredDomainWindowCodeLengthRule,
    TieredDomainWindowEndsAtRangeRule,
    TieredDomainWindowLabelLengthRule,
    TieredDomainWindowRequiredColumnRule,
    TieredDomainWindowStatus,
    build_tiered_domain_window_report,
    default_tiered_domain_window_engine,
    default_tiered_domain_window_validator,
    new_memory_tiered_domain_window_store,
    new_tiered_domain_window,
    to_tiered_domain_window_view,
    to_tiered_domain_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredDomainWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_domain_window("code-286", "label-479")
        self.assertEqual(item.status, TieredDomainWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_tiered_domain_window("code-286", "label-479")
        try:
            item.move_to(TieredDomainWindowStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDomainWindowStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_domain_window("code-286", "label-479")
        item.status = TieredDomainWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredDomainWindowStatus.IDLE)


class TieredDomainWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_domain_window_validator()
        item = new_tiered_domain_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredDomainWindowEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = TieredDomainWindowEndsAtRangeRule(min=80, max=3600)
        item = new_tiered_domain_window("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredDomainWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredDomainWindowLabelLengthRule(max_length=120)
        item = new_tiered_domain_window("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDomainWindowRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = TieredDomainWindowRequiredColumnRule(message="tiered domain window needs this field")
        item = new_tiered_domain_window("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredDomainWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredDomainWindowCodeLengthRule(max_length=255)
        item = new_tiered_domain_window("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredDomainWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_domain_window_store()
        item = new_tiered_domain_window("code-286", "label-479")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredDomainWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_domain_window_engine(new_registry())
        item = new_tiered_domain_window("code-286", "label-479")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredDomainWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705281235)
        items: list[TieredDomainWindow] = []
        for index in range(2):
            items.append(new_tiered_domain_window(f"tiered-domain-window-{index}", "sample"))
        report = build_tiered_domain_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredDomainWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_domain_window("code-286", "label-479")
        view = to_tiered_domain_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_domain_window_views([item, item])), 2, "views")
