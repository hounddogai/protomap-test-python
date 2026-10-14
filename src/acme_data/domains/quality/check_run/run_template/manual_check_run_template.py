"""Manual check run templates: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.allocation.capped_rule_set_profile import capped_rule_set_profile_bucket
from acme_data.domains.quality.rule_set.allocation.rule_set_rollup import RuleSetRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualCheckRunTemplateStatus(StrEnum):
    """Where a manual check run template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualCheckRunTemplate:
    """One manual check run template, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    archived: bool
    amount: float
    ratio: float
    country: str
    partition: str
    retries: int
    sequence: int
    description: str
    status: ManualCheckRunTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCheckRunTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualCheckRunTemplateStatus) -> bool:
        match self.status:
            case ManualCheckRunTemplateStatus.REQUESTED:
                match next_:
                    case ManualCheckRunTemplateStatus.GRANTED | ManualCheckRunTemplateStatus.EXPIRED:
                        return True
                return False
            case ManualCheckRunTemplateStatus.GRANTED:
                return next_ == ManualCheckRunTemplateStatus.REVOKED
            case ManualCheckRunTemplateStatus.REVOKED:
                return next_ == ManualCheckRunTemplateStatus.EXPIRED
        return False

    def move_to(self, next_: ManualCheckRunTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual check run template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_total(self) -> float:
        return round(self.amount + self.ratio, 2)

    def copy(self) -> ManualCheckRunTemplate:
        return ManualCheckRunTemplate(
            code=self.code,
            name=self.name,
            locale=self.locale,
            archived=self.archived,
            amount=self.amount,
            ratio=self.ratio,
            country=self.country,
            partition=self.partition,
            retries=self.retries,
            sequence=self.sequence,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_check_run_template(code: str, name: str) -> ManualCheckRunTemplate:
    """Starts a manual check run template in status requested."""
    return ManualCheckRunTemplate(
        code=code,
        name=name,
        locale="",
        archived=False,
        amount=0.0,
        ratio=0.0,
        country="",
        partition="",
        retries=0,
        sequence=0,
        description="",
        status=ManualCheckRunTemplateStatus.REQUESTED,
    )


class ManualCheckRunTemplateRule(Protocol):
    """A rule a manual check run template must pass. Check returns its problems, or none."""

    def check(self, item: ManualCheckRunTemplate) -> list[str]: ...


@dataclass
class ManualCheckRunTemplateRequiredLocaleRule:
    message: str

    def check(self, item: ManualCheckRunTemplate) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCheckRunTemplateAmountRangeRule:
    min: float
    max: float

    def check(self, item: ManualCheckRunTemplate) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualCheckRunTemplateRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ManualCheckRunTemplate) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ManualCheckRunTemplateCodePrefixRule:
    prefix: str

    def check(self, item: ManualCheckRunTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualCheckRunTemplateValidator:
    """Runs every rule of a manual check run template."""

    rules: list[ManualCheckRunTemplateRule]

    def validate(self, item: ManualCheckRunTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualCheckRunTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCheckRunTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_check_run_template_validator() -> ManualCheckRunTemplateValidator:
    return ManualCheckRunTemplateValidator(
        rules=[ManualCheckRunTemplateRequiredLocaleRule(message="manual check run template needs an entry"), ManualCheckRunTemplateAmountRangeRule(min=5.1, max=4894.9), ManualCheckRunTemplateRetriesRangeRule(min=3600, max=3600), ManualCheckRunTemplateCodePrefixRule(prefix="REF")],
    )


class ManualCheckRunTemplateStore(Protocol):
    """Keeps manual check run templates by code."""

    def find(self, code: str) -> ManualCheckRunTemplate | None: ...

    def save(self, item: ManualCheckRunTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCheckRunTemplate]: ...


@dataclass
class MemoryManualCheckRunTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCheckRunTemplate]
    order: list[str]

    def find(self, code: str) -> ManualCheckRunTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCheckRunTemplate) -> None:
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

    def list(self) -> list[ManualCheckRunTemplate]:
        out: list[ManualCheckRunTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_check_run_template_store() -> ManualCheckRunTemplateStore:
    return MemoryManualCheckRunTemplateStore(items={}, order=[])


@dataclass
class CachedManualCheckRunTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCheckRunTemplateStore
    entries: dict[str, ManualCheckRunTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCheckRunTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCheckRunTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCheckRunTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCheckRunTemplate]:
        return self.inner.list()


def new_cached_manual_check_run_template_store(
    inner: MemoryManualCheckRunTemplateStore,
    ttl: int,
    clock: Clock,
) -> ManualCheckRunTemplateStore:
    return CachedManualCheckRunTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCheckRunTemplateQuery:
    """Selects manual check run templates. Empty fields match all."""

    locale: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCheckRunTemplate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCheckRunTemplate]) -> list[ManualCheckRunTemplate]:
        matched: list[ManualCheckRunTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_check_run_templates(
    store: ManualCheckRunTemplateStore,
    query: ManualCheckRunTemplateQuery,
) -> list[ManualCheckRunTemplate]:
    return query.apply(store.list())


class ManualCheckRunTemplateStep(Protocol):
    """One step of the manual check run template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCheckRunTemplate, value: float) -> float: ...


