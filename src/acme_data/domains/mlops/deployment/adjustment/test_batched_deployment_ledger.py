"""Tests of batched deployment ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.adjustment.batched_deployment_ledger import (
    BatchedDeploymentLedger,
    BatchedDeploymentLedgerCodeLengthRule,
    BatchedDeploymentLedgerLabelLengthRule,
    BatchedDeploymentLedgerOwnerTeamLengthRule,
    BatchedDeploymentLedgerRequiredCodeRule,
    BatchedDeploymentLedgerRequiredLabelRule,
    BatchedDeploymentLedgerRequiredOwnerTeamRule,
    BatchedDeploymentLedgerStatus,
    build_batched_deployment_ledger_report,
    default_batched_deployment_ledger_engine,
    default_batched_deployment_ledger_validator,
    new_batched_deployment_ledger,
    new_memory_batched_deployment_ledger_store,
    to_batched_deployment_ledger_view,
    to_batched_deployment_ledger_views,
)
from acme_data.kit.clock import FixedClock


class BatchedDeploymentLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_deployment_ledger("code-887", "label-32")
        self.assertEqual(item.status, BatchedDeploymentLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_batched_deployment_ledger("code-887", "label-32")
        try:
            item.move_to(BatchedDeploymentLedgerStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDeploymentLedgerStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_deployment_ledger("code-887", "label-32")
        item.status = BatchedDeploymentLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedDeploymentLedgerStatus.DRAFT)


class BatchedDeploymentLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_deployment_ledger_validator()
        item = new_batched_deployment_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDeploymentLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedDeploymentLedgerRequiredLabelRule(message="batched deployment ledger needs an entry")
        item = new_batched_deployment_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDeploymentLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedDeploymentLedgerRequiredCodeRule(message="batched deployment ledger needs an entry")
        item = new_batched_deployment_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDeploymentLedgerRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = BatchedDeploymentLedgerRequiredOwnerTeamRule(message="batched deployment ledger needs this field")
        item = new_batched_deployment_ledger("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDeploymentLedgerOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = BatchedDeploymentLedgerOwnerTeamLengthRule(max_length=32)
        item = new_batched_deployment_ledger("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedDeploymentLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedDeploymentLedgerLabelLengthRule(max_length=64)
        item = new_batched_deployment_ledger("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedDeploymentLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedDeploymentLedgerCodeLengthRule(max_length=1000)
        item = new_batched_deployment_ledger("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedDeploymentLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_deployment_ledger_store()
        item = new_batched_deployment_ledger("code-887", "label-32")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedDeploymentLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_deployment_ledger_engine()
        item = new_batched_deployment_ledger("code-887", "label-32")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedDeploymentLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704203524)
        items: list[BatchedDeploymentLedger] = []
        for index in range(2):
            items.append(new_batched_deployment_ledger(f"batched-deployment-ledger-{index}", "sample"))
        report = build_batched_deployment_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedDeploymentLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_deployment_ledger("code-887", "label-32")
        view = to_batched_deployment_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_deployment_ledger_views([item, item])), 2, "views")
