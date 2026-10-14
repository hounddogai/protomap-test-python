"""Quarantine quotas: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineQuotaStatus(StrEnum):
    """Where a quarantine quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QuarantineQuota:
    """The record of a quarantine quota and its current status."""

    code: str
    label: str
    attributes: dict[str, str]
    model_id: str
    retries: int
    amount: float
    batch_size: int
    owner_team: str
    discount: float
    active: bool
    status: QuarantineQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QuarantineQuotaStatus) -> bool:
        match self.status:
            case QuarantineQuotaStatus.PROPOSED:
                return next_ == QuarantineQuotaStatus.APPROVED or next_ == QuarantineQuotaStatus.WITHDRAWN
            case QuarantineQuotaStatus.APPROVED:
                match next_:
                    case QuarantineQuotaStatus.REJECTED | QuarantineQuotaStatus.WITHDRAWN:
                        return True
                return False
            case QuarantineQuotaStatus.REJECTED:
                return next_ == QuarantineQuotaStatus.WITHDRAWN
        return False

    def move_to(self, next_: QuarantineQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.retries) + self.discount, 2)

    def copy(self) -> QuarantineQuota:
        return QuarantineQuota(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            model_id=self.model_id,
            retries=self.retries,
            amount=self.amount,
            batch_size=self.batch_size,
            owner_team=self.owner_team,
            discount=self.discount,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_quarantine_quota(code: str, label: str) -> QuarantineQuota:
    """Starts a quarantine quota in status proposed."""
    return QuarantineQuota(
        code=code,
        label=label,
        attributes={},
        model_id="",
        retries=0,
        amount=0.0,
        batch_size=0,
        owner_team="",
        discount=0.0,
        active=False,
        status=QuarantineQuotaStatus.PROPOSED,
    )


class QuarantineQuotaRule(Protocol):
    """A rule a quarantine quota must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineQuota) -> list[str]: ...


@dataclass
class QuarantineQuotaRetriesRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineQuota) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineQuotaDiscountRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineQuota) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class QuarantineQuotaRequiredOwnerTeamRule:
    message: str

    def check(self, item: QuarantineQuota) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineQuotaOwnerTeamLengthRule:
    max_length: int

    def check(self, item: QuarantineQuota) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineQuotaRequiredCodeRule:
    message: str

    def check(self, item: QuarantineQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineQuotaRequiredModelIdRule:
    message: str

    def check(self, item: QuarantineQuota) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineQuotaValidator:
    """Runs every rule of a quarantine quota."""

    rules: list[QuarantineQuotaRule]

    def validate(self, item: QuarantineQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_quota_validator() -> QuarantineQuotaValidator:
    return QuarantineQuotaValidator(
        rules=[QuarantineQuotaRetriesRangeRule(min=3600, max=86400), QuarantineQuotaDiscountRangeRule(min=7.7, max=2138.7), QuarantineQuotaRequiredOwnerTeamRule(message="quarantine quota needs this field"), QuarantineQuotaOwnerTeamLengthRule(max_length=86400), QuarantineQuotaRequiredCodeRule(message="quarantine quota needs this field"), QuarantineQuotaRequiredModelIdRule(message="quarantine quota needs an entry")],
    )


class QuarantineQuotaStore(Protocol):
    """Keeps quarantine quotas by code."""

    def find(self, code: str) -> QuarantineQuota | None: ...

    def save(self, item: QuarantineQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineQuota]: ...


@dataclass
class MemoryQuarantineQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineQuota]
    order: list[str]

    def find(self, code: str) -> QuarantineQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineQuota) -> None:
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

    def list(self) -> list[QuarantineQuota]:
        out: list[QuarantineQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_quota_store() -> QuarantineQuotaStore:
    return MemoryQuarantineQuotaStore(items={}, order=[])


@dataclass
class CachedQuarantineQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineQuotaStore
    entries: dict[str, QuarantineQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineQuota]:
        return self.inner.list()


def new_cached_quarantine_quota_store(
    inner: MemoryQuarantineQuotaStore,
    ttl: int,
    clock: Clock,
) -> QuarantineQuotaStore:
    return CachedQuarantineQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineQuotaQuery:
    """Selects quarantine quotas. Empty fields match all."""

    owner_team: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineQuota) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineQuota]) -> list[QuarantineQuota]:
        matched: list[QuarantineQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_quotas(store: QuarantineQuotaStore, query: QuarantineQuotaQuery) -> list[QuarantineQuota]:
    return query.apply(store.list())


class QuarantineQuotaStep(Protocol):
    """One step of the quarantine quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineQuota, value: float) -> float: ...


@dataclass
class FlaggedQuarantineQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQuarantineQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumQuarantineQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QuarantineQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamQuarantineQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: QuarantineQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentQuarantineQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QuarantineQuotaRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: QuarantineQuota, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class QuarantineQuotaEngine:
    """Runs the quarantine quota steps in order and keeps a trace of each."""

    steps: list[QuarantineQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QuarantineQuota) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[QuarantineQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_quarantine_quota_engine(flags: Registry) -> QuarantineQuotaEngine:
    return QuarantineQuotaEngine(
        steps=[FlaggedQuarantineQuotaAdjuster(flags=flags, flag="quarantine-quota-weighted", percent=4.0), TieredQuarantineQuotaAdjuster(bounds=[1000.0, 2704.0], rates=[0.92, 0.95]), MinimumQuarantineQuotaAdjuster(minimum=26.9), OwnerTeamQuarantineQuotaAdjuster(factors={"east": 0.71}), PercentQuarantineQuotaAdjuster(percent=-11.3), QuarantineQuotaRetriesOffsetAdjuster(weight=1.01)],
        trace=[],
        floor=0.1,
        ceiling=69004.6,
    )


@dataclass
class QuarantineQuotaReport:
    """Totals of quarantine quotas by owner team."""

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


def build_quarantine_quota_report(title: str, items: list[QuarantineQuota], clock: Clock) -> QuarantineQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return QuarantineQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QuarantineQuotaManager:
    """Moves quarantine quotas through their life cycle and keeps a journal of what it did."""

    store: QuarantineQuotaStore
    validator: QuarantineQuotaValidator
    clock: Clock
    journal: list[str]
    engine: QuarantineQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine quota {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_quarantine_quota_manager(
    store: QuarantineQuotaStore,
    clock: Clock,
    flags: Registry,
) -> QuarantineQuotaManager:
    return QuarantineQuotaManager(
        store=store,
        validator=default_quarantine_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_quarantine_quota_engine(flags),
    )


def normalize_quarantine_quota_code(code: str) -> str:
    """Puts a quarantine quota code in its canonical QQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QQ-"):
        return clean
    return f"QQ-{clean.replace(' ', '-')}"


def quarantine_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_quarantine_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_quarantine_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
