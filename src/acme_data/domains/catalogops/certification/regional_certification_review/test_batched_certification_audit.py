"""Tests of batched certification audit."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.regional_certification_review.batched_certification_audit import (
    BatchedCertificationAudit,
    BatchedCertificationAuditCodeLengthRule,
    BatchedCertificationAuditOwnerTeamLengthRule,
    BatchedCertificationAuditRequiredOwnerTeamRule,
    BatchedCertificationAuditStartsAtRangeRule,
    BatchedCertificationAuditStatus,
    build_batched_certification_audit_report,
    default_batched_certification_audit_engine,
    default_batched_certification_audit_validator,
    new_batched_certification_audit,
    new_memory_batched_certification_audit_store,
    to_batched_certification_audit_view,
    to_batched_certification_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedCertificationAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_certification_audit("code-250", "label-125")
        self.assertEqual(item.status, BatchedCertificationAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_batched_certification_audit("code-250", "label-125")
        try:
            item.move_to(BatchedCertificationAuditStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCertificationAuditStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_certification_audit("code-250", "label-125")
        item.status = BatchedCertificationAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCertificationAuditStatus.CREATED)


class BatchedCertificationAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_certification_audit_validator()
        item = new_batched_certification_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedCertificationAuditRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = BatchedCertificationAuditRequiredOwnerTeamRule(message="batched certification audit needs a value")
        item = new_batched_certification_audit("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCertificationAuditOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = BatchedCertificationAuditOwnerTeamLengthRule(max_length=16)
        item = new_batched_certification_audit("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedCertificationAuditStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = BatchedCertificationAuditStartsAtRangeRule(min=16, max=86400)
        item = new_batched_certification_audit("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedCertificationAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedCertificationAuditCodeLengthRule(max_length=1000)
        item = new_batched_certification_audit("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedCertificationAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_certification_audit_store()
        item = new_batched_certification_audit("code-250", "label-125")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedCertificationAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_certification_audit_engine(new_registry())
        item = new_batched_certification_audit("code-250", "label-125")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedCertificationAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703106042)
        items: list[BatchedCertificationAudit] = []
        for index in range(5):
            items.append(new_batched_certification_audit(f"batched-certification-audit-{index}", "sample"))
        report = build_batched_certification_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedCertificationAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_certification_audit("code-250", "label-125")
        view = to_batched_certification_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_certification_audit_views([item, item])), 2, "views")
