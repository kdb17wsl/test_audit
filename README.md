# test_audit

A [humanize](https://humanfia.ai/humanize) flow that audits a project's test gaps.

Two auditors read the repository against a test run the flow makes itself — one for
coverage gaps (paths, branches and functions no test exercises), one for quality gaps
(tests that assert too little, edge and error paths no case reaches). A fresh reviewer
every round holds every gap to what the files show: an invented gap is dropped, a
duplicated gap is dropped, and each drop goes back to the auditor that reported it as the
reason to report again. What stands comes out as a structured report and a markdown file.
Give it a `writer` and what stands is written as tests as well: the suite is run again, and
the reviewer judges whether the new tests are sound before the report says so.

## Usage

Add it as a flowverse and install the flow out of it:

```sh
hmz flowverses add git+https://github.com/kdb17wsl/test_audit
hmz flowverses install @test_audit/test_audit
```

Then run it in the repository you want audited:

```sh
cd ~/shop
hmz exec -f @test_audit/test_audit \
    -a coverage_auditor=claude/claude-opus-5:high \
    -a quality_auditor=claude/claude-haiku-4-5 \
    -a reviewer=claude/claude-opus-5 \
    -a writer=claude/claude-opus-5:high \
    -p budget.cost=10 \
    "audit the checkout module's tests"
```

`-a writer=…` is optional: with it, what stands is written as tests, the suite runs again,
and the reviewer judges the new tests; without it the run is a read-only audit.

Or skip the flowverse: run the flow by path (`hmz exec -f ~/flows/test_audit …`), or copy
`test_audit/` into a project's `.hmz/flows/` and run it as `-f test_audit`.

The flow runs `test_command` (`uv run pytest -q` by default) in the workspace itself, so
its output is fact rather than claim; a non-zero exit does not stop the audit. It writes
`test-audit.md` (`report_path`, empty writes none) and returns the report as data. The
auditors and the reviewer go around until the reviewer says the audit is done or the last
round leaves nothing dropped; the budget Humanize itself takes (`-p budget.cost=…`) ends
the run when it is spent. The run is resumable: `--resume` picks up the reports and the
last review where a stopped run left them.

## Testing

The tests drive the flow with scripted agents and an in-memory workspace — no coding
agent starts, no token is spent:

```sh
uvx --with hmz --with pytest-asyncio pytest -q -o asyncio_mode=auto tests
```

## License

[Apache-2.0](LICENSE)
