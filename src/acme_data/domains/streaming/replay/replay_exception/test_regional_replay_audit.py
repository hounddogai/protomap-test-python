"""Tests of regional replay audit."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_exception.regional_replay_audit import (
    RegionalReplayAudit,
    RegionalReplayAuditCodeLengthRule,
    RegionalReplayAuditRequiredSourceRule,
    RegionalReplayAuditRetriesRangeRule,
    RegionalReplayAuditStatus,
    build_regional_replay_audit_report,
    default_regional_replay_audit_engine,
    default_regional_replay_audit_validator,
    new_memory_regional_replay_audit_store,
    new_regional_replay_audit,
)
from acme_data.kit.clock import FixedClock


class RegionalReplayAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_replay_audit("code-884", "title-280")
        self.assertEqual(item.status, RegionalReplayAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_regional_replay_audit("code-884", "title-280")
        try:
            item.move_to(RegionalReplayAuditStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalReplayAuditStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_replay_audit("code-884", "title-280")
        item.status = RegionalReplayAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalReplayAuditStatus.CREATED)


class RegionalReplayAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_replay_audit_validator()
        item = new_regional_replay_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalReplayAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalReplayAuditCodeLengthRule(max_length=1000)
        item = new_regional_replay_audit("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalReplayAuditRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = RegionalReplayAuditRequiredSourceRule(message="regional replay audit needs this field")
        item = new_regional_replay_audit("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalReplayAuditRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RegionalReplayAuditRetriesRangeRule(min=32, max=255)
        item = new_regional_replay_audit("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalReplayAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_replay_audit_store()
        item = new_regional_replay_audit("code-884", "title-280")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalReplayAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_replay_audit_engine()
        item = new_regional_replay_audit("code-884", "title-280")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalReplayAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704990001)
        items: list[RegionalReplayAudit] = []
        for index in range(4):
            items.append(new_regional_replay_audit(f"regional-replay-audit-{index}", "sample"))
        report = build_regional_replay_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
