"""Rolling consent claims: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.budget.retention_budget import retention_budget_bucket
from acme_data.domains.governance.retention.budget.retention_snapshot import RetentionSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingConsentClaimStatus(StrEnum):
    """Where a rolling consent claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingConsentClaim:
    """One rolling consent claim, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    amount: float
    watermark: int
    owner_team: str
    pinned: bool
    status: RollingConsentClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingConsentClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingConsentClaimStatus) -> bool:
        match self.status:
            case RollingConsentClaimStatus.REQUESTED:
                match next_:
                    case RollingConsentClaimStatus.GRANTED | RollingConsentClaimStatus.REVOKED:
                        return True
                return False
            case RollingConsentClaimStatus.GRANTED:
                match next_:
                    case RollingConsentClaimStatus.REVOKED | RollingConsentClaimStatus.EXPIRED:
                        return True
                return False
            case RollingConsentClaimStatus.REVOKED:
                return next_ == RollingConsentClaimStatus.EXPIRED
        return False

    def move_to(self, next_: RollingConsentClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling consent claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'rolling consent claim'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.watermark) * self.amount, 2)

    def copy(self) -> RollingConsentClaim:
        return RollingConsentClaim(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            amount=self.amount,
            watermark=self.watermark,
            owner_team=self.owner_team,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_consent_claim(code: str, title: str) -> RollingConsentClaim:
    """Starts a rolling consent claim in status requested."""
    return RollingConsentClaim(
        code=code,
        title=title,
        ends_at=0,
        amount=0.0,
        watermark=0,
        owner_team="",
        pinned=False,
        status=RollingConsentClaimStatus.REQUESTED,
    )


class RollingConsentClaimRule(Protocol):
    """A rule a rolling consent claim must pass. Check returns its problems, or none."""

    def check(self, item: RollingConsentClaim) -> list[str]: ...


@dataclass
class RollingConsentClaimRequiredOwnerTeamRule:
    message: str

    def check(self, item: RollingConsentClaim) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConsentClaimOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RollingConsentClaim) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingConsentClaimPinnedGuardRule:
    limit: int

    def check(self, item: RollingConsentClaim) -> list[str]:
        if item.pinned and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RollingConsentClaimValidator:
    """Runs every rule of a rolling consent claim."""

    rules: list[RollingConsentClaimRule]

    def validate(self, item: RollingConsentClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingConsentClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingConsentClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_consent_claim_validator() -> RollingConsentClaimValidator:
    return RollingConsentClaimValidator(
        rules=[RollingConsentClaimRequiredOwnerTeamRule(message="rolling consent claim needs a value"), RollingConsentClaimOwnerTeamLengthRule(max_length=3600), RollingConsentClaimPinnedGuardRule(limit=255)],
    )


class RollingConsentClaimStore(Protocol):
    """Keeps rolling consent claims by code."""

    def find(self, code: str) -> RollingConsentClaim | None: ...

    def save(self, item: RollingConsentClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingConsentClaim]: ...


@dataclass
class MemoryRollingConsentClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingConsentClaim]
    order: list[str]

    def find(self, code: str) -> RollingConsentClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingConsentClaim) -> None:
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

    def list(self) -> list[RollingConsentClaim]:
        out: list[RollingConsentClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_consent_claim_store() -> RollingConsentClaimStore:
    return MemoryRollingConsentClaimStore(items={}, order=[])


@dataclass
class CachedRollingConsentClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingConsentClaimStore
    entries: dict[str, RollingConsentClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingConsentClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingConsentClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingConsentClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingConsentClaim]:
        return self.inner.list()


def new_cached_rolling_consent_claim_store(
    inner: MemoryRollingConsentClaimStore,
    ttl: int,
    clock: Clock,
) -> RollingConsentClaimStore:
    return CachedRollingConsentClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingConsentClaimQuery:
    """Selects rolling consent claims. Empty fields match all."""

    owner_team: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingConsentClaim) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingConsentClaim]) -> list[RollingConsentClaim]:
        matched: list[RollingConsentClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_consent_claims(
    store: RollingConsentClaimStore,
    query: RollingConsentClaimQuery,
) -> list[RollingConsentClaim]:
    return query.apply(store.list())


class RollingConsentClaimFactor(Protocol):
    """One step of the rolling consent claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingConsentClaim, value: float) -> float: ...


@dataclass
class FlaggedRollingConsentClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingConsentClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingConsentClaimEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: RollingConsentClaim, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredRollingConsentClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingConsentClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingConsentClaimEngine:
    """Runs the rolling consent claim steps in order and keeps a trace of each."""

    steps: list[RollingConsentClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingConsentClaim) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingConsentClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_consent_claim_engine(flags: Registry) -> RollingConsentClaimEngine:
    return RollingConsentClaimEngine(
        steps=[FlaggedRollingConsentClaimAdjuster(flags=flags, flag="rolling-consent-claim-lenient", percent=3.2), RollingConsentClaimEndsAtOffsetAdjuster(weight=0.91), TieredRollingConsentClaimAdjuster(bounds=[2573.0, 4436.0, 8353.0], rates=[1.14, 0.85, 0.9])],
        trace=[],
        floor=3.8,
        ceiling=73444.9,
    )


@dataclass
class RollingConsentClaimReport:
    """Totals of rolling consent claims by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_rolling_consent_claim_report(
    title: str,
    items: list[RollingConsentClaim],
    clock: Clock,
) -> RollingConsentClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingConsentClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingConsentClaimService:
    """Moves rolling consent claims through their life cycle and keeps a journal of what it did."""

    store: RollingConsentClaimStore
    validator: RollingConsentClaimValidator
    clock: Clock
    journal: list[str]
    engine: RollingConsentClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consent claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingConsentClaimStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consent claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingConsentClaimStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consent claim {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_rolling_consent_claim_service(
    store: RollingConsentClaimStore,
    clock: Clock,
    flags: Registry,
) -> RollingConsentClaimService:
    return RollingConsentClaimService(
        store=store,
        validator=default_rolling_consent_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_consent_claim_engine(flags),
    )


def rolling_consent_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_rolling_consent_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-consent-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_consent_claim_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_rolling_consent_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_retention_snapshots_for_claim(items: list[RetentionSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_rolling_consent_claims_from_snapshot(items: list[RetentionSnapshot]) -> list[RollingConsentClaim]:
    out: list[RollingConsentClaim] = []
    for item in items:
        derived = new_rolling_consent_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_rolling_consent_claim(item: RollingConsentClaim) -> str:
    return retention_budget_bucket(item.effective_value())
