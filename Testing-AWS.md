# Testing AWS tools with Python and Boto3
**Agent instructions** · Apply [Testing.md](Testing.md) first. Select cases by API operation and consequence. Keep the test suite as small as the risks allow. Check the linked service reference for the actual request names, response shapes, limits and error codes.

## Safe default

Run locally with synthetic accounts and fixtures. No real credentials, network calls, metadata service, live kubectl, paid resources or cloud changes. Never use a developer’s active AWS profile. Inject prebuilt stubbed clients or replace client creation at the boundary. Disable metadata lookup and isolate profile/config paths in the test harness. Block unexpected network and subprocess access. Fake keys alone do not block network calls.

For the AWS Tools discovery pilot, use the existing Python unittest suite from the repository root.

```bash
AWS_EC2_METADATA_DISABLED=true python -m unittest discover -s tests
```

Test the scripts independently of the future multi-account wrapper. Existing authentication is an input. The scripts must not initiate login or change roles. The pilot writes TSV to stdout and diagnostics to stderr. A failed scan exits nonzero. Rows already emitted are unusable and the operator discards the file. Do not add a file tracking system to satisfy a test.

## Cases to consider before implementation

| Risk | Synthetic condition | Evidence required |
|---|---|---|
| Missing local credentials | Raise NoCredentialsError or PartialCredentialsError during credential resolution or request signing | Clear failure, nonzero exit, no subsequent inventory or write. No secret values in diagnostics. |
| Expired or invalid credentials | Simulate ExpiredToken or the operation’s invalid-token response, including mid-scan | Distinguish authentication failure from denied permission. If the SDK cannot recover, fail the run visibly. |
| Valid credentials, wrong target | STS returns a different account from --expect-account, or no region is resolvable for a regional scan | Reject the mismatch before inventory. Verify the selected region reaches the intended clients. |
| Authorization denied | STS succeeds, then a required service call returns AccessDenied, AccessDeniedException or the documented equivalent | Identify the denied operation and scope. Never return a successful empty inventory. Caller identity does not establish resource permissions. |
| Empty result | Successful response with an empty collection and no next token | Valid empty result, successful exit. Contrast explicitly with every failure above. |
| Pagination | At least two pages, distinct last-page record, final token absent | Verify the continuation request, exact records and no duplicates. Use the operation’s paginator or token names. Test nested lists independently. |
| Empty intermediate page | For Organizations ListAccounts, return an empty Accounts list with a NextToken, then a populated page | Continue until the token is absent or null. Check other APIs individually before assuming this behavior. |
| Late failure | Page one succeeds, page two is denied or times out | Report incomplete work and nonzero status even if stdout already contains valid rows. |
| Mixed success | ECS DescribeTasks returns tasks and a nonempty failures array in one successful response | Surface failed identifiers and reasons safely. Never certify the requested inventory as complete. |
| Request size | Where the tool batches requests, supply the documented maximum plus one item | Respect the limit, include the final item and correlate results by identity even if order changes. |
| Transient failure | Throttling, connection timeout, service unavailable or read timeout | Test application recovery only if implemented. Otherwise inject the final SDK failure. No infinite retries, silent omissions or unbounded waiting. |
| Changing inventory | Resource disappears between list and describe, or a read returns stale state after a write | Follow documented behavior for missing or uncertain results. Never fabricate successful verification. |
| Data exposure | Place a unique synthetic secret in an environment variable, error or response | Search stdout, stderr, logs and generated artifacts for the marker. Assert it is absent. |

## Worked case — ECS revision drift

An ECS service may desire revision 42 while a running task still uses revision 41. A family-only lookup can select the latest active revision. Protect the relationship between **this task** and its actual definition.

1. Build fixtures for one service targeting orders:42, one task whose taskDefinitionArn ends in orders:41, and two definitions. Give revision 41 DB_HOST=db-a.example and revision 42 DB_HOST=db-b.example.
2. Run the real discovery path with synthetic responses. Assert the running task points to 41 and its database reference resolves to A. Assert no task-to-B association. The service’s desired revision may legitimately mention B elsewhere in the same report.
3. Repeat with both revisions running during a rollout. Verify each task separately. This catches a cache keyed by family alone.
4. Replace the precise lookup with a family-only lookup on a disposable copy. The test must fail. A mock that returns A regardless of its arguments would hide the defect.

