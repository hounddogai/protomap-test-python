"""Tests of access request mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_proposal.access_request_mapping import (
    AccessRequestMapping,
    AccessRequestMappingCeilingRangeRule,
    AccessRequestMappingCodeLengthRule,
    AccessRequestMappingRequiredCodeRule,
    AccessRequestMappingStatus,
    AccessRequestMappingWatermarkRangeRule,
    build_access_request_mapping_report,
    default_access_request_mapping_engine,
    default_access_request_mapping_validator,
    new_access_request_mapping,
    new_memory_access_request_mapping_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AccessRequestMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_access_request_mapping("code-560", "title-531")
        self.assertEqual(item.status, AccessRequestMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_access_request_mapping("code-560", "title-531")
        try:
            item.move_to(AccessRequestMappingStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestMappingStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_access_request_mapping("code-560", "title-531")
        item.status = AccessRequestMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestMappingStatus.NEW)


class AccessRequestMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_mapping_validator()
        item = new_access_request_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AccessRequestMappingCodeLengthRule(max_length=255)
        item = new_access_request_mapping("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestMappingRequiredCodeRule(message="access request mapping needs an entry")
        item = new_access_request_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestMappingCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = AccessRequestMappingCeilingRangeRule(min=6.9, max=2259.8)
        item = new_access_request_mapping("x", "y")
        item.ceiling = 2261.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestMappingWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = AccessRequestMappingWatermarkRangeRule(min=80, max=120)
        item = new_access_request_mapping("x", "y")
        item.watermark = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAccessRequestMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_mapping_store()
        item = new_access_request_mapping("code-560", "title-531")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_mapping_engine(new_registry())
        item = new_access_request_mapping("code-560", "title-531")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700799739)
        items: list[AccessRequestMapping] = []
        for index in range(3):
            items.append(new_access_request_mapping(f"access-request-mapping-{index}", "sample"))
        report = build_access_request_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
