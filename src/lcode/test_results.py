"""Test runs, read: which tests failed, where, and why, from the output of pytest, unittest, cargo, go, jest and
vitest. The `run_tests` tool gives the model this short list instead of the whole log (#203)."""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_FAILURES = 30  # failures listed; the rest are counted
MAX_MESSAGE = 300  # characters of one failure's message
OUTPUT_TAIL = 4000  # characters of the output the model gets when lcode can't read the failures from it


@dataclass
class Failure:
    test: str
    location: str = ""  # file:line, when the output says
    message: str = ""


def short(text: str, limit: int = MAX_MESSAGE) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ----------------------------------------------------------------------------- pytest

PYTEST_SUMMARY = re.compile(r"^=*\s*((?:\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed|warnings?|deselected)"
                            r"(?:, )?)+) in [\d.]+s", re.M)  # fmt: skip
PYTEST_SHORT = re.compile(r"^(FAILED|ERROR) (\S+\.py(?:::\S+)?)(?: - (.*))?$", re.M)  # unittest: "FAILED (…"
PYTEST_SECTION = re.compile(r"^_{3,} (.+?) _{3,}$", re.M)
PYTEST_LOCATION = re.compile(r"^([^\s:]+\.py):(\d+): (\w+)", re.M)


def pytest(output: str) -> tuple[str, list[Failure]]:
    summary = PYTEST_SUMMARY.findall(output)
    sections = {}  # a failure's report, by the name in its header
    heads = list(PYTEST_SECTION.finditer(output))
    for i, head in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(output)
        sections[head.group(1).strip()] = output[head.end() : end]
    failures = []
    for kind, test, message in PYTEST_SHORT.findall(output):
        path = test.split("::")[0]
        name = test.split("::")[-1]
        report = sections.get(name) or sections.get(test.split("::", 1)[-1].replace("::", ".")) or ""
        if kind == "ERROR":
            report = report or next((v for k, v in sections.items() if path in k), "")
        places = PYTEST_LOCATION.findall(report)
        own = [p for p in places if p[0] == path or p[0].endswith("/" + path)]
        place = (own or places or [None])[-1]
        failures.append(Failure(test, f"{place[0]}:{place[1]}" if place else "", short(message)))
    return (summary[-1] if summary else ""), failures


# ----------------------------------------------------------------------------- unittest

UNITTEST_HEAD = re.compile(r"^(FAIL|ERROR): (\S+) \(([^)]+)\)", re.M)
UNITTEST_RULE = re.compile(r"^(?:=|-){20,}$", re.M)
UNITTEST_FILE = re.compile(r'File "([^"]+)", line (\d+)')
UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in [\d.]+s\s*\n\s*\n(OK|FAILED)(?: \(([^)]*)\))?", re.M)


def unittest(output: str) -> tuple[str, list[Failure]]:
    failures = []
    for head in UNITTEST_HEAD.finditer(output):
        rest = output[head.end() :]
        rules = list(UNITTEST_RULE.finditer(rest))
        body = rest[rules[0].end() : rules[1].start()] if len(rules) > 1 else rest[rules[0].end() :] if rules else ""
        files = UNITTEST_FILE.findall(body)
        lines = [line for line in body.strip().splitlines() if line.strip()]
        method, where = head.group(2), head.group(3)  # Python 3.11+: "module.Class.method"; 3.10: "module.Class"
        test = where if where.endswith("." + method) else f"{where}.{method}"
        place = f"{files[-1][0]}:{files[-1][1]}" if files else ""
        failures.append(Failure(test, place, short(lines[-1]) if lines else ""))
    ran = UNITTEST_RAN.search(output)
    summary = f"{ran.group(1)} ran, {ran.group(3) or ran.group(2)}" if ran else ""
    return summary, failures


# ----------------------------------------------------------------------------- cargo

CARGO_STDOUT = re.compile(r"^---- (\S+) stdout ----$", re.M)
CARGO_PANIC = re.compile(r"panicked at (?:'(.*?)', )?([^\s:]+:\d+)(?::\d+)?:?")
CARGO_RESULT = re.compile(r"^test result: (?:FAILED|ok)\. (.*?)(?:; finished|$)", re.M)


def cargo(output: str) -> tuple[str, list[Failure]]:
    failures = []
    heads = list(CARGO_STDOUT.finditer(output))
    for i, head in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(output)
        body = output[head.end() : end].split("\n\nfailures:")[0]
        panic = CARGO_PANIC.search(body)
        message = panic.group(1) if panic and panic.group(1) else ""
        if panic and not message:
            after = body[panic.end() :].strip().splitlines()
            message = " ".join(line.strip() for line in after[:3] if not line.startswith("note:"))
        failures.append(Failure(head.group(1), panic.group(2) if panic else "", short(message)))
    results = CARGO_RESULT.findall(output)
    return (results[-1].strip() if results else ""), failures


# ----------------------------------------------------------------------------- go

