"""Legacy cache entry notices: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyCacheEntryNoticeStatus(StrEnum):
    """Where a legacy cache entry notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyCacheEntryNotice:
    """One legacy cache entry notice, with what the planners need to act on it."""

    code: str
    name: str
    retries: int
    job_id: str
    weight: float
    batch_size: int
    model_id: str
    budget: float
    status: LegacyCacheEntryNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCacheEntryNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyCacheEntryNoticeStatus) -> bool:
        match self.status:
            case LegacyCacheEntryNoticeStatus.PROPOSED:
                match next_:
                    case LegacyCacheEntryNoticeStatus.APPROVED | LegacyCacheEntryNoticeStatus.REJECTED:
                        return True
                return False
            case LegacyCacheEntryNoticeStatus.APPROVED:
                match next_:
                    case LegacyCacheEntryNoticeStatus.REJECTED:
                        return True
                return False
            case LegacyCacheEntryNoticeStatus.REJECTED:
                return next_ == LegacyCacheEntryNoticeStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyCacheEntryNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cache entry notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_total(self) -> float:
        return round(float(self.retries) - self.budget, 2)

    def copy(self) -> LegacyCacheEntryNotice:
        return LegacyCacheEntryNotice(
            code=self.code,
            name=self.name,
            retries=self.retries,
            job_id=self.job_id,
            weight=self.weight,
            batch_size=self.batch_size,
            model_id=self.model_id,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_cache_entry_notice(code: str, name: str) -> LegacyCacheEntryNotice:
    """Starts a legacy cache entry notice in status proposed."""
    return LegacyCacheEntryNotice(
        code=code,
        name=name,
        retries=0,
        job_id="",
        weight=0.0,
        batch_size=0,
        model_id="",
        budget=0.0,
        status=LegacyCacheEntryNoticeStatus.PROPOSED,
    )


class LegacyCacheEntryNoticeRule(Protocol):
    """A rule a legacy cache entry notice must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCacheEntryNotice) -> list[str]: ...


@dataclass
class LegacyCacheEntryNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyCacheEntryNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class LegacyCacheEntryNoticeCodeLengthRule:
    max_length: int

    def check(self, item: LegacyCacheEntryNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCacheEntryNoticeWeightRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCacheEntryNotice) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class LegacyCacheEntryNoticeRequiredModelIdRule:
    message: str

    def check(self, item: LegacyCacheEntryNotice) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCacheEntryNoticeBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCacheEntryNotice) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCacheEntryNoticeValidator:
    """Runs every rule of a legacy cache entry notice."""

    rules: list[LegacyCacheEntryNoticeRule]

    def validate(self, item: LegacyCacheEntryNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCacheEntryNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCacheEntryNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cache_entry_notice_validator() -> LegacyCacheEntryNoticeValidator:
    return LegacyCacheEntryNoticeValidator(
        rules=[LegacyCacheEntryNoticeAllowedCodeRule(allowed=["strict", "global"]), LegacyCacheEntryNoticeCodeLengthRule(max_length=64), LegacyCacheEntryNoticeWeightRangeRule(min=1.0, max=3931.5), LegacyCacheEntryNoticeRequiredModelIdRule(message="legacy cache entry notice needs a value"), LegacyCacheEntryNoticeBudgetRangeRule(min=9.0, max=1605.3)],
    )


class LegacyCacheEntryNoticeStore(Protocol):
    """Keeps legacy cache entry notices by code."""

    def find(self, code: str) -> LegacyCacheEntryNotice | None: ...

    def save(self, item: LegacyCacheEntryNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCacheEntryNotice]: ...


@dataclass
class MemoryLegacyCacheEntryNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCacheEntryNotice]
    order: list[str]

    def find(self, code: str) -> LegacyCacheEntryNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCacheEntryNotice) -> None:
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

    def list(self) -> list[LegacyCacheEntryNotice]:
        out: list[LegacyCacheEntryNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_cache_entry_notice_store() -> LegacyCacheEntryNoticeStore:
    return MemoryLegacyCacheEntryNoticeStore(items={}, order=[])


@dataclass
class CachedLegacyCacheEntryNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCacheEntryNoticeStore
    entries: dict[str, LegacyCacheEntryNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCacheEntryNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCacheEntryNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCacheEntryNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCacheEntryNotice]:
        return self.inner.list()


def new_cached_legacy_cache_entry_notice_store(
    inner: MemoryLegacyCacheEntryNoticeStore,
    ttl: int,
    clock: Clock,
) -> LegacyCacheEntryNoticeStore:
    return CachedLegacyCacheEntryNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCacheEntryNoticeQuery:
    """Selects legacy cache entry notices. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCacheEntryNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCacheEntryNotice]) -> list[LegacyCacheEntryNotice]:
        matched: list[LegacyCacheEntryNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_cache_entry_notices(
    store: LegacyCacheEntryNoticeStore,
    query: LegacyCacheEntryNoticeQuery,
) -> list[LegacyCacheEntryNotice]:
    return query.apply(store.list())


class LegacyCacheEntryNoticeStep(Protocol):
    """One step of the legacy cache entry notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCacheEntryNotice, value: float) -> float: ...


@dataclass
class FlaggedLegacyCacheEntryNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyCacheEntryNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyCacheEntryNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyCacheEntryNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLegacyCacheEntryNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyCacheEntryNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLegacyCacheEntryNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyCacheEntryNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyCacheEntryNoticeBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: LegacyCacheEntryNotice, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class LegacyCacheEntryNoticeEngine:
    """Runs the legacy cache entry notice steps in order and keeps a trace of each."""

    steps: list[LegacyCacheEntryNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyCacheEntryNotice) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyCacheEntryNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_cache_entry_notice_engine(flags: Registry) -> LegacyCacheEntryNoticeEngine:
    return LegacyCacheEntryNoticeEngine(
        steps=[FlaggedLegacyCacheEntryNoticeAdjuster(flags=flags, flag="legacy-cache-entry-notice-manual", percent=5.9), TieredLegacyCacheEntryNoticeAdjuster(bounds=[3936.0, 6654.0, 7090.0, 8437.0], rates=[0.96, 0.9, 1.18, 1.07]), RoundingLegacyCacheEntryNoticeAdjuster(step=5.0), CapLegacyCacheEntryNoticeAdjuster(cap=2986.0), LegacyCacheEntryNoticeBudgetOffsetAdjuster(weight=1.36)],
        trace=[],
        floor=4.4,
        ceiling=75837.9,
    )


@dataclass
class LegacyCacheEntryNoticeReport:
    """Totals of legacy cache entry notices by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_legacy_cache_entry_notice_report(
    title: str,
    items: list[LegacyCacheEntryNotice],
    clock: Clock,
) -> LegacyCacheEntryNoticeReport:
    groups: dict[str, list[LegacyCacheEntryNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyCacheEntryNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return LegacyCacheEntryNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyCacheEntryNoticeCoordinator:
    """Moves legacy cache entry notices through their life cycle and keeps a journal of what it did."""

    store: LegacyCacheEntryNoticeStore
    validator: LegacyCacheEntryNoticeValidator
    clock: Clock
    journal: list[str]
    engine: LegacyCacheEntryNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cache entry notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyCacheEntryNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cache entry notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyCacheEntryNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cache entry notice {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_legacy_cache_entry_notice_coordinator(
    store: LegacyCacheEntryNoticeStore,
    clock: Clock,
    flags: Registry,
) -> LegacyCacheEntryNoticeCoordinator:
    return LegacyCacheEntryNoticeCoordinator(
        store=store,
        validator=default_legacy_cache_entry_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_cache_entry_notice_engine(flags),
    )


def legacy_cache_entry_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def legacy_cache_entry_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65421.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65421.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_cache_entry_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_cache_entry_notice(score: float) -> str:
    """Names the band a legacy cache entry notice score falls in."""
    if score < 6.2:
        return "high"
    if score < 93.4:
        return "low"
    if score < 93.7:
        return "elevated"
    return "medium"
