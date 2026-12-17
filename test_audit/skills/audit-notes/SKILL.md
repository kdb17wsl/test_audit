---
name: audit-notes
description: How to look at a repository's tests and write the gaps a maintainer can act on. Use when auditing test coverage or test quality, reporting missing cases, or judging what a test suite actually holds.
---

# Writing test gaps

A gap is a claim about the repository. Every claim must cite a real file or line: a gap the
repository does not bear out is worse than no gap, and one invented path discredits the whole
report.

## Read the repository, not the summary

The test run's output is a fact of the run. What it does not say is what the tests assert.

- Read the source the tests exercise, and the tests themselves.
- Run what the project runs -- its tests, its coverage -- rather than trusting a line that
  says they pass.
- A function with no test beside it, a branch no test reaches: those are coverage gaps.

## Look for tests that only look like tests

In order of how often it is the answer:

1. An assertion that asserts too little -- a call with no check on what it returned.
2. An edge case named in a comment but never tested.
3. An error path that no test forces the code down.
4. A test that passes whatever the code does -- no input that could fail it.
5. A case special-cased to the one input the test uses.

## Write it as an instruction

For each gap, `area` names the module or feature; `missing` lists the cases one by one with
input, state and expectation; `suggestion` sketches the test to add; and `evidence` cites the
paths and lines the gap is borne out by. Leave nothing to be inferred: the reader cannot ask
a follow-up question.

`risk` says how much this gap endangers the project, 1 safe to 5 risky. A missing test
around money, auth or data loss is a 5; a cosmetic edge case is a 1 or 2.
