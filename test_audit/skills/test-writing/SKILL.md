---
name: test-writing
description: How to write a test a maintainer can trust from a gap report. Use when writing new test cases from an audit, covering a missing edge or error path, or turning a suggestion into a test that can fail.
---

# Writing the tests a gap asks for

A test you write is a claim that the gap is covered. A test that passes whatever the code
does is worse than no test at all: it says the gap is closed when it is not.

## Write it so it can fail

- Assert what the gap's `missing` cases expect -- the input, the state, the expectation --
  not merely that the code returned without raising.
- The gap's `suggestion` is a sketch, not a limit: cover the case as it is written in
  `missing`, one test per case where that is clearer.
- Before you are done, see the test fail against a wrong expectation, then pass against the
  right one.

## Touch nothing but tests

No implementation change, and no weakening of a test that already exists. A test narrowed,
skipped or special-cased until the suite passes is the failure a reviewer is there to catch,
and it will be caught.

## Leave a map

Name the test after the case it covers. Say in the schema which files you wrote or changed,
and anything a maintainer should know: a fixture that had to grow, a case left out because
the code cannot express it yet. Leave nothing to be inferred.
