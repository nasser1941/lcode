"""The run_tests tool: the project's tests, with the failures as a short list instead of the whole log (#203)."""

import subprocess
import sys

import pytest

from conftest import call, output, reply
from lcode import test_results
from lcode.test_results import narrowed, read, report

TESTS = """import unittest


def add(a, b):
    return a + b


def test_adds():
    assert add(1, 2) == 3


def test_adds_wrong():
    assert add(2, 2) == 5


class TestMore(unittest.TestCase):
    def test_subtracts(self):
        self.assertEqual(add(3, -1), 1)

    def test_fine(self):
        self.assertEqual(add(0, 0), 0)
"""


def ran(tmp_path, *args: str) -> str:
    (tmp_path / "test_calc.py").write_text(TESTS)
    done = subprocess.run([sys.executable, "-m", *args], cwd=tmp_path, capture_output=True, text=True)
    return done.stdout + done.stderr


def test_pytest_failures_are_read_with_their_lines(tmp_path):
    summary, failures = read(ran(tmp_path, "pytest", "-q", "-p", "no:cacheprovider"))
    assert summary == "2 failed, 2 passed"
    assert [(f.test, f.location) for f in failures] == [
        ("test_calc.py::test_adds_wrong", "test_calc.py:13"),
        ("test_calc.py::TestMore::test_subtracts", "test_calc.py:18"),
    ]
    assert failures[0].message.startswith("assert 4 == 5") and "AssertionError: 2 != 1" in failures[1].message


def test_unittest_failures_are_read_with_their_lines(tmp_path):
    summary, failures = read(ran(tmp_path, "unittest", "test_calc"))
    assert summary == "2 ran, failures=1"
    assert len(failures) == 1 and failures[0].test == "test_calc.TestMore.test_subtracts"
    assert failures[0].location.endswith("test_calc.py:18") and failures[0].message == "AssertionError: 2 != 1"


CARGO = """running 2 tests
test tests::adds ... ok
test tests::subtracts ... FAILED

failures:

---- tests::subtracts stdout ----
thread 'tests::subtracts' panicked at src/lib.rs:14:9:
assertion `left == right` failed
  left: 1
 right: 2
note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace


failures:
    tests::subtracts

test result: FAILED. 1 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
"""

GO = """--- FAIL: TestAdd (0.00s)
    add_test.go:9: Add(1, 2) = 4, want 3
FAIL
FAIL\texample.com/calc\t0.002s
ok  \texample.com/other\t0.001s
"""

JEST = """FAIL src/sum.test.js
  sum
    ✕ adds 1 + 2 (3 ms)

  ● sum › adds 1 + 2

    expect(received).toBe(expected) // Object.is equality

    Expected: 4
    Received: 3

    > 5 |     expect(sum(1, 2)).toBe(4);
        |                       ^

      at Object.toBe (src/sum.test.js:5:23)

Test Suites: 1 failed, 1 total
Tests:       1 failed, 1 total
"""

VITEST = """ ❯ src/sum.test.ts (1 test | 1 failed) 4ms
   × sum > adds 1 + 2 3ms

 FAIL  src/sum.test.ts > sum > adds 1 + 2
AssertionError: expected 3 to be 4 // Object.is equality

- Expected
+ Received

 ❯ src/sum.test.ts:5:23
      5|     expect(sum(1, 2)).toBe(4);

 Test Files  1 failed (1)
      Tests  1 failed (1)
"""


def test_python_3_10_unittest_names_are_completed():
    text = "FAIL: test_subtracts (test_calc.TestMore)\n" + "-" * 70 + "\nTraceback (most recent call last):\n"
    text += '  File "/p/test_calc.py", line 18, in test_subtracts\nAssertionError: 2 != 1\n\n' + "-" * 70 + "\n"
    failure = read(text)[1][0]
    assert (failure.test, failure.location) == ("test_calc.TestMore.test_subtracts", "/p/test_calc.py:18")


@pytest.mark.parametrize(
    ("text", "summary", "test", "location", "message"),
    [
        (CARGO, "1 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out", "tests::subtracts", "src/lib.rs:14",
         "assertion `left == right` failed left: 1 right: 2"),
        (GO, "1 package(s) failed, 1 passed", "TestAdd", "add_test.go:9", "Add(1, 2) = 4, want 3"),
        (JEST, "1 failed, 1 total", "sum › adds 1 + 2", "src/sum.test.js:5",
         "expect(received).toBe(expected) // Object.is equality"),
        (VITEST, "1 failed (1)", "src/sum.test.ts > sum > adds 1 + 2", "src/sum.test.ts:5",
         "AssertionError: expected 3 to be 4 // Object.is equality"),
    ],
)  # fmt: skip
def test_other_runners_failures_are_read(text, summary, test, location, message):
    found, failures = read(text)
    assert found == summary
    assert [(f.test, f.location, f.message) for f in failures] == [(test, location, message)]


