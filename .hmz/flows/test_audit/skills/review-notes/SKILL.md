---
name: review-notes
description: How to read a test-audit's gap report and judge each gap against the repository. Use when reviewing an audit of test coverage or test quality, weeding out invented or duplicated gaps, or deciding what a maintainer should act on.
---

# Reviewing a gap report

The review is not a report for a person. It is the verdict that decides which gaps a
maintainer sees, and every reason you write goes back, word for word, to the auditor that
reported the gap.

## Read the repository, not the report

What the auditors reported is a claim. What the repository holds is the evidence.

- Open the files the gap cites in its `evidence`, and the tests it says are missing or weak.
- Run what the project runs -- its tests, its coverage -- rather than trusting a line that
  says they pass.
- A gap whose `evidence` names a file that does not exist is an invented gap.

## Drop what does not stand

Drop a gap when the repository does not bear it out, when the tests it calls missing are in
fact there, or when it duplicates a better-stated gap -- say `duplicate of #k` and name the
kept item's index. Keep a gap only when a maintainer could act on it as written.

## Write the reason as an instruction

For every gap you drop, say why, citing the file and the line. Leave nothing to be inferred:
the auditor reading this has no memory of your review beyond what you write here. A reason
that only says "wrong" sends the same gap back to you next round.
