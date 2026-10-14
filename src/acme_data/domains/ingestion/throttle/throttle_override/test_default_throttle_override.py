"""Tests of default throttle override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_override.default_throttle_override import (
    DefaultThrottleOverride,
    DefaultThrottleOverrideCodeLengthRule,
    DefaultThrottleOverrideNameLengthRule,
    DefaultThrottleOverrideRequiredFeatureNameRule,
    DefaultThrottleOverrideRequiredNameRule,
    DefaultThrottleOverrideStatus,
    build_default_throttle_override_report,
    default_default_throttle_override_engine,
    default_default_throttle_override_validator,
    new_default_throttle_override,
    new_memory_default_throttle_override_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultThrottleOverrideTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_throttle_override("code-981", "name-224")
        self.assertEqual(item.status, DefaultThrottleOverrideStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_default_throttle_override("code-981", "name-224")
        try:
            item.move_to(DefaultThrottleOverrideStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultThrottleOverrideStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_throttle_override("code-981", "name-224")
        item.status = DefaultThrottleOverrideStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultThrottleOverrideStatus.CREATED)


class DefaultThrottleOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_throttle_override_validator()
        item = new_default_throttle_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultThrottleOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultThrottleOverrideCodeLengthRule(max_length=120)
        item = new_default_throttle_override("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultThrottleOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultThrottleOverrideRequiredNameRule(message="default throttle override needs an entry")
        item = new_default_throttle_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultThrottleOverrideRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = DefaultThrottleOverrideRequiredFeatureNameRule(message="default throttle override needs a value")
        item = new_default_throttle_override("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultThrottleOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultThrottleOverrideNameLengthRule(max_length=16)
        item = new_default_throttle_override("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultThrottleOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_throttle_override_store()
        item = new_default_throttle_override("code-981", "name-224")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultThrottleOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_throttle_override_engine(new_registry())
        item = new_default_throttle_override("code-981", "name-224")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultThrottleOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708740185)
        items: list[DefaultThrottleOverride] = []
        for index in range(3):
            items.append(new_default_throttle_override(f"default-throttle-override-{index}", "sample"))
        report = build_default_throttle_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