GO_FAIL = re.compile(r"^\s*--- FAIL: (\S+) \([\d.]+s\)\n((?:(?: {4,}|\t).*\n?)*)", re.M)
GO_PLACE = re.compile(r"^\s+([\w./-]+\.go):(\d+): (.*)$", re.M)


def go(output: str) -> tuple[str, list[Failure]]:
    failures = []
    for match in GO_FAIL.finditer(output):
        places = GO_PLACE.findall(match.group(2))
        if places:
            where = f"{places[0][0]}:{places[0][1]}"
            message = "; ".join(p[2] for p in places)
        else:
            where, message = "", match.group(2)
        failures.append(Failure(match.group(1), where, short(message)))
    passed = len(re.findall(r"^ok\s+\S+", output, re.M))
    failed = len(re.findall(r"^FAIL\s+\S+\s+[\d.]+s", output, re.M))
    summary = f"{failed} package(s) failed, {passed} passed" if failed or passed else ""
    return summary, failures


# ----------------------------------------------------------------------------- jest and vitest

JEST_HEAD = re.compile(r"^\s*● (.+)$", re.M)
JEST_AT = re.compile(r"\(([^()\s]+?):(\d+):\d+\)|❯ ([^\s:]+):(\d+):\d+")
JEST_TOTAL = re.compile(r"^Tests:\s+(.+)$", re.M)
VITEST_HEAD = re.compile(r"^\s*FAIL\s+(\S+ > .+)$", re.M)
VITEST_TOTAL = re.compile(r"^\s*Tests\s+(.+?)\s*$", re.M)


def jest(output: str) -> tuple[str, list[Failure]]:
    heads = [h for h in JEST_HEAD.finditer(output) if "Console" not in h.group(1)]
    vitest = not heads
    if vitest:
        heads = list(VITEST_HEAD.finditer(output))
    failures = []
    for i, head in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(output)
        body = output[head.end() : end]
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        message = next((line for line in lines if not line.startswith(("at ", "❯", ">", "|")) and line[0] != "-"), "")
        at = JEST_AT.search(body)
        where = f"{at.group(1)}:{at.group(2)}" if at and at.group(1) else f"{at.group(3)}:{at.group(4)}" if at else ""
        failures.append(Failure(head.group(1).strip(), where, short(message)))
    total = (VITEST_TOTAL if vitest else JEST_TOTAL).findall(output)
    return (total[-1].strip() if total else ""), failures


# ----------------------------------------------------------------------------- all of them


def read(output: str) -> tuple[str, list[Failure]]:
    """The summary line and the failures, from whichever runner wrote the output."""
    for runner in (pytest, unittest, cargo, go, jest):
        summary, failures = runner(output)
        if failures:
            return summary, failures
    for runner in (pytest, unittest, cargo, go, jest):
        summary, _ = runner(output)
        if summary:
            return summary, []
    return "", []


def report(command: str, output: str, code: int | None) -> str:
    """What the model gets back: passed, or the failures as a list, or the end of the output."""
    summary, failures = read(output)
    counts = f": {summary}" if summary else ""
    if code == 0:
        return f"Passed{counts} (`{command}`)."
    status = f"exit code {code}" if code is not None else "no exit code: it was stopped"
    if not failures:
        tail = output if len(output) <= OUTPUT_TAIL else "…" + output[-OUTPUT_TAIL:]
        return (
            f"Failed ({status}){counts} (`{command}`). lcode couldn't read which tests failed, so here is the end "
            f"of the output:\n\n{tail.strip()}"
        )
    lines = [f"Failed{counts} (`{command}`, {status}). {len(failures)} failing:"]
    for failure in failures[:MAX_FAILURES]:
        where = f" ({failure.location})" if failure.location and failure.location not in failure.test else ""
        lines.append(f"- {failure.test}{where}" + (f": {failure.message}" if failure.message else ""))
    if len(failures) > MAX_FAILURES:
        lines.append(f"…and {len(failures) - MAX_FAILURES} more. Run fewer tests (`tests`) to see them.")
    return "\n".join(lines)


def narrowed(command: str, tests: str) -> str:
    """The check command, run on these tests only: test files, ids or names, as the runner takes them. Raises
    ValueError for a runner lcode can't narrow."""
    import shlex

    try:
        words = shlex.split(tests)
    except ValueError as e:
        raise ValueError(f"`tests` isn't valid: {e}") from None
    if not words:
        return command
    picked = " ".join(shlex.quote(w) for w in words)
    if "pytest" in command or re.search(r"\bcargo test\b", command):
        return f"{command} {picked}"
    unittest_run = re.match(r"^(.*?-m unittest)\b", command)
    if unittest_run:  # `discover -s tests` takes no test names; the names alone run just those
        return f"{unittest_run.group(1)} {picked}"
    if re.search(r"\bgo test\b", command):
        return f"{command} -run {shlex.quote('|'.join(words))}"
    if re.match(r"^(?:npm|pnpm|yarn|bun) test\b", command):
        return f"{command} -- {picked}"
    raise ValueError(f"lcode can't pick tests for `{command}`: run it without `tests`, or use bash")
