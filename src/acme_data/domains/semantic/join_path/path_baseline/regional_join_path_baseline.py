"""Regional join path baselines: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class RegionalJoinPathBaselineStatus(StrEnum):
    """Where a regional join path baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalJoinPathBaseline:
    """A regional join path baseline as the join path team keeps it."""

    code: str
    title: str
    margin: float
    row_count: int
    threshold: float
    drift: float
    owner_id: str
    column: str
    locale: str
    dataset_id: str
    contact_email: str
    status: RegionalJoinPathBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalJoinPathBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalJoinPathBaselineStatus) -> bool:
        match self.status:
            case RegionalJoinPathBaselineStatus.REQUESTED:
                return next_ == RegionalJoinPathBaselineStatus.GRANTED
            case RegionalJoinPathBaselineStatus.GRANTED:
                return next_ == RegionalJoinPathBaselineStatus.REVOKED or next_ == RegionalJoinPathBaselineStatus.EXPIRED
            case RegionalJoinPathBaselineStatus.REVOKED:
                match next_:
                    case RegionalJoinPathBaselineStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalJoinPathBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional join path baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(self.drift + self.threshold, 2)

    def copy(self) -> RegionalJoinPathBaseline:
        return RegionalJoinPathBaseline(
            code=self.code,
            title=self.title,
            margin=self.margin,
            row_count=self.row_count,
            threshold=self.threshold,
            drift=self.drift,
            owner_id=self.owner_id,
            column=self.column,
            locale=self.locale,
            dataset_id=self.dataset_id,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_join_path_baseline(code: str, title: str) -> RegionalJoinPathBaseline:
    """Starts a regional join path baseline in status requested."""
    return RegionalJoinPathBaseline(
        code=code,
        title=title,
        margin=0.0,
        row_count=0,
        threshold=0.0,
        drift=0.0,
        owner_id="",
        column="",
        locale="",
        dataset_id="",
        contact_email="",
        status=RegionalJoinPathBaselineStatus.REQUESTED,
    )


class RegionalJoinPathBaselineRule(Protocol):
    """A rule a regional join path baseline must pass. Check returns its problems, or none."""

    def check(self, item: RegionalJoinPathBaseline) -> list[str]: ...


@dataclass
class RegionalJoinPathBaselineDriftRangeRule:
    min: float
    max: float

    def check(self, item: RegionalJoinPathBaseline) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalJoinPathBaselineRequiredTitleRule:
    message: str

    def check(self, item: RegionalJoinPathBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalJoinPathBaselineRowCountRangeRule:
    min: int
    max: int

    def check(self, item: RegionalJoinPathBaseline) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class RegionalJoinPathBaselineCodePrefixRule:
    prefix: str

    def check(self, item: RegionalJoinPathBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalJoinPathBaselineValidator:
    """Runs every rule of a regional join path baseline."""

    rules: list[RegionalJoinPathBaselineRule]

    def validate(self, item: RegionalJoinPathBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalJoinPathBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalJoinPathBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_join_path_baseline_validator() -> RegionalJoinPathBaselineValidator:
    return RegionalJoinPathBaselineValidator(
        rules=[RegionalJoinPathBaselineDriftRangeRule(min=9.5, max=322.5), RegionalJoinPathBaselineRequiredTitleRule(message="regional join path baseline needs this field"), RegionalJoinPathBaselineRowCountRangeRule(min=64, max=86400), RegionalJoinPathBaselineCodePrefixRule(prefix="X")],
    )


class RegionalJoinPathBaselineStore(Protocol):
    """Keeps regional join path baselines by code."""

    def find(self, code: str) -> RegionalJoinPathBaseline | None: ...

    def save(self, item: RegionalJoinPathBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalJoinPathBaseline]: ...


@dataclass
class MemoryRegionalJoinPathBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalJoinPathBaseline]
    order: list[str]

    def find(self, code: str) -> RegionalJoinPathBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalJoinPathBaseline) -> None:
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

    def list(self) -> list[RegionalJoinPathBaseline]:
        out: list[RegionalJoinPathBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_join_path_baseline_store() -> RegionalJoinPathBaselineStore:
    return MemoryRegionalJoinPathBaselineStore(items={}, order=[])


@dataclass
class CachedRegionalJoinPathBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalJoinPathBaselineStore
    entries: dict[str, RegionalJoinPathBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalJoinPathBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalJoinPathBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalJoinPathBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalJoinPathBaseline]:
        return self.inner.list()


def new_cached_regional_join_path_baseline_store(
    inner: MemoryRegionalJoinPathBaselineStore,
    ttl: int,
    clock: Clock,
) -> RegionalJoinPathBaselineStore:
    return CachedRegionalJoinPathBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalJoinPathBaselineQuery:
    """Selects regional join path baselines. Empty fields match all."""

    locale: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalJoinPathBaseline) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalJoinPathBaseline]) -> list[RegionalJoinPathBaseline]:
        matched: list[RegionalJoinPathBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_join_path_baselines(
    store: RegionalJoinPathBaselineStore,
    query: RegionalJoinPathBaselineQuery,
) -> list[RegionalJoinPathBaseline]:
    return query.apply(store.list())


class RegionalJoinPathBaselineStep(Protocol):
    """One step of the regional join path baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalJoinPathBaseline, value: float) -> float: ...


@dataclass
class CapRegionalJoinPathBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalJoinPathBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalJoinPathBaselineMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: RegionalJoinPathBaseline, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class MinimumRegionalJoinPathBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalJoinPathBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleRegionalJoinPathBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalJoinPathBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRegionalJoinPathBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalJoinPathBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRegionalJoinPathBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalJoinPathBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalJoinPathBaselineEngine:
    """Runs the regional join path baseline steps in order and keeps a trace of each."""

    steps: list[RegionalJoinPathBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalJoinPathBaseline) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[RegionalJoinPathBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_join_path_baseline_engine(flags: Registry) -> RegionalJoinPathBaselineEngine:
    return RegionalJoinPathBaselineEngine(
        steps=[CapRegionalJoinPathBaselineAdjuster(cap=45843.0), RegionalJoinPathBaselineMarginOffsetAdjuster(weight=1.81), MinimumRegionalJoinPathBaselineAdjuster(minimum=11.8), LocaleRegionalJoinPathBaselineAdjuster(factors={"west": 0.87, "retail": 1.19}), PercentRegionalJoinPathBaselineAdjuster(percent=-4.1), FlaggedRegionalJoinPathBaselineAdjuster(flags=flags, flag="regional-join-path-baseline-weighted", percent=1.5)],
        trace=[],
        floor=3.0,
        ceiling=28511.8,
    )


@dataclass
class RegionalJoinPathBaselineView:
    """How screens and exports show a regional join path baseline."""

    code: str
    title: str
    margin: str
    row_count: str
    threshold: str
    drift: str
    owner_id: str
    column_text: str
    locale: str
    dataset_id: str
    contact_email_text: str
    status_label: str


def to_regional_join_path_baseline_view(item: RegionalJoinPathBaseline) -> RegionalJoinPathBaselineView:
    return RegionalJoinPathBaselineView(
        code=truncate(item.code, 40),
        title=item.title,
        margin=format(item.margin, ".2f"),
        row_count=str(item.row_count),
        threshold=format(item.threshold, ".2f"),
        drift=format(item.drift, ".2f"),
        owner_id=item.owner_id,
        column_text=item.column,
        locale=truncate(item.locale, 80),
        dataset_id=truncate(item.dataset_id, 80),
        contact_email_text=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_regional_join_path_baseline_views(
    items: list[RegionalJoinPathBaseline],
) -> list[RegionalJoinPathBaselineView]:
    views: list[RegionalJoinPathBaselineView] = []
    for item in items:
        views.append(to_regional_join_path_baseline_view(item))
    return views


def sum_regional_join_path_baseline_view(view: RegionalJoinPathBaselineView) -> float:
    parsed_margin = float(view.margin)
    parsed_row_count = int(view.row_count)
    parsed_threshold = float(view.threshold)
    return parsed_margin + float(parsed_row_count) + parsed_threshold


@dataclass
class RegionalJoinPathBaselineDesk:
    """Moves regional join path baselines through their life cycle and keeps a journal of what it did."""

    store: RegionalJoinPathBaselineStore
    validator: RegionalJoinPathBaselineValidator
    clock: Clock
    journal: list[str]
    engine: RegionalJoinPathBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional join path baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalJoinPathBaselineStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional join path baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalJoinPathBaselineStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional join path baseline {code} not found")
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


def new_regional_join_path_baseline_desk(
    store: RegionalJoinPathBaselineStore,
    clock: Clock,
    flags: Registry,
) -> RegionalJoinPathBaselineDesk:
    return RegionalJoinPathBaselineDesk(
        store=store,
        validator=default_regional_join_path_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_join_path_baseline_engine(flags),
    )


def regional_join_path_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_regional_join_path_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
