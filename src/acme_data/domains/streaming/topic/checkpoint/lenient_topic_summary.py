"""Lenient topic summaries: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientTopicSummaryStatus(StrEnum):
    """Where a lenient topic summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientTopicSummary:
    """A lenient topic summary as the topic team keeps it."""

    code: str
    label: str
    version: int
    phone: str
    freshness_hours: int
    batch_size: int
    status: LenientTopicSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTopicSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientTopicSummaryStatus) -> bool:
        match self.status:
            case LenientTopicSummaryStatus.REQUESTED:
                match next_:
                    case LenientTopicSummaryStatus.REVOKED:
                        return True
                return False
            case LenientTopicSummaryStatus.GRANTED:
                return next_ == LenientTopicSummaryStatus.EXPIRED
            case LenientTopicSummaryStatus.REVOKED:
                match next_:
                    case LenientTopicSummaryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientTopicSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient topic summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(float(self.batch_size) + float(self.version), 2)

    def copy(self) -> LenientTopicSummary:
        return LenientTopicSummary(
            code=self.code,
            label=self.label,
            version=self.version,
            phone=self.phone,
            freshness_hours=self.freshness_hours,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_topic_summary(code: str, label: str) -> LenientTopicSummary:
    """Starts a lenient topic summary in status requested."""
    return LenientTopicSummary(
        code=code,
        label=label,
        version=0,
        phone="",
        freshness_hours=0,
        batch_size=0,
        status=LenientTopicSummaryStatus.REQUESTED,
    )


class LenientTopicSummaryRule(Protocol):
    """A rule a lenient topic summary must pass. Check returns its problems, or none."""

    def check(self, item: LenientTopicSummary) -> list[str]: ...


@dataclass
class LenientTopicSummaryRequiredCodeRule:
    message: str

    def check(self, item: LenientTopicSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicSummaryAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: LenientTopicSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is out of range"]
        return []


@dataclass
class LenientTopicSummaryRequiredLabelRule:
    message: str

    def check(self, item: LenientTopicSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTopicSummaryCodePrefixRule:
    prefix: str

    def check(self, item: LenientTopicSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientTopicSummaryCodeLengthRule:
    max_length: int

    def check(self, item: LenientTopicSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTopicSummaryValidator:
    """Runs every rule of a lenient topic summary."""

    rules: list[LenientTopicSummaryRule]

    def validate(self, item: LenientTopicSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientTopicSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTopicSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_topic_summary_validator() -> LenientTopicSummaryValidator:
    return LenientTopicSummaryValidator(
        rules=[LenientTopicSummaryRequiredCodeRule(message="lenient topic summary needs this field"), LenientTopicSummaryAllowedPhoneRule(allowed=[]), LenientTopicSummaryRequiredLabelRule(message="lenient topic summary needs a value"), LenientTopicSummaryCodePrefixRule(prefix="ACM"), LenientTopicSummaryCodeLengthRule(max_length=120)],
    )


class LenientTopicSummaryStore(Protocol):
    """Keeps lenient topic summaries by code."""

    def find(self, code: str) -> LenientTopicSummary | None: ...

    def save(self, item: LenientTopicSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientTopicSummary]: ...


@dataclass
class MemoryLenientTopicSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientTopicSummary]
    order: list[str]

    def find(self, code: str) -> LenientTopicSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientTopicSummary) -> None:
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

    def list(self) -> list[LenientTopicSummary]:
        out: list[LenientTopicSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_topic_summary_store() -> LenientTopicSummaryStore:
    return MemoryLenientTopicSummaryStore(items={}, order=[])


@dataclass
class CachedLenientTopicSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientTopicSummaryStore
    entries: dict[str, LenientTopicSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientTopicSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientTopicSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientTopicSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientTopicSummary]:
        return self.inner.list()


def new_cached_lenient_topic_summary_store(
    inner: MemoryLenientTopicSummaryStore,
    ttl: int,
    clock: Clock,
) -> LenientTopicSummaryStore:
    return CachedLenientTopicSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientTopicSummaryQuery:
    """Selects lenient topic summaries. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientTopicSummary) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientTopicSummary]) -> list[LenientTopicSummary]:
        matched: list[LenientTopicSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_topic_summaries(
    store: LenientTopicSummaryStore,
    query: LenientTopicSummaryQuery,
) -> list[LenientTopicSummary]:
    return query.apply(store.list())


class LenientTopicSummaryStep(Protocol):
    """One step of the lenient topic summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientTopicSummary, value: float) -> float: ...


@dataclass
class FlaggedLenientTopicSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientTopicSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientTopicSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientTopicSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientTopicSummaryFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: LenientTopicSummary, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentLenientTopicSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientTopicSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientTopicSummaryEngine:
    """Runs the lenient topic summary steps in order and keeps a trace of each."""

    steps: list[LenientTopicSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientTopicSummary) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[LenientTopicSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_topic_summary_engine(flags: Registry) -> LenientTopicSummaryEngine:
    return LenientTopicSummaryEngine(
        steps=[FlaggedLenientTopicSummaryAdjuster(flags=flags, flag="lenient-topic-summary-strict", percent=2.4), MinimumLenientTopicSummaryAdjuster(minimum=47.0), LenientTopicSummaryFreshnessHoursOffsetAdjuster(weight=0.88), PercentLenientTopicSummaryAdjuster(percent=12.7)],
        trace=[],
        floor=2.9,
        ceiling=91354.4,
    )


@dataclass
class LenientTopicSummaryView:
    """How screens and exports show a lenient topic summary."""

    code_text: str
    label: str
    version: str
    phone_text: str
    freshness_hours_text: str
    batch_size: str
    status_label: str


def to_lenient_topic_summary_view(item: LenientTopicSummary) -> LenientTopicSummaryView:
    return LenientTopicSummaryView(
        code_text=item.code,
        label=item.label,
        version=str(item.version),
        phone_text=item.phone,
        freshness_hours_text=str(item.freshness_hours),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_topic_summary_views(items: list[LenientTopicSummary]) -> list[LenientTopicSummaryView]:
    views: list[LenientTopicSummaryView] = []
    for item in items:
        views.append(to_lenient_topic_summary_view(item))
    return views


def sum_lenient_topic_summary_view(view: LenientTopicSummaryView) -> float:
    parsed_version = int(view.version)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_version) + float(parsed_freshness_hours) + float(parsed_batch_size)


@dataclass
class LenientTopicSummaryReport:
    """Totals of lenient topic summaries by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_lenient_topic_summary_report(
    title: str,
    items: list[LenientTopicSummary],
    clock: Clock,
) -> LenientTopicSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LenientTopicSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientTopicSummaryCoordinator:
    """Moves lenient topic summaries through their life cycle and keeps a journal of what it did."""

    store: LenientTopicSummaryStore
    validator: LenientTopicSummaryValidator
    clock: Clock
    journal: list[str]
    engine: LenientTopicSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient topic summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientTopicSummaryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient topic summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientTopicSummaryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient topic summary {code} not found")
        result = self.engine.compute(item)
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


def new_lenient_topic_summary_coordinator(
    store: LenientTopicSummaryStore,
    clock: Clock,
    flags: Registry,
) -> LenientTopicSummaryCoordinator:
    return LenientTopicSummaryCoordinator(
        store=store,
        validator=default_lenient_topic_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_topic_summary_engine(flags),
    )


def normalize_lenient_topic_summary_code(code: str) -> str:
    """Puts a lenient topic summary code in its canonical LTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTS-"):
        return clean
    return f"LTS-{clean.replace(' ', '-')}"


def classify_lenient_topic_summary(score: float) -> str:
    """Names the band a lenient topic summary score falls in."""
    if score < 10.5:
        return "watch"
    if score < 35.3:
        return "elevated"
    return "high"


def probe_lenient_topic_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-topic-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_topic_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
