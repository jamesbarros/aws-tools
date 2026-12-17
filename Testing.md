# Writing meaningful tests
**Standing instructions for coding agents and reviewers** · Applies to new code, changes and bug fixes. For AWS work, also read [Testing-AWS.md](Testing-AWS.md).

A maintainer six months from now should be able to tell which promise each test protects, why it matters and what would break it. Give a 50-line utility the same care as a service. Scale the test effort to the consequences of being wrong.

## Before writing tests

1. Read the repository instructions, issue, documented interface and existing tests. Identify the user-visible result and any action the code must never take. Use the existing runner and conventions.
2. Derive the expected result from the requirement, a hand-checked example or an independent reference. Write down that result **before** using the implementation to choose fixtures or injection points. Never call the production algorithm to construct the expected answer.
3. If the contract is unclear, identify the consequential ambiguity. Ask for a decision before encoding a guess. If code and documentation disagree, surface the discrepancy. Preserve unrelated tests and user changes.
4. Name the most plausible defect that could return a convincing wrong answer. Include a case that would expose it. For a bug fix, reproduce the original failure first whenever possible.

For a small change, a few lines in the PR are enough. Use this format for each material risk.

| Promise | Distinguishing input | Observable result | Defect caught |
|---|---|---|---|
| Combine every selected file | Two files with distinct rows, plus an unselected file | Both selected rows appear, the third does not | Reads only the first file or scans too broadly |
| Preserve source data | Read-only source with known contents | Original bytes unchanged, output written separately | In-place rewrite |
| Report incomplete work | Reader fails after one valid row | Nonzero exit and useful diagnostic | Partial data reported as success |

These are examples. Apply the agreed contract for the actual program.

## Choose the smallest useful suite

- **Normal behavior.** Check exact values and relationships. “Did not crash,” a truthy response or a mock call alone rarely establishes success.
- **Boundary and absence.** Distinguish zero from missing, empty from unreadable, one from many and the last valid value from the first invalid one. Pick boundaries the code actually crosses.
- **Failure and side effects.** Inject a realistic fault. Check what the caller sees and what must remain untouched. Include partial success if the operation has several steps.
- **Interface.** Exercise at least one path through the public interface for a changed workflow. For a CLI, check exit status, parseable stdout and separate stderr. For a library, check returned data and documented exceptions.
- **Repeat execution.** If retries, reruns or concurrent work are supported, check duplication, ordering guarantees and recovery where relevant. Use controlled events or clocks instead of sleeps.
- **Regression.** Preserve a minimal failing example for each corrected defect. Name the behavior, e.g. `test_unreadable_input_is_not_an_empty_report`.

Use focused unit tests for decisions, integration tests for boundaries and a small end-to-end test where wiring can change the outcome. Do not require every layer for every change. A test earns its place by detecting a distinct material failure.

## Keep the tests trustworthy

- Use synthetic, minimal fixtures. Isolate external systems, credentials, clocks and mutable state. Use temporary directories. A routine suite must run without live infrastructure or production data.
- Exercise real parsing, transformations and validation. Replace external boundaries only. Verify interactions when the interaction itself matters, such as a prohibited write or a required account ID.
- Keep tests independent of execution order and local profiles. Avoid snapshots of incidental text, private call sequences and arbitrary timing thresholds. Compare unordered results without hiding duplicates.
- Do not weaken assertions, delete coverage, add skips or change production behavior merely to turn a test green. Explain necessary contract changes and update documentation with them.

## Prove the tests can fail

Run the focused test, then the relevant suite. For consequential behavior, demonstrate one controlled failure on a disposable copy or isolated fixture. For example, return only the first page. Verify that the test fails **for the intended reason**, restore the correct behavior and rerun. Preserve all user edits. A syntax error or missing dependency proves nothing about the assertion.

Line and branch coverage help find blind spots. Honor repository thresholds. A percentage alone cannot show that the test would detect a wrong result.

## Definition of done

Deliver working code, meaningful tests, accurate docstrings, a README that describes the current repository and a PR description explaining what changed and why. Update existing documentation where needed. Keep evidence brief.

**PR evidence template**

- **Behavior and risk:** What was promised, and what plausible defect did the tests catch?
- **Verification:** Exact commands, observed results and any deliberate failure demonstrated.
- **Limits:** What was simulated, skipped or impossible to verify? What still needs human review?

If tests could not run, say so and give the reason. Never describe an unexecuted test as passing.
