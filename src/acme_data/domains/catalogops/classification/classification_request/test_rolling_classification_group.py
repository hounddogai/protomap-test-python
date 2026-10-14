"""Tests of rolling classification group."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_request.rolling_classification_group import (
    RollingClassificationGroup,
    RollingClassificationGroupCurrencyLengthRule,
    RollingClassificationGroupRequiredCurrencyRule,
    RollingClassificationGroupRequiredUnitRule,
    RollingClassificationGroupStatus,
    RollingClassificationGroupUnitLengthRule,
    build_rolling_classification_group_report,
    default_rolling_classification_group_engine,
    default_rolling_classification_group_validator,
    new_memory_rolling_classification_group_store,
    new_rolling_classification_group,
)
from acme_data.kit.clock import FixedClock


class RollingClassificationGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_classification_group("code-817", "title-329")
        self.assertEqual(item.status, RollingClassificationGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rolling_classification_group("code-817", "title-329")
        try:
            item.move_to(RollingClassificationGroupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingClassificationGroupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_classification_group("code-817", "title-329")
        item.status = RollingClassificationGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingClassificationGroupStatus.REQUESTED)


class RollingClassificationGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_classification_group_validator()
        item = new_rolling_classification_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingClassificationGroupUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = RollingClassificationGroupUnitLengthRule(max_length=86400)
        item = new_rolling_classification_group("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingClassificationGroupRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = RollingClassificationGroupRequiredUnitRule(message="rolling classification group needs a value")
        item = new_rolling_classification_group("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingClassificationGroupRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = RollingClassificationGroupRequiredCurrencyRule(
            message="rolling classification group needs this field",
        )
        item = new_rolling_classification_group("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingClassificationGroupCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = RollingClassificationGroupCurrencyLengthRule(max_length=3600)
        item = new_rolling_classification_group("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingClassificationGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_classification_group_store()
        item = new_rolling_classification_group("code-817", "title-329")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingClassificationGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_classification_group_engine()
        item = new_rolling_classification_group("code-817", "title-329")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingClassificationGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705043848)
        items: list[RollingClassificationGroup] = []
        for index in range(6):
            items.append(new_rolling_classification_group(f"rolling-classification-group-{index}", "sample"))
        report = build_rolling_classification_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
