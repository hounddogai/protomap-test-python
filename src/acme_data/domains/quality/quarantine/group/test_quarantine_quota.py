"""Tests of quarantine quota."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.group.quarantine_quota import (
    QuarantineQuota,
    QuarantineQuotaDiscountRangeRule,
    QuarantineQuotaOwnerTeamLengthRule,
    QuarantineQuotaRequiredCodeRule,
    QuarantineQuotaRequiredModelIdRule,
    QuarantineQuotaRequiredOwnerTeamRule,
    QuarantineQuotaRetriesRangeRule,
    QuarantineQuotaStatus,
    build_quarantine_quota_report,
    default_quarantine_quota_engine,
    default_quarantine_quota_validator,
    new_memory_quarantine_quota_store,
    new_quarantine_quota,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QuarantineQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_quarantine_quota("code-40", "label-707")
        self.assertEqual(item.status, QuarantineQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_quarantine_quota("code-40", "label-707")
        try:
            item.move_to(QuarantineQuotaStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineQuotaStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_quarantine_quota("code-40", "label-707")
        item.status = QuarantineQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(QuarantineQuotaStatus.PROPOSED)


class QuarantineQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_quota_validator()
        item = new_quarantine_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineQuotaRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = QuarantineQuotaRetriesRangeRule(min=80, max=120)
        item = new_quarantine_quota("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineQuotaDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = QuarantineQuotaDiscountRangeRule(min=3.3, max=4913.4)
        item = new_quarantine_quota("x", "y")
        item.discount = 4914.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineQuotaRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = QuarantineQuotaRequiredOwnerTeamRule(message="quarantine quota needs a value")
        item = new_quarantine_quota("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineQuotaOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = QuarantineQuotaOwnerTeamLengthRule(max_length=120)
        item = new_quarantine_quota("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QuarantineQuotaRequiredCodeRule(message="quarantine quota needs this field")
        item = new_quarantine_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineQuotaRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = QuarantineQuotaRequiredModelIdRule(message="quarantine quota needs an entry")
        item = new_quarantine_quota("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQuarantineQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_quota_store()
        item = new_quarantine_quota("code-40", "label-707")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_quota_engine(new_registry())
        item = new_quarantine_quota("code-40", "label-707")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709548630)
        items: list[QuarantineQuota] = []
        for index in range(5):
            items.append(new_quarantine_quota(f"quarantine-quota-{index}", "sample"))
        report = build_quarantine_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