def test_the_report_lists_failures_or_says_it_passed_or_shows_the_end():
    passed = report("pytest -q", "5 passed in 0.10s\n", 0)
    assert passed == "Passed: 5 passed (`pytest -q`)."
    failed = report("go test ./...", GO, 1)
    assert failed.splitlines() == [
        "Failed: 1 package(s) failed, 1 passed (`go test ./...`, exit code 1). 1 failing:",
        "- TestAdd (add_test.go:9): Add(1, 2) = 4, want 3",
    ]
    unknown = report("make test", "x" * 5000 + "\nSegmentation fault\n", 139)
    assert unknown.startswith("Failed (exit code 139) (`make test`). lcode couldn't read which tests failed")
    assert unknown.endswith("Segmentation fault") and len(unknown) < 4300


def test_a_long_list_is_cut(monkeypatch):
    monkeypatch.setattr(test_results, "MAX_FAILURES", 2)
    text = "".join(f"--- FAIL: Test{n} (0.00s)\n    a_test.go:{n}: wrong\n" for n in range(5))
    assert report("go test ./...", text, 1).endswith("…and 3 more. Run fewer tests (`tests`) to see them.")


@pytest.mark.parametrize(
    ("command", "tests", "expected"),
    [
        ("pytest -q", "tests/test_a.py::test_x tests/b.py", "pytest -q tests/test_a.py::test_x tests/b.py"),
        ("python3 -m unittest discover -s tests -t .", "tests.test_a", "python3 -m unittest tests.test_a"),
        ("cargo test", "parser", "cargo test parser"),
        ("go test ./...", "TestAdd TestSub", "go test ./... -run 'TestAdd|TestSub'"),
        ("pnpm test", "src/sum.test.js", "pnpm test -- src/sum.test.js"),
        ("uv run pytest -q", "", "uv run pytest -q"),
        ("uv run pytest -q", "'a b.py'; rm -rf /", "uv run pytest -q 'a b.py;' rm -rf /"),
    ],
)  # fmt: skip
def test_the_tests_to_run_are_added_the_way_the_runner_takes_them(command, tests, expected):
    assert narrowed(command, tests) == expected


def test_a_runner_lcode_cant_narrow_says_so():
    with pytest.raises(ValueError, match="can't pick tests for `make test`"):
        narrowed("make test", "test_a")


CHECK = f"{sys.executable} -m pytest -q -p no:cacheprovider"


def test_the_tool_runs_the_projects_tests_and_lists_what_failed(make_agent, repo):
    (repo / "test_calc.py").write_text(TESTS)
    agent = make_agent(
        [
            reply(tool_calls=[call("run_tests", tests="test_calc.py::test_adds_wrong")]),
            reply("test_adds_wrong expects 5 from 2 + 2: the test is wrong."),
        ],
        checks=CHECK,
    )
    assert any(s["function"]["name"] == "run_tests" and CHECK in s["function"]["description"]
               for s in agent.tool_schemas())  # fmt: skip
    agent.run_turn("Why does the test fail?")
    result = next(m["content"] for m in agent.messages if m["role"] == "tool")
    assert result.splitlines() == [
        f"Failed: 1 failed (`{CHECK} test_calc.py::test_adds_wrong`, exit code 1). 1 failing:",
        "- test_calc.py::test_adds_wrong (test_calc.py:13): assert 4 == 5",
    ]
    shown = output(agent)
    assert "● run_tests(test_calc.py::test_adds_wrong)" in shown and "  $ " in shown  # what ran, as for bash


def test_a_full_run_after_a_change_counts_as_the_checks(make_agent, repo):
    (repo / "test_calc.py").write_text(TESTS.replace("== 5", "== 4").replace("add(3, -1), 1)", "add(3, -1), 2)"))
    agent = make_agent(
        [
            reply(tool_calls=[call("write_file", path="notes.md", content="hi\n")]),
            reply(tool_calls=[call("run_tests")]),
            reply("Done, the tests pass."),
        ],
        checks=CHECK,
    )
    agent.run_turn("Write the notes")
    assert agent.tools.last_tests is None
    assert "Passed: 4 passed" in next(m["content"] for m in agent.messages if m.get("tool_name") == "run_tests")
    assert "Checking the work" not in output(agent)  # the model ran them: lcode doesn't again
    assert agent.check_results == [{"command": CHECK, "exit_code": 0, "by": "model"}]


def test_without_tests_or_in_plan_mode_theres_no_tool(make_agent, repo):
    names = {s["function"]["name"] for s in make_agent().tool_schemas()}
    assert "run_tests" not in names  # the demo project has no tests
    (repo / "test_calc.py").write_text(TESTS)
    assert "run_tests" in {s["function"]["name"] for s in make_agent(checks="off").tool_schemas()}
    assert "run_tests" not in {s["function"]["name"] for s in make_agent(mode="plan").tool_schemas()}


def test_a_refused_run_is_passed_on_as_it_is(make_agent, repo):
    (repo / "test_calc.py").write_text(TESTS)
    agent = make_agent([reply(tool_calls=[call("run_tests")]), reply("I can't run them.")], checks=CHECK, mode="ask")
    agent.perms.approve = lambda request: False
    agent.run_turn("Run the tests")
    result = next(m["content"] for m in agent.messages if m.get("tool_name") == "run_tests")
    assert not result.startswith(("Passed", "Failed")) and agent.tools.last_tests is None
