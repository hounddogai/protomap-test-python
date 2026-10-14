"""Steward claims: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StewardClaimStatus(StrEnum):
    """Where a steward claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StewardClaim:
    """A steward claim. Its code is unique within a tenant."""

    code: str
    name: str
    feature_name: str
    threshold: float
    summary: str
    attributes: dict[str, str]
    visible: bool
    channel: str
    phone: str
    discount: float
    status: StewardClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StewardClaimStatus) -> bool:
        match self.status:
            case StewardClaimStatus.PROPOSED:
                match next_:
                    case StewardClaimStatus.WITHDRAWN:
                        return True
                return False
            case StewardClaimStatus.APPROVED:
                match next_:
                    case StewardClaimStatus.REJECTED | StewardClaimStatus.WITHDRAWN:
                        return True
                return False
            case StewardClaimStatus.REJECTED:
                return next_ == StewardClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: StewardClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'steward claim'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(self.discount * self.threshold, 2)

    def copy(self) -> StewardClaim:
        return StewardClaim(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            threshold=self.threshold,
            summary=self.summary,
            attributes=self.attributes,
            visible=self.visible,
            channel=self.channel,
            phone=self.phone,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_steward_claim(code: str, name: str) -> StewardClaim:
    """Starts a steward claim in status proposed."""
    return StewardClaim(
        code=code,
        name=name,
        feature_name="",
        threshold=0.0,
        summary="",
        attributes={},
        visible=False,
        channel="",
        phone="",
        discount=0.0,
        status=StewardClaimStatus.PROPOSED,
    )


class StewardClaimRule(Protocol):
    """A rule a steward claim must pass. Check returns its problems, or none."""

    def check(self, item: StewardClaim) -> list[str]: ...


@dataclass
class StewardClaimNameLengthRule:
    max_length: int

    def check(self, item: StewardClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardClaimDiscountRangeRule:
    min: float
    max: float

    def check(self, item: StewardClaim) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class StewardClaimAllowedChannelRule:
    allowed: list[str]

    def check(self, item: StewardClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is inconsistent"]
        return []


@dataclass
class StewardClaimVisibleGuardRule:
    limit: float

    def check(self, item: StewardClaim) -> list[str]:
        if item.visible and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while visible"]
        return []


@dataclass
class StewardClaimValidator:
    """Runs every rule of a steward claim."""

    rules: list[StewardClaimRule]

    def validate(self, item: StewardClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_claim_validator() -> StewardClaimValidator:
    return StewardClaimValidator(
        rules=[StewardClaimNameLengthRule(max_length=1000), StewardClaimDiscountRangeRule(min=0.9, max=717.4), StewardClaimAllowedChannelRule(allowed=["default"]), StewardClaimVisibleGuardRule(limit=3.0)],
    )


class StewardClaimStore(Protocol):
    """Keeps steward claims by code."""

    def find(self, code: str) -> StewardClaim | None: ...

    def save(self, item: StewardClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardClaim]: ...


@dataclass
class MemoryStewardClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardClaim]
    order: list[str]

    def find(self, code: str) -> StewardClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardClaim) -> None:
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

    def list(self) -> list[StewardClaim]:
        out: list[StewardClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_claim_store() -> StewardClaimStore:
    return MemoryStewardClaimStore(items={}, order=[])


@dataclass
class CachedStewardClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardClaimStore
    entries: dict[str, StewardClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardClaim]:
        return self.inner.list()


def new_cached_steward_claim_store(inner: MemoryStewardClaimStore, ttl: int, clock: Clock) -> StewardClaimStore:
    return CachedStewardClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardClaimQuery:
    """Selects steward claims. Empty fields match all."""

    channel: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardClaim) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardClaim]) -> list[StewardClaim]:
        matched: list[StewardClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_claims(store: StewardClaimStore, query: StewardClaimQuery) -> list[StewardClaim]:
    return query.apply(store.list())


@dataclass
class StewardClaimReport:
    """Totals of steward claims by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_steward_claim_report(title: str, items: list[StewardClaim], clock: Clock) -> StewardClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return StewardClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StewardClaimManager:
    """Moves steward claims through their life cycle and keeps a journal of what it did."""

    store: StewardClaimStore
    validator: StewardClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardClaimStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardClaimStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_steward_claim_manager(store: StewardClaimStore, clock: Clock) -> StewardClaimManager:
    return StewardClaimManager(store=store, validator=default_steward_claim_validator(), clock=clock, journal=[])


def probe_steward_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_steward_claim(score: float) -> str:
    """Names the band a steward claim score falls in."""
    if score < 50.6:
        return "low"
    if score < 89.0:
        return "medium"
    return "critical"


def steward_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