### Runnable request-level example

This standalone illustration checks the outgoing parameter only. It does not simulate an entire rollout. Save the block as test_revision.py and run `python test_revision.py` with Boto3 installed. In the repository, import the production function instead of copying its logic into a test.

```python
import unittest
import boto3
from botocore.stub import Stubber

def lookup(client, task):
    # Illustration only. Replace with the real public entry point in the project.
    return client.describe_task_definition(
        taskDefinition=task["taskDefinitionArn"]
    )["taskDefinition"]

class RevisionTest(unittest.TestCase):
    def test_running_task_requests_exact_revision_41(self):
        client = boto3.client("ecs", region_name="us-east-1",
                              aws_access_key_id="fake", aws_secret_access_key="fake")
        prefix = "arn:aws:ecs:us-east-1:111122223333:task-definition/orders:"
        task = {"taskDefinitionArn": prefix + "41"}
        with Stubber(client) as stub:
            stub.add_response("describe_task_definition",
                              {"taskDefinition": {"family": "orders", "revision": 41}},
                              {"taskDefinition": prefix + "41"})
            self.assertEqual(lookup(client, task)["revision"], 41)
            stub.assert_no_pending_responses()

if __name__ == "__main__":
    unittest.main()
```

Use Stubber.add_client_error for modeled service failures and raise botocore exceptions at the appropriate boundary for local credential and transport failures. Check expected parameters and consume queued responses. Stubber bypasses the HTTP exchange. A queued throttle followed by success does not prove SDK retry behavior. Test application retry logic separately with controlled timing.

## Project-specific checks

- **ECS and RDS.** Distinguish desired from running state, scaled-to-zero services from absent services, and explicit references from inferred ownership. An unresolved secret reference is not evidence that no database exists. Keep host and database pairs within a single container.
- **EKS.** Stub kubectl execution. Exercise wrong context, forbidden reads, nonzero exit, timeout, malformed JSON and a valid empty list. Never invoke a real cluster during automated tests.
- **TSV.** Read identifiers as text. Keep source files unchanged. Check headers, field counts, quoting and diagnostics separately. A partial regional view cannot prove exclusive ownership.
- **Configuration.** For tools accepting file and CLI inputs, validate the combined values. A CLI value may fill an omission. A missing required value, unknown option or conflicting value must fail before work starts. Avoid implicit fallback.

## Additional checks only for tools that write

- Require an explicit mode. Missing or conflicting dry-run/apply selections fail before mutations. In dry-run, assert zero mutating calls even when the plan is nonempty.
- Use an approved manifest containing a correction and an excluded resource. Assert only the approved targets and values are written. Discovery is never authorization.
- Preserve prior values, distinguishing absent from empty. Confirm the intent record is durable before a write. Inject journal failure and verify no further writes begin.
- Test partial batch failures and post-write timeouts. An unknown outcome requires reconciliation. Never equate a killed process with a cancelled AWS request. Test reruns against the documented idempotency policy.
- Verify rollback restores old values and removes newly added keys without disturbing unrelated tags. Report failed or unverified recovery explicitly. Do not assume locking or automatic conflict resolution.

## Official references

- [Boto3 paginators](https://docs.aws.amazon.com/boto3/latest/guide/paginators.html)
- [Boto3 error handling](https://docs.aws.amazon.com/boto3/latest/guide/error-handling.html)
- [Boto3 retries](https://docs.aws.amazon.com/boto3/latest/guide/retries.html)
- [ECS DescribeTasks](https://docs.aws.amazon.com/AmazonECS/latest/APIReference/API_DescribeTasks.html)
- [ECS DescribeTaskDefinition](https://docs.aws.amazon.com/AmazonECS/latest/APIReference/API_DescribeTaskDefinition.html)
- [Organizations ListAccounts](https://docs.aws.amazon.com/organizations/latest/APIReference/API_ListAccounts.html)
- [STS GetCallerIdentity](https://docs.aws.amazon.com/STS/latest/APIReference/API_GetCallerIdentity.html)
- [Botocore Stubber](https://docs.aws.amazon.com/botocore/latest/reference/stubber.html)
