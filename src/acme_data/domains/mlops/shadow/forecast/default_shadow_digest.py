"""Default shadow digests: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultShadowDigestStatus(StrEnum):
    """Where a default shadow digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultShadowDigest:
    """The record of a default shadow digest and its current status."""

    code: str
    title: str
    ceiling: float
    approved: bool
    window_days: int
    threshold: float
    name: str
    status: DefaultShadowDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultShadowDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultShadowDigestStatus) -> bool:
        match self.status:
            case DefaultShadowDigestStatus.PROPOSED:
                return next_ == DefaultShadowDigestStatus.APPROVED or next_ == DefaultShadowDigestStatus.WITHDRAWN
            case DefaultShadowDigestStatus.APPROVED:
                match next_:
                    case DefaultShadowDigestStatus.REJECTED | DefaultShadowDigestStatus.WITHDRAWN:
                        return True
                return False
            case DefaultShadowDigestStatus.REJECTED:
                return next_ == DefaultShadowDigestStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultShadowDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default shadow digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default shadow digest'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.ceiling + self.threshold, 2)

    def copy(self) -> DefaultShadowDigest:
        return DefaultShadowDigest(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            approved=self.approved,
            window_days=self.window_days,
            threshold=self.threshold,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_shadow_digest(code: str, title: str) -> DefaultShadowDigest:
    """Starts a default shadow digest in status proposed."""
    return DefaultShadowDigest(
        code=code,
        title=title,
        ceiling=0.0,
        approved=False,
        window_days=0,
        threshold=0.0,
        name="",
        status=DefaultShadowDigestStatus.PROPOSED,
    )


class DefaultShadowDigestRule(Protocol):
    """A rule a default shadow digest must pass. Check returns its problems, or none."""

    def check(self, item: DefaultShadowDigest) -> list[str]: ...


@dataclass
class DefaultShadowDigestRequiredCodeRule:
    message: str

    def check(self, item: DefaultShadowDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultShadowDigestTitleLengthRule:
    max_length: int

    def check(self, item: DefaultShadowDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultShadowDigestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DefaultShadowDigest) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class DefaultShadowDigestValidator:
    """Runs every rule of a default shadow digest."""

    rules: list[DefaultShadowDigestRule]

    def validate(self, item: DefaultShadowDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultShadowDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultShadowDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_shadow_digest_validator() -> DefaultShadowDigestValidator:
    return DefaultShadowDigestValidator(
        rules=[DefaultShadowDigestRequiredCodeRule(message="default shadow digest needs this field"), DefaultShadowDigestTitleLengthRule(max_length=64), DefaultShadowDigestThresholdRangeRule(min=8.6, max=1245.1)],
    )


class DefaultShadowDigestStore(Protocol):
    """Keeps default shadow digests by code."""

    def find(self, code: str) -> DefaultShadowDigest | None: ...

    def save(self, item: DefaultShadowDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultShadowDigest]: ...


@dataclass
class MemoryDefaultShadowDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultShadowDigest]
    order: list[str]

    def find(self, code: str) -> DefaultShadowDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultShadowDigest) -> None:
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

    def list(self) -> list[DefaultShadowDigest]:
        out: list[DefaultShadowDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_shadow_digest_store() -> DefaultShadowDigestStore:
    return MemoryDefaultShadowDigestStore(items={}, order=[])


@dataclass
class CachedDefaultShadowDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultShadowDigestStore
    entries: dict[str, DefaultShadowDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultShadowDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultShadowDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultShadowDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultShadowDigest]:
        return self.inner.list()


def new_cached_default_shadow_digest_store(
    inner: MemoryDefaultShadowDigestStore,
    ttl: int,
    clock: Clock,
) -> DefaultShadowDigestStore:
    return CachedDefaultShadowDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultShadowDigestQuery:
    """Selects default shadow digests. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultShadowDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultShadowDigest]) -> list[DefaultShadowDigest]:
        matched: list[DefaultShadowDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_shadow_digests(
    store: DefaultShadowDigestStore,
    query: DefaultShadowDigestQuery,
) -> list[DefaultShadowDigest]:
    return query.apply(store.list())


class DefaultShadowDigestFactor(Protocol):
    """One step of the default shadow digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultShadowDigest, value: float) -> float: ...


@dataclass
class DefaultShadowDigestThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: DefaultShadowDigest, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class PercentDefaultShadowDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultShadowDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultShadowDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultShadowDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDefaultShadowDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultShadowDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultShadowDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultShadowDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleDefaultShadowDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultShadowDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultShadowDigestEngine:
    """Runs the default shadow digest steps in order and keeps a trace of each."""

    steps: list[DefaultShadowDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultShadowDigest) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[DefaultShadowDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_shadow_digest_engine(flags: Registry) -> DefaultShadowDigestEngine:
    return DefaultShadowDigestEngine(
        steps=[DefaultShadowDigestThresholdOffsetAdjuster(weight=1.38), PercentDefaultShadowDigestAdjuster(percent=-9.5), MinimumDefaultShadowDigestAdjuster(minimum=28.6), FlaggedDefaultShadowDigestAdjuster(flags=flags, flag="default-shadow-digest-pending", percent=-7.8), RoundingDefaultShadowDigestAdjuster(step=5.0), TitleDefaultShadowDigestAdjuster(factors={"south": 1.04, "online": 1.28, "retail": 0.73})],
        trace=[],
        floor=3.1,
        ceiling=76147.4,
    )


@dataclass
class DefaultShadowDigestReport:
    """Totals of default shadow digests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_default_shadow_digest_report(
    title: str,
    items: list[DefaultShadowDigest],
    clock: Clock,
) -> DefaultShadowDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return DefaultShadowDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultShadowDigestWorkflow:
    """Moves default shadow digests through their life cycle and keeps a journal of what it did."""

    store: DefaultShadowDigestStore
    validator: DefaultShadowDigestValidator
    clock: Clock
    journal: list[str]
    engine: DefaultShadowDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default shadow digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultShadowDigestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default shadow digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultShadowDigestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default shadow digest {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_default_shadow_digest_workflow(
    store: DefaultShadowDigestStore,
    clock: Clock,
    flags: Registry,
) -> DefaultShadowDigestWorkflow:
    return DefaultShadowDigestWorkflow(
        store=store,
        validator=default_default_shadow_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_default_shadow_digest_engine(flags),
    )


def normalize_default_shadow_digest_code(code: str) -> str:
    """Puts a default shadow digest code in its canonical DSD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSD-"):
        return clean
    return f"DSD-{clean.replace(' ', '-')}"


def default_shadow_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def default_shadow_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
