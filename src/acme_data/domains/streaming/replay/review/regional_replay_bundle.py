"""Regional replay bundles: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalReplayBundleStatus(StrEnum):
    """Where a regional replay bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalReplayBundle:
    """A regional replay bundle as the replay team keeps it."""

    code: str
    title: str
    partition: str
    amount: float
    column: str
    locale: str
    checksum: str
    window_days: int
    archived: bool
    status: RegionalReplayBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalReplayBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalReplayBundleStatus) -> bool:
        match self.status:
            case RegionalReplayBundleStatus.REQUESTED:
                return next_ == RegionalReplayBundleStatus.GRANTED or next_ == RegionalReplayBundleStatus.REVOKED
            case RegionalReplayBundleStatus.GRANTED:
                match next_:
                    case RegionalReplayBundleStatus.EXPIRED:
                        return True
                return False
            case RegionalReplayBundleStatus.REVOKED:
                match next_:
                    case RegionalReplayBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalReplayBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional replay bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_volume(self) -> float:
        return round(self.amount * float(self.window_days), 2)

    def copy(self) -> RegionalReplayBundle:
        return RegionalReplayBundle(
            code=self.code,
            title=self.title,
            partition=self.partition,
            amount=self.amount,
            column=self.column,
            locale=self.locale,
            checksum=self.checksum,
            window_days=self.window_days,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_replay_bundle(code: str, title: str) -> RegionalReplayBundle:
    """Starts a regional replay bundle in status requested."""
    return RegionalReplayBundle(
        code=code,
        title=title,
        partition="",
        amount=0.0,
        column="",
        locale="",
        checksum="",
        window_days=0,
        archived=False,
        status=RegionalReplayBundleStatus.REQUESTED,
    )


class RegionalReplayBundleRule(Protocol):
    """A rule a regional replay bundle must pass. Check returns its problems, or none."""

    def check(self, item: RegionalReplayBundle) -> list[str]: ...


@dataclass
class RegionalReplayBundleRequiredPartitionRule:
    message: str

    def check(self, item: RegionalReplayBundle) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalReplayBundleArchivedGuardRule:
    limit: float

    def check(self, item: RegionalReplayBundle) -> list[str]:
        if item.archived and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while archived"]
        return []


@dataclass
class RegionalReplayBundleCodeLengthRule:
    max_length: int

    def check(self, item: RegionalReplayBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayBundleAmountRangeRule:
    min: float
    max: float

    def check(self, item: RegionalReplayBundle) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalReplayBundleColumnLengthRule:
    max_length: int

    def check(self, item: RegionalReplayBundle) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayBundleCodePrefixRule:
    prefix: str

    def check(self, item: RegionalReplayBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalReplayBundleValidator:
    """Runs every rule of a regional replay bundle."""

    rules: list[RegionalReplayBundleRule]

    def validate(self, item: RegionalReplayBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalReplayBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalReplayBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_replay_bundle_validator() -> RegionalReplayBundleValidator:
    return RegionalReplayBundleValidator(
        rules=[RegionalReplayBundleRequiredPartitionRule(message="regional replay bundle needs an entry"), RegionalReplayBundleArchivedGuardRule(limit=9.1), RegionalReplayBundleCodeLengthRule(max_length=255), RegionalReplayBundleAmountRangeRule(min=1.1, max=2326.5), RegionalReplayBundleColumnLengthRule(max_length=255), RegionalReplayBundleCodePrefixRule(prefix="Q")],
    )


class RegionalReplayBundleStore(Protocol):
    """Keeps regional replay bundles by code."""

    def find(self, code: str) -> RegionalReplayBundle | None: ...

    def save(self, item: RegionalReplayBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalReplayBundle]: ...


@dataclass
class MemoryRegionalReplayBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalReplayBundle]
    order: list[str]

    def find(self, code: str) -> RegionalReplayBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalReplayBundle) -> None:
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

    def list(self) -> list[RegionalReplayBundle]:
        out: list[RegionalReplayBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_replay_bundle_store() -> RegionalReplayBundleStore:
    return MemoryRegionalReplayBundleStore(items={}, order=[])


@dataclass
class CachedRegionalReplayBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalReplayBundleStore
    entries: dict[str, RegionalReplayBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalReplayBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalReplayBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalReplayBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalReplayBundle]:
        return self.inner.list()


def new_cached_regional_replay_bundle_store(
    inner: MemoryRegionalReplayBundleStore,
    ttl: int,
    clock: Clock,
) -> RegionalReplayBundleStore:
    return CachedRegionalReplayBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalReplayBundleQuery:
    """Selects regional replay bundles. Empty fields match all."""

    locale: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalReplayBundle) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalReplayBundle]) -> list[RegionalReplayBundle]:
        matched: list[RegionalReplayBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_replay_bundles(
    store: RegionalReplayBundleStore,
    query: RegionalReplayBundleQuery,
) -> list[RegionalReplayBundle]:
    return query.apply(store.list())


class RegionalReplayBundleFactor(Protocol):
    """One step of the regional replay bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalReplayBundle, value: float) -> float: ...


@dataclass
class PercentRegionalReplayBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalReplayBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleRegionalReplayBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalReplayBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRegionalReplayBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalReplayBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalReplayBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalReplayBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRegionalReplayBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalReplayBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalReplayBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalReplayBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalReplayBundleEngine:
    """Runs the regional replay bundle steps in order and keeps a trace of each."""

    steps: list[RegionalReplayBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalReplayBundle) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[RegionalReplayBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_replay_bundle_engine(flags: Registry) -> RegionalReplayBundleEngine:
    return RegionalReplayBundleEngine(
        steps=[PercentRegionalReplayBundleAdjuster(percent=22.0), LocaleRegionalReplayBundleAdjuster(factors={"west": 1.15, "retail": 1.35, "south": 1.3}), RoundingRegionalReplayBundleAdjuster(step=5.0), MinimumRegionalReplayBundleAdjuster(minimum=25.8), FlaggedRegionalReplayBundleAdjuster(flags=flags, flag="regional-replay-bundle-scheduled", percent=4.4), CapRegionalReplayBundleAdjuster(cap=16689.0)],
        trace=[],
        floor=1.6,
        ceiling=17925.6,
    )


@dataclass
class RegionalReplayBundleView:
    """How screens and exports show a regional replay bundle."""

    code: str
    title_text: str
    partition: str
    amount_text: str
    column: str
    locale: str
    checksum: str
    window_days: str
    archived: str
    status_label: str


def to_regional_replay_bundle_view(item: RegionalReplayBundle) -> RegionalReplayBundleView:
    return RegionalReplayBundleView(
        code=truncate(item.code, 40),
        title_text=truncate(item.title, 120),
        partition=item.partition,
        amount_text=format(item.amount, ".2f"),
        column=item.column,
        locale=item.locale,
        checksum=item.checksum,
        window_days=str(item.window_days),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_replay_bundle_views(items: list[RegionalReplayBundle]) -> list[RegionalReplayBundleView]:
    views: list[RegionalReplayBundleView] = []
    for item in items:
        views.append(to_regional_replay_bundle_view(item))
    return views


def sum_regional_replay_bundle_view(view: RegionalReplayBundleView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_window_days = int(view.window_days)
    return parsed_amount + float(parsed_window_days)


@dataclass
class RegionalReplayBundleReport:
    """Totals of regional replay bundles by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_regional_replay_bundle_report(
    title: str,
    items: list[RegionalReplayBundle],
    clock: Clock,
) -> RegionalReplayBundleReport:
    groups: dict[str, list[RegionalReplayBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalReplayBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return RegionalReplayBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalReplayBundleWorkflow:
    """Moves regional replay bundles through their life cycle and keeps a journal of what it did."""

    store: RegionalReplayBundleStore
    validator: RegionalReplayBundleValidator
    clock: Clock
    journal: list[str]
    engine: RegionalReplayBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional replay bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalReplayBundleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional replay bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalReplayBundleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional replay bundle {code} not found")
        result = self.engine.compute(item)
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


def new_regional_replay_bundle_workflow(
    store: RegionalReplayBundleStore,
    clock: Clock,
    flags: Registry,
) -> RegionalReplayBundleWorkflow:
    return RegionalReplayBundleWorkflow(
        store=store,
        validator=default_regional_replay_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_replay_bundle_engine(flags),
    )


def regional_replay_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_replay_bundle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_regional_replay_bundle_code(code: str) -> str:
    """Puts a regional replay bundle code in its canonical RRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RRB-"):
        return clean
    return f"RRB-{clean.replace(' ', '-')}"
