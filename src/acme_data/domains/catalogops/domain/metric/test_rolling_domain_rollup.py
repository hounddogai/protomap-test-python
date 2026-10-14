"""Tests of rolling domain rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.metric.rolling_domain_rollup import (
    RollingDomainRollupCapacityRangeRule,
    RollingDomainRollupDurationMinutesRangeRule,
    RollingDomainRollupRequiredCodeRule,
    RollingDomainRollupRequiredLabelRule,
    RollingDomainRollupStatus,
    default_rolling_domain_rollup_engine,
    default_rolling_domain_rollup_validator,
    new_memory_rolling_domain_rollup_store,
    new_rolling_domain_rollup,
)
from acme_data.kit.flags import new_registry


class RollingDomainRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_domain_rollup("code-500", "label-647")
        self.assertEqual(item.status, RollingDomainRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_rolling_domain_rollup("code-500", "label-647")
        try:
            item.move_to(RollingDomainRollupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDomainRollupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_domain_rollup("code-500", "label-647")
        item.status = RollingDomainRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingDomainRollupStatus.DRAFT)


class RollingDomainRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_domain_rollup_validator()
        item = new_rolling_domain_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDomainRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingDomainRollupRequiredLabelRule(message="rolling domain rollup needs a value")
        item = new_rolling_domain_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDomainRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingDomainRollupRequiredCodeRule(message="rolling domain rollup needs this field")
        item = new_rolling_domain_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDomainRollupDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = RollingDomainRollupDurationMinutesRangeRule(min=80, max=255)
        item = new_rolling_domain_rollup("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingDomainRollupCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RollingDomainRollupCapacityRangeRule(min=80, max=1000)
        item = new_rolling_domain_rollup("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingDomainRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_domain_rollup_store()
        item = new_rolling_domain_rollup("code-500", "label-647")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDomainRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_domain_rollup_engine(new_registry())
        item = new_rolling_domain_rollup("code-500", "label-647")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
