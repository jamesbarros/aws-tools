# Explicit configuration contract

The runner validates one effective job. YAML and CLI have equal authority. A missing value in one source is valid when the other supplies it. Never infer a setting from a script name, environment, previous run or SDK profile.

## Resolution order

1. Parse each source with absence preserved. Reject malformed input, duplicate YAML keys, repeated scalar flags and unknown options. Unspecified CLI switches must stay absent, including booleans.
2. Map CLI options to the same typed field paths as YAML. Merge nested objects by leaf. Treat lists as whole ordered values. Reject invalid types and nulls. Explicit false, zero and empty lists count as supplied where allowed.
3. Accept identical typed values from both sources. Record YAML, CLI or both per field. Reject differences without selecting a winner. Never append lists, coerce account IDs to numbers or replace an entire section to resolve a conflict.
4. Validate version, completeness, conditional requirements and incompatible combinations. On error, identify the field, source and correction, redact sensitive values and exit nonzero before account discovery.
5. Resolve targets and validate membership. Reject incomplete inventory, unknown or inactive explicit IDs, invalid regexes, empty results and excluded canaries. Display the resolved list, effective settings, provenance and disabled safeguards. Persist a sanitized plan before dispatch. Plan mode never launches a workload.

## Proposed synthetic job schema v1

The [example](../examples/synthetic.yaml) supplies every setting except the inclusion selector. All commands below describe a future interface. Live role, retry and timeout settings require a separate specification before AWS integration.

| Field | Requirement |
| --- | --- |
| schema_version, name, script, inventory | Integer 1, nonempty job name, dummy script path and synthetic inventory path |
| targets.all, targets.accounts, targets.match | Exactly one of true, a nonempty list of quoted 12-digit IDs or a nonempty case-sensitive account-name regex |
| targets.exclude | Explicit list of IDs removed last. Use [] for none |
| regions | Nonempty list of region strings for this regional fixture |
| execution.concurrency | Positive integer |
| execution.on_error | continue, drain, terminate or kill |
| execution.max_errors | Required nonnegative integer for stopping policies. Forbidden with continue. Stop when observed failures exceed this number |
| canary.enabled | Explicit boolean. When true require account and require_approval under canary. When false omit both |
| shutdown.grace_period_seconds, shutdown.force_kill | Nonnegative integer and explicit boolean for graceful shutdown |
| recovery.on_failure | Explicit manual recovery in this first design |
| logging.level, logging.directory | Explicit verbosity and writable run directory. Verbosity cannot suppress mandatory audit events |

The CLI maps --accounts, --match, --all and --exclude to their targets fields. --concurrency maps to execution.concurrency. No operation field or override switch is supported.

## Acceptance cases

Assume valid dummy files and a matching active demo account. Each row starts with the example job unless stated otherwise.

| Input | Expected result |
| --- | --- |
| No CLI options | Reject missing inclusion selector |
| --all | Accept explicit organization selection after exclusions |
| --match '^demo-' | Select matching names. Retain YAML exclusions |
| --accounts 111111111111 --concurrency 1 | Accept. Record both sources for concurrency |
| --all --concurrency 5 | Reject conflicting concurrency |
| Remove YAML concurrency, supply --all --concurrency 5 | Accept. Record CLI provenance and display concurrency warning |
| Remove YAML concurrency, supply --all | Reject missing concurrency |
| YAML targets.all true plus CLI --accounts 111111111111 | Reject incompatible selectors |
| --all with YAML concurrency misspelled plus valid CLI concurrency | Reject unknown YAML key |
| --all with YAML canary.enabled false and execution.max_errors zero | Preserve both values. First failure triggers drain |
| --all with YAML canary.enabled true without account | Reject incomplete canary configuration |

Configuration errors are never workload failures. A continue policy cannot bypass validation. If execution encounters an undefined condition, stop dispatching and report outstanding work. If required audit persistence fails, stop initiating modifications. Reconcile requests already submitted before claiming an outcome.
