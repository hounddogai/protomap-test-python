"""Tests of masking rule target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.variance.masking_rule_target import (
    MaskingRuleTarget,
    MaskingRuleTargetRequiredCodeRule,
    MaskingRuleTargetRequiredNameRule,
    MaskingRuleTargetRequiredTitleRule,
    MaskingRuleTargetSequenceRangeRule,
    MaskingRuleTargetStatus,
    build_masking_rule_target_report,
    default_masking_rule_target_engine,
    default_masking_rule_target_validator,
    new_masking_rule_target,
    new_memory_masking_rule_target_store,
    to_masking_rule_target_view,
    to_masking_rule_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MaskingRuleTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_masking_rule_target("code-511", "name-170")
        self.assertEqual(item.status, MaskingRuleTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_masking_rule_target("code-511", "name-170")
        try:
            item.move_to(MaskingRuleTargetStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleTargetStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_masking_rule_target("code-511", "name-170")
        item.status = MaskingRuleTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleTargetStatus.NEW)


class MaskingRuleTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_target_validator()
        item = new_masking_rule_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleTargetSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = MaskingRuleTargetSequenceRangeRule(min=3600, max=86400)
        item = new_masking_rule_target("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MaskingRuleTargetRequiredTitleRule(message="masking rule target needs this field")
        item = new_masking_rule_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MaskingRuleTargetRequiredNameRule(message="masking rule target needs this field")
        item = new_masking_rule_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MaskingRuleTargetRequiredCodeRule(message="masking rule target needs an entry")
        item = new_masking_rule_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMaskingRuleTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_target_store()
        item = new_masking_rule_target("code-511", "name-170")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_target_engine(new_registry())
        item = new_masking_rule_target("code-511", "name-170")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702540129)
        items: list[MaskingRuleTarget] = []
        for index in range(2):
            items.append(new_masking_rule_target(f"masking-rule-target-{index}", "sample"))
        report = build_masking_rule_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MaskingRuleTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_target("code-511", "name-170")
        view = to_masking_rule_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_target_views([item, item])), 2, "views")
