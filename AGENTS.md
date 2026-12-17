# AWS Tools engineering charter

Build straightforward Python and Boto3 tools for experienced infrastructure engineers. Respect existing authorization and change management procedures.

### Engineering philosophy

Adopt the following principles throughout development.

#### Radical empowerment

Trusted engineers retain the authority to make informed operational decisions appropriate to their circumstances.

The tools should:

- Make consequences visible.
- Provide predictable behavior.
- Preserve individual engineering discretion.
- Make configuration explicit.
- Provide comprehensive accountability.
- Minimize unnecessary procedural friction.
- Require deliberate selection of potentially broad operational scope.

Avoid attempting to replace existing organizational authorization and change management processes.

Separate execution mechanisms from operational policy wherever practical.

#### Simplicity and maintainability

Favor:

- Python and Boto3.
- Standard library facilities where appropriate.
- Small, independently understandable modules.
- Explicit program flow.
- Minimal dependencies.
- Straightforward debugging.
- Reusable capabilities justified by actual requirements.
- Conventional synchronous code where concurrency provides no meaningful benefit.

Avoid speculative abstractions, unnecessary frameworks, distributed execution infrastructure and premature web application development.

Start with command-line tools.

### AI usage boundary

AI is being used to assist with software development.

The operational tools themselves must contain no runtime dependency on AI models, AI agents or external inference services.

All operational decisions must derive from:

- Reviewed source code.
- Explicit configuration.
- Deterministic rules.
- Human-approved input.
- Authorized AWS API responses.

Use synthetic data for development and automated testing.

Do not access live AWS environments, use employer credentials, incorporate proprietary infrastructure data or execute AWS changes as part of AI-assisted development.

### Primary deliverables

Develop the following capabilities incrementally.

#### 1. Cross-account execution wrapper

Provide a reusable command-line wrapper capable of executing existing and newly developed Python scripts across selected AWS accounts.

Support account selection through:

- Explicit AWS account IDs.
- Account name regular expressions.
- Explicit organization-wide selection using `--all`.
- Account exclusions.

Never silently default to organization-wide execution.

Display resolved targets before execution. Reject invalid selection criteria and clearly report empty selections.

Use temporary AWS credentials through appropriate role assumption.

Isolate each account's credential environment. Verify the effective target identity before executing a workload.

Support existing standalone Python scripts wherever practical.

#### 2. Read-only resource discovery and ownership analysis

Develop deterministic discovery tools that examine ECS and EKS workloads and identify related AWS resources.

Relevant resources may include:

- ECS services and task definitions.
- ECS tasks.
- EKS workloads.
- EC2 instances.
- RDS instances and clusters.
- Associated infrastructure identifiable through defensible relationships.

Use configurable rules and keyword matching to propose business-unit ownership.

Preserve the evidence supporting each determination.

Explicitly distinguish:

- Directly established ownership.
- Inferred ownership.
- Shared ownership.
- Conflicting evidence.
- Unknown ownership.

Recognize that multiple business units can share infrastructure. Never assume that an entire cluster, instance or database server belongs to a single business unit solely because one associated workload does.

Produce human-reviewable TSV reports.

Discovery must never modify AWS resources.

#### 3. Human-reviewed tagging application

Provide a separate deterministic tool that consumes an explicitly reviewed and approved change manifest.

The application tool must:

- Validate the manifest before execution.
- Apply only explicitly approved changes.
- Avoid recalculating ownership during application.
- Preserve original tag values and whether tags previously existed.
- Support dry-run operation.
- Record attempted and confirmed changes.
- Verify resulting resource state.
- Report partial failures.
- Support script-specific recovery procedures.

Maintain a clear distinction between discovery output, human-edited recommendations and the approved execution manifest.

#### 4. Independent verification

Provide a read-only confirmation tool that compares desired ownership and tagging state against actual AWS resource state.

Avoid relying exclusively on the same inference logic used to generate the original recommendations.

Report missing, unexpected, inconsistent, shared and unresolved ownership separately.

### Execution configuration

Use human-readable configuration files, preferably YAML, with a documented and validated schema.

Follow [the configuration contract](docs/configuration.md). Never infer operator intent. YAML and CLI can each be partial. Require a complete, explicit, consistent combined configuration. No operational defaults, implicit overrides or operation-based presets. Preserve redacted effective values and their sources in the plan and audit record.

### Execution lifecycle

Support a planning mode that resolves and displays the intended execution without running the workload.

For a job explicitly configured with a canary and continuation approval, follow this sequence. Use this configuration in modification examples.

1. Resolve and display target accounts.
2. Execute against a deliberately selected canary account.
3. Present canary results.
4. Require explicit operator authorization to continue.
5. Execute remaining accounts with bounded concurrency.
6. Apply the configured failure policy.
7. Produce a reconciliation report.

Allow deliberate operator configuration of the canary policy. Make disabled safeguards visible in the execution plan.

Avoid mandatory repetitive confirmation prompts for every account.

### Bounded concurrency

Prefer a coordinator supervising independent subprocesses.

Each active account should have an isolated execution environment.

Require explicit positive integer concurrency. Use one in serial examples.

Enforce the configured concurrency limit.

Display the following warning when concurrency exceeds one:

> Concurrent execution permits multiple accounts to be modified before a failure is detected. Reaching the error threshold stops new executions under stopping policies. Operations already underway may complete, and completed changes may require separate recovery.

