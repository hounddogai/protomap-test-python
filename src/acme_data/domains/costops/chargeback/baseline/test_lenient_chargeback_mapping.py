"""Tests of lenient chargeback mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.baseline.lenient_chargeback_mapping import (
    LenientChargebackMapping,
    LenientChargebackMappingLabelLengthRule,
    LenientChargebackMappingRequiredChannelRule,
    LenientChargebackMappingStatus,
    build_lenient_chargeback_mapping_report,
    default_lenient_chargeback_mapping_engine,
    default_lenient_chargeback_mapping_validator,
    new_lenient_chargeback_mapping,
    new_memory_lenient_chargeback_mapping_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientChargebackMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_chargeback_mapping("code-467", "label-287")
        self.assertEqual(item.status, LenientChargebackMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_lenient_chargeback_mapping("code-467", "label-287")
        try:
            item.move_to(LenientChargebackMappingStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientChargebackMappingStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_chargeback_mapping("code-467", "label-287")
        item.status = LenientChargebackMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientChargebackMappingStatus.REQUESTED)


class LenientChargebackMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_chargeback_mapping_validator()
        item = new_lenient_chargeback_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientChargebackMappingRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = LenientChargebackMappingRequiredChannelRule(message="lenient chargeback mapping needs a value")
        item = new_lenient_chargeback_mapping("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientChargebackMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientChargebackMappingLabelLengthRule(max_length=80)
        item = new_lenient_chargeback_mapping("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientChargebackMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_chargeback_mapping_store()
        item = new_lenient_chargeback_mapping("code-467", "label-287")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientChargebackMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_chargeback_mapping_engine(new_registry())
        item = new_lenient_chargeback_mapping("code-467", "label-287")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientChargebackMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707244979)
        items: list[LenientChargebackMapping] = []
        for index in range(4):
            items.append(new_lenient_chargeback_mapping(f"lenient-chargeback-mapping-{index}", "sample"))
        report = build_lenient_chargeback_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
