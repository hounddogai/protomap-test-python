"""Shadow claims: the record, its validation rules, stores, calculation, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.evaluation_tier.legacy_evaluation_ledger import (
    LegacyEvaluationLedger,
    classify_legacy_evaluation_ledger,
)
from acme_data.domains.mlops.rollback.score.scheduled_rollback_rollup import (
    ScheduledRollbackRollup,
    scheduled_rollback_rollup_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ShadowClaimStatus(StrEnum):
    """Where a shadow claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ShadowClaim:
    """One shadow claim, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    score: float
    ends_at: int
    active: bool
    job_id: str
    unit: str
    segment: str
    status: ShadowClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ShadowClaimStatus) -> bool:
        match self.status:
            case ShadowClaimStatus.DRAFT:
                match next_:
                    case ShadowClaimStatus.CLOSED:
                        return True
                return False
            case ShadowClaimStatus.PENDING:
                match next_:
                    case ShadowClaimStatus.ACTIVE:
                        return True
                return False
            case ShadowClaimStatus.ACTIVE:
                match next_:
                    case ShadowClaimStatus.SUSPENDED | ShadowClaimStatus.CLOSED:
                        return True
                return False
            case ShadowClaimStatus.SUSPENDED:
                return next_ == ShadowClaimStatus.CLOSED
        return False

    def move_to(self, next_: ShadowClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_total(self) -> float:
        return round(self.score + float(self.ends_at), 2)

    def copy(self) -> ShadowClaim:
        return ShadowClaim(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            score=self.score,
            ends_at=self.ends_at,
            active=self.active,
            job_id=self.job_id,
            unit=self.unit,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_shadow_claim(code: str, title: str) -> ShadowClaim:
    """Starts a shadow claim in status draft."""
    return ShadowClaim(
        code=code,
        title=title,
        owner_team="",
        score=0.0,
        ends_at=0,
        active=False,
        job_id="",
        unit="",
        segment="",
        status=ShadowClaimStatus.DRAFT,
    )


class ShadowClaimRule(Protocol):
    """A rule a shadow claim must pass. Check returns its problems, or none."""

    def check(self, item: ShadowClaim) -> list[str]: ...


@dataclass
class ShadowClaimRequiredJobIdRule:
    message: str

    def check(self, item: ShadowClaim) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowClaimRequiredOwnerTeamRule:
    message: str

    def check(self, item: ShadowClaim) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowClaimCodeLengthRule:
    max_length: int

    def check(self, item: ShadowClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowClaimActiveGuardRule:
    limit: float

    def check(self, item: ShadowClaim) -> list[str]:
        if item.active and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while active"]
        return []


@dataclass
class ShadowClaimAllowedUnitRule:
    allowed: list[str]

    def check(self, item: ShadowClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is not allowed"]
        return []


@dataclass
class ShadowClaimCodePrefixRule:
    prefix: str

    def check(self, item: ShadowClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowClaimValidator:
    """Runs every rule of a shadow claim."""

    rules: list[ShadowClaimRule]

    def validate(self, item: ShadowClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_claim_validator() -> ShadowClaimValidator:
    return ShadowClaimValidator(
        rules=[ShadowClaimRequiredJobIdRule(message="shadow claim needs this field"), ShadowClaimRequiredOwnerTeamRule(message="shadow claim needs a value"), ShadowClaimCodeLengthRule(max_length=86400), ShadowClaimActiveGuardRule(limit=2.9), ShadowClaimAllowedUnitRule(allowed=["rolling", "legacy"]), ShadowClaimCodePrefixRule(prefix="REF")],
    )


class ShadowClaimStore(Protocol):
    """Keeps shadow claims by code."""

    def find(self, code: str) -> ShadowClaim | None: ...

    def save(self, item: ShadowClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowClaim]: ...


@dataclass
class MemoryShadowClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowClaim]
    order: list[str]

    def find(self, code: str) -> ShadowClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowClaim) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ShadowClaim]:
        out: list[ShadowClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_claim_store() -> ShadowClaimStore:
    return MemoryShadowClaimStore(items={}, order=[])


@dataclass
class CachedShadowClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowClaimStore
    entries: dict[str, ShadowClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowClaim]:
        return self.inner.list()


def new_cached_shadow_claim_store(inner: MemoryShadowClaimStore, ttl: int, clock: Clock) -> ShadowClaimStore:
    return CachedShadowClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowClaimQuery:
    """Selects shadow claims. Empty fields match all."""

    owner_team: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowClaim) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowClaim]) -> list[ShadowClaim]:
        matched: list[ShadowClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_claims(store: ShadowClaimStore, query: ShadowClaimQuery) -> list[ShadowClaim]:
    return query.apply(store.list())


class ShadowClaimAdjuster(Protocol):
    """One step of the shadow claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowClaim, value: float) -> float: ...


