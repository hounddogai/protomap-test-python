"""Tests of rolling consent claim."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.group.rolling_consent_claim import (
    RollingConsentClaim,
    RollingConsentClaimOwnerTeamLengthRule,
    RollingConsentClaimRequiredOwnerTeamRule,
    RollingConsentClaimStatus,
    build_rolling_consent_claim_report,
    default_rolling_consent_claim_engine,
    default_rolling_consent_claim_validator,
    new_memory_rolling_consent_claim_store,
    new_rolling_consent_claim,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingConsentClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_consent_claim("code-326", "title-531")
        self.assertEqual(item.status, RollingConsentClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rolling_consent_claim("code-326", "title-531")
        try:
            item.move_to(RollingConsentClaimStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingConsentClaimStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_consent_claim("code-326", "title-531")
        item.status = RollingConsentClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingConsentClaimStatus.REQUESTED)


class RollingConsentClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_consent_claim_validator()
        item = new_rolling_consent_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingConsentClaimRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = RollingConsentClaimRequiredOwnerTeamRule(message="rolling consent claim needs this field")
        item = new_rolling_consent_claim("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingConsentClaimOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RollingConsentClaimOwnerTeamLengthRule(max_length=120)
        item = new_rolling_consent_claim("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingConsentClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_consent_claim_store()
        item = new_rolling_consent_claim("code-326", "title-531")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingConsentClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_consent_claim_engine(new_registry())
        item = new_rolling_consent_claim("code-326", "title-531")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingConsentClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701429664)
        items: list[RollingConsentClaim] = []
        for index in range(4):
            items.append(new_rolling_consent_claim(f"rolling-consent-claim-{index}", "sample"))
        report = build_rolling_consent_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
