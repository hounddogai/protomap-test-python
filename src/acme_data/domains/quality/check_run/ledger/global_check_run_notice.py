"""Global check run notices: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.variance.check_run_variance import (
    CheckRunVariance,
    check_run_variance_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalCheckRunNoticeStatus(StrEnum):
    """Where a global check run notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalCheckRunNotice:
    """One global check run notice, with what the planners need to act on it."""

    code: str
    name: str
    external_ref: str
    attributes: dict[str, str]
    batch_size: int
    job_id: str
    label: str
    status: GlobalCheckRunNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCheckRunNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalCheckRunNoticeStatus) -> bool:
        match self.status:
            case GlobalCheckRunNoticeStatus.NEW:
                match next_:
                    case GlobalCheckRunNoticeStatus.QUEUED | GlobalCheckRunNoticeStatus.DONE:
                        return True
                return False
            case GlobalCheckRunNoticeStatus.QUEUED:
                return next_ == GlobalCheckRunNoticeStatus.RUNNING or next_ == GlobalCheckRunNoticeStatus.FAILED
            case GlobalCheckRunNoticeStatus.RUNNING:
                match next_:
                    case GlobalCheckRunNoticeStatus.DONE | GlobalCheckRunNoticeStatus.FAILED:
                        return True
                return False
            case GlobalCheckRunNoticeStatus.DONE:
                return next_ == GlobalCheckRunNoticeStatus.FAILED
        return False

    def move_to(self, next_: GlobalCheckRunNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global check run notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> GlobalCheckRunNotice:
        return GlobalCheckRunNotice(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            attributes=self.attributes,
            batch_size=self.batch_size,
            job_id=self.job_id,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_check_run_notice(code: str, name: str) -> GlobalCheckRunNotice:
    """Starts a global check run notice in status new."""
    return GlobalCheckRunNotice(
        code=code,
        name=name,
        external_ref="",
        attributes={},
        batch_size=0,
        job_id="",
        label="",
        status=GlobalCheckRunNoticeStatus.NEW,
    )


class GlobalCheckRunNoticeRule(Protocol):
    """A rule a global check run notice must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCheckRunNotice) -> list[str]: ...


@dataclass
class GlobalCheckRunNoticeJobIdLengthRule:
    max_length: int

    def check(self, item: GlobalCheckRunNotice) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCheckRunNoticeRequiredExternalRefRule:
    message: str

    def check(self, item: GlobalCheckRunNotice) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCheckRunNoticeRequiredCodeRule:
    message: str

    def check(self, item: GlobalCheckRunNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCheckRunNoticeValidator:
    """Runs every rule of a global check run notice."""

    rules: list[GlobalCheckRunNoticeRule]

    def validate(self, item: GlobalCheckRunNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalCheckRunNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCheckRunNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_check_run_notice_validator() -> GlobalCheckRunNoticeValidator:
    return GlobalCheckRunNoticeValidator(
        rules=[GlobalCheckRunNoticeJobIdLengthRule(max_length=1000), GlobalCheckRunNoticeRequiredExternalRefRule(message="global check run notice needs an entry"), GlobalCheckRunNoticeRequiredCodeRule(message="global check run notice needs an entry")],
    )


class GlobalCheckRunNoticeStore(Protocol):
    """Keeps global check run notices by code."""

    def find(self, code: str) -> GlobalCheckRunNotice | None: ...

    def save(self, item: GlobalCheckRunNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCheckRunNotice]: ...


@dataclass
class MemoryGlobalCheckRunNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCheckRunNotice]
    order: list[str]

    def find(self, code: str) -> GlobalCheckRunNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCheckRunNotice) -> None:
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

    def list(self) -> list[GlobalCheckRunNotice]:
        out: list[GlobalCheckRunNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_check_run_notice_store() -> GlobalCheckRunNoticeStore:
    return MemoryGlobalCheckRunNoticeStore(items={}, order=[])


@dataclass
class CachedGlobalCheckRunNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCheckRunNoticeStore
    entries: dict[str, GlobalCheckRunNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCheckRunNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCheckRunNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCheckRunNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCheckRunNotice]:
        return self.inner.list()


def new_cached_global_check_run_notice_store(
    inner: MemoryGlobalCheckRunNoticeStore,
    ttl: int,
    clock: Clock,
) -> GlobalCheckRunNoticeStore:
    return CachedGlobalCheckRunNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCheckRunNoticeQuery:
    """Selects global check run notices. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCheckRunNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCheckRunNotice]) -> list[GlobalCheckRunNotice]:
        matched: list[GlobalCheckRunNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_check_run_notices(
    store: GlobalCheckRunNoticeStore,
    query: GlobalCheckRunNoticeQuery,
) -> list[GlobalCheckRunNotice]:
    return query.apply(store.list())


class GlobalCheckRunNoticeAdjuster(Protocol):
    """One step of the global check run notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCheckRunNotice, value: float) -> float: ...


@dataclass
class CapGlobalCheckRunNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalCheckRunNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalCheckRunNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCheckRunNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalCheckRunNoticeBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: GlobalCheckRunNotice, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class NameGlobalCheckRunNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalCheckRunNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalCheckRunNoticeEngine:
    """Runs the global check run notice steps in order and keeps a trace of each."""

    steps: list[GlobalCheckRunNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalCheckRunNotice) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalCheckRunNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_check_run_notice_engine(flags: Registry) -> GlobalCheckRunNoticeEngine:
    return GlobalCheckRunNoticeEngine(
        steps=[CapGlobalCheckRunNoticeAdjuster(cap=3408.0), FlaggedGlobalCheckRunNoticeAdjuster(flags=flags, flag="global-check-run-notice-lenient", percent=0.1), GlobalCheckRunNoticeBatchSizeOffsetAdjuster(weight=1.17), NameGlobalCheckRunNoticeAdjuster(factors={"online": 1.36})],
        trace=[],
        floor=1.6,
        ceiling=77140.0,
    )


@dataclass
class GlobalCheckRunNoticeView:
    """How screens and exports show a global check run notice."""

    code: str
    name: str
    external_ref: str
    batch_size_text: str
    job_id_text: str
    label: str
    status_label: str


def to_global_check_run_notice_view(item: GlobalCheckRunNotice) -> GlobalCheckRunNoticeView:
    return GlobalCheckRunNoticeView(
        code=item.code,
        name=item.name,
        external_ref=item.external_ref,
        batch_size_text=str(item.batch_size),
        job_id_text=item.job_id,
        label=truncate(item.label, 64),
        status_label=f"{item.status}".upper(),
    )


def to_global_check_run_notice_views(items: list[GlobalCheckRunNotice]) -> list[GlobalCheckRunNoticeView]:
    views: list[GlobalCheckRunNoticeView] = []
    for item in items:
        views.append(to_global_check_run_notice_view(item))
    return views


def sum_global_check_run_notice_view(view: GlobalCheckRunNoticeView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_batch_size)


@dataclass
class GlobalCheckRunNoticeReport:
    """Totals of global check run notices by name."""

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


def build_global_check_run_notice_report(
    title: str,
    items: list[GlobalCheckRunNotice],
    clock: Clock,
) -> GlobalCheckRunNoticeReport:
    groups: dict[str, list[GlobalCheckRunNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalCheckRunNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return GlobalCheckRunNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalCheckRunNoticeCoordinator:
    """Moves global check run notices through their life cycle and keeps a journal of what it did."""

    store: GlobalCheckRunNoticeStore
    validator: GlobalCheckRunNoticeValidator
    clock: Clock
    journal: list[str]
    engine: GlobalCheckRunNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global check run notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalCheckRunNoticeStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global check run notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalCheckRunNoticeStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global check run notice {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_global_check_run_notice_coordinator(
    store: GlobalCheckRunNoticeStore,
    clock: Clock,
    flags: Registry,
) -> GlobalCheckRunNoticeCoordinator:
    return GlobalCheckRunNoticeCoordinator(
        store=store,
        validator=default_global_check_run_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_global_check_run_notice_engine(flags),
    )


def global_check_run_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_check_run_notice_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_global_check_run_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-check-run-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_check_run_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_check_run_variances_for_notice(items: list[CheckRunVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_global_check_run_notices_from_variance(items: list[CheckRunVariance]) -> list[GlobalCheckRunNotice]:
    out: list[GlobalCheckRunNotice] = []
    for item in items:
        derived = new_global_check_run_notice(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_global_check_run_notice(item: GlobalCheckRunNotice) -> float:
    return check_run_variance_weight(5, True)