@dataclass
class CapManualCheckRunTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualCheckRunTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredManualCheckRunTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualCheckRunTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualCheckRunTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualCheckRunTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualCheckRunTemplateEngine:
    """Runs the manual check run template steps in order and keeps a trace of each."""

    steps: list[ManualCheckRunTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualCheckRunTemplate) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ManualCheckRunTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_check_run_template_engine(flags: Registry) -> ManualCheckRunTemplateEngine:
    return ManualCheckRunTemplateEngine(
        steps=[CapManualCheckRunTemplateAdjuster(cap=48212.0), TieredManualCheckRunTemplateAdjuster(bounds=[23.0, 4569.0, 7237.0], rates=[0.86, 1.14, 0.9]), FlaggedManualCheckRunTemplateAdjuster(flags=flags, flag="manual-check-run-template-primary", percent=-2.1)],
        trace=[],
        floor=4.7,
        ceiling=46347.2,
    )


@dataclass
class ManualCheckRunTemplateView:
    """How screens and exports show a manual check run template."""

    code: str
    name: str
    locale_text: str
    archived: str
    amount: str
    ratio: str
    country_text: str
    partition_text: str
    retries: str
    sequence: str
    description_text: str
    status_label: str


def to_manual_check_run_template_view(item: ManualCheckRunTemplate) -> ManualCheckRunTemplateView:
    return ManualCheckRunTemplateView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 40),
        locale_text=truncate(item.locale, 120),
        archived=f"{item.archived}",
        amount=format(item.amount, ".2f"),
        ratio=format(item.ratio, ".2f"),
        country_text=item.country,
        partition_text=item.partition,
        retries=str(item.retries),
        sequence=str(item.sequence),
        description_text=truncate(item.description, 80),
        status_label=f"{item.status}".upper(),
    )


def to_manual_check_run_template_views(items: list[ManualCheckRunTemplate]) -> list[ManualCheckRunTemplateView]:
    views: list[ManualCheckRunTemplateView] = []
    for item in items:
        views.append(to_manual_check_run_template_view(item))
    return views


def sum_manual_check_run_template_view(view: ManualCheckRunTemplateView) -> float:
    parsed_amount = float(view.amount)
    parsed_ratio = float(view.ratio)
    parsed_retries = int(view.retries)
    return parsed_amount + parsed_ratio + float(parsed_retries)


@dataclass
class ManualCheckRunTemplateReport:
    """Totals of manual check run templates by locale."""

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


def build_manual_check_run_template_report(
    title: str,
    items: list[ManualCheckRunTemplate],
    clock: Clock,
) -> ManualCheckRunTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualCheckRunTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_check_run_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def merge_manual_check_run_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_check_run_template_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_rule_set_rollups_for_template(items: list[RuleSetRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_manual_check_run_templates_from_rollup(items: list[RuleSetRollup]) -> list[ManualCheckRunTemplate]:
    out: list[ManualCheckRunTemplate] = []
    for item in items:
        derived = new_manual_check_run_template(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_manual_check_run_template(item: ManualCheckRunTemplate) -> str:
    return capped_rule_set_profile_bucket(item.effective_total())