Concurrency limits and AWS API rate limits must be treated separately.

Provide appropriate AWS SDK retry behavior, timeouts and meaningful error reporting.

### Failure policies

Allow the engineer configuring a job to select the appropriate policy.

| Policy      | Behavior                                                                            |
| ----------- | ----------------------------------------------------------------------------------- |
| `continue`  | Record failures and continue processing pending accounts.                           |
| `drain`     | Stop dispatching new accounts and allow active accounts to complete.                |
| `terminate` | Stop dispatching new accounts and request graceful termination of active workloads. |
| `kill`      | Stop dispatching new accounts and force termination of active workloads.            |

Support configurable error thresholds.

Define `max_errors: 0` as triggering the selected stopping policy on the first observed failure.

Clearly document interactions between error thresholds and failure policies.

Avoid contradictory or ambiguous configuration.

### Cancellation and shutdown

Support:

- Operator interruption.
- Graceful termination using SIGTERM.
- Configurable shutdown grace periods.
- Optional forced termination using SIGKILL.
- Appropriate handling of subprocess groups.
- Collection and reconciliation of interrupted execution results.

Recognize that terminating a local process cannot guarantee cancellation of AWS operations already submitted.

Never report an interrupted operation as successfully reversed without verification.

Individual scripts remain responsible for their own dry-run implementation, safe shutdown points, checkpoints and recovery logic.

### Mandatory audit logging

Auditability is non-negotiable.

Every execution must establish a unique run identifier and preserve sufficient information to reconstruct the operation.

Record, where applicable:

- Run ID.
- Initiating identity.
- Effective AWS execution identity.
- Target account and region.
- Script name, version and source checksum.
- Effective configuration.
- Start and completion timestamps in UTC.
- Intended operation.
- Previous resource state.
- Intended resulting state.
- Request timestamp.
- AWS request identifiers.
- Observed resulting state.
- Errors.
- Exit status.
- Cancellation events.
- Recovery attempts and results.

Persist change intent and previous state before issuing modifying requests.

If mandatory audit records cannot be persisted, stop initiating new modifications.

Use structured, machine-readable logs alongside concise human-readable execution output.

Keep credentials, tokens, secrets and sensitive configuration values out of logs.

Keep generated operational data out of version control.

Distinguish between wrapper-level execution logging and resource-level change journals. Arbitrary legacy scripts cannot provide complete resource-level auditability without explicit integration.

### Recovery and rollback

Implement recovery at the individual script level.

For tagging operations, preserve enough information to:

- Restore previous tag values.
- Remove tags that didn't previously exist.
- Identify partially completed operations.
- Support recovery previews.
- Verify restored state.

Require an explicit recovery policy. Reject unsupported automatic rollback settings.

Initially favor manual initiation of reviewed recovery operations.

The team consciously accepts the possibility of overlapping human operations and intervening resource changes. Do not introduce distributed locking or elaborate conflict-resolution infrastructure for the initial implementation.

Document this limitation and the possibility of overwriting intervening changes during recovery.

Continue to prevent internal concurrency errors, credential crossover, corrupted journals and incorrect execution reporting.

### Testing and development standards

Read [Testing.md](Testing.md) and [Testing-AWS.md](Testing-AWS.md) before writing or reviewing tests.

Provide automated tests using synthetic fixtures and mocked AWS API responses.

Include tests for:

- Account selection and exclusions.
- Invalid and unknown configuration settings.
- Credential isolation.
- Concurrency enforcement.
- Canary execution and continuation.
- Error thresholds.
- Each failure policy.
- Graceful and forced shutdown.
- Interrupted operations.
- Mandatory audit logging.
- Failure to persist audit records.
- Dry-run behavior.
- Tag restoration.
- Shared and ambiguous ownership.
- Idempotent application of approved changes.

Automated tests must run without live AWS credentials.

Maintain readable documentation explaining directory structure, program flow, configuration options, assumptions and failure behavior.

Provide instructions suitable for macOS, Linux and bash.

### Development sequence

Proceed incrementally.

1. Document the standalone scripts.
2. Implement and exercise RDS, ECS and EKS resource discovery on synthetic data.
3. Review the provisional columns, then implement tag listing and TSV combination.
4. Classify complete inputs offline before filtering. Preserve raw evidence.
5. Revisit the wrapper and approved changes separately.

### Standalone discovery

Keep each component independently useful. A 30-second header describes scope, invocation, access, effects, streams and limits. Use existing credentials. Explicit region wins over the configured Boto3 service region. Fail if neither exists. Write TSV to stdout and diagnostics to stderr. Engineers retain successful outputs and select complete inputs. No scan markers or completeness bookkeeping. Wrapper configuration and audit persistence requirements above apply to orchestration, not standalone discovery.

Defer Docker packaging, web interfaces and additional presentation layers until the command-line workflow demonstrates a genuine need.

Review existing implementation before making changes. Preserve useful existing work.

Use small, independently reviewable changes and pull requests.

Before implementing substantial functionality, present the proposed architecture, identify unresolved decisions and explain how the design satisfies these requirements.

**Do not expand scope simply because additional functionality is inexpensive to generate.**

### GitHub review

On code completion, immediately push the working branch and open or update a pull request. Return the GitHub review link. Never write to main or merge the pull request.