@dataclass
class ShadowClaimEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: ShadowClaim, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredShadowClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingShadowClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamShadowClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ShadowClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapShadowClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ShadowClaimEngine:
    """Runs the shadow claim steps in order and keeps a trace of each."""

    steps: list[ShadowClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ShadowClaim) -> float:
        current = item.adjusted_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_shadow_claim_engine() -> ShadowClaimEngine:
    return ShadowClaimEngine(
        steps=[ShadowClaimEndsAtOffsetAdjuster(weight=0.43), TieredShadowClaimAdjuster(bounds=[5261.0, 5716.0, 7402.0, 9156.0], rates=[1.14, 0.85, 0.85, 0.92]), RoundingShadowClaimAdjuster(step=0.1), OwnerTeamShadowClaimAdjuster(factors={"west": 1.27}), CapShadowClaimAdjuster(cap=35713.0)],
        trace=[],
        floor=4.8,
        ceiling=34364.5,
    )


@dataclass
class ShadowClaimView:
    """How screens and exports show a shadow claim."""

    code: str
    title: str
    owner_team_text: str
    score: str
    ends_at_text: str
    active: str
    job_id: str
    unit: str
    segment: str
    status_label: str


def to_shadow_claim_view(item: ShadowClaim) -> ShadowClaimView:
    return ShadowClaimView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 120),
        owner_team_text=item.owner_team,
        score=format(item.score, ".2f"),
        ends_at_text=str(item.ends_at),
        active=f"{item.active}",
        job_id=item.job_id,
        unit=item.unit,
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_shadow_claim_views(items: list[ShadowClaim]) -> list[ShadowClaimView]:
    views: list[ShadowClaimView] = []
    for item in items:
        views.append(to_shadow_claim_view(item))
    return views


def sum_shadow_claim_view(view: ShadowClaimView) -> float:
    parsed_score = float(view.score)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_score + float(parsed_ends_at)


@dataclass
class ShadowClaimWorkflow:
    """Moves shadow claims through their life cycle and keeps a journal of what it did."""

    store: ShadowClaimStore
    validator: ShadowClaimValidator
    clock: Clock
    journal: list[str]
    engine: ShadowClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowClaimStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowClaimStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow claim {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_shadow_claim_workflow(store: ShadowClaimStore, clock: Clock) -> ShadowClaimWorkflow:
    return ShadowClaimWorkflow(
        store=store,
        validator=default_shadow_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_claim_engine(),
    )


def normalize_shadow_claim_code(code: str) -> str:
    """Puts a shadow claim code in its canonical SC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SC-"):
        return clean
    return f"SC-{clean.replace(' ', '-')}"


def probe_shadow_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def shadow_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_rollback_rollups_for_claim(items: list[ScheduledRollbackRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_shadow_claims_from_rollup(items: list[ScheduledRollbackRollup]) -> list[ShadowClaim]:
    out: list[ShadowClaim] = []
    for item in items:
        derived = new_shadow_claim(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_shadow_claim(item: ShadowClaim) -> float:
    return scheduled_rollback_rollup_weight(6, True)


def summarize_legacy_evaluation_ledgers_for_claim(items: list[LegacyEvaluationLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_shadow_claims_from_ledger(items: list[LegacyEvaluationLedger]) -> list[ShadowClaim]:
    out: list[ShadowClaim] = []
    for item in items:
        derived = new_shadow_claim(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_shadow_claim(item: ShadowClaim) -> str:
    return classify_legacy_evaluation_ledger(item.adjusted_total())
