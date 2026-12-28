"""Shared, read-only account discovery and verified STS sessions."""
import boto3

from _discovery import pages


def active_accounts(root):
    """Finish pagination before any workloads run."""
    accounts = pages(root.client("organizations"), "list_accounts", "Accounts")
    active = {}
    for account in accounts:
        # Older Botocore models may expose only the legacy Status field.
        state = account.get("State", account.get("Status"))
        if not state:
            raise RuntimeError(
                f"ListAccounts returned no usable account state for {account['Id']}. "
                "Upgrade boto3 in this Python environment and retry."
            )
        if state == "ACTIVE":
            active[account["Id"]] = account["Name"]
    return active


def member(root, current, target, partition, role, session_name="monitoring-audit"):
    """Reuse the calling session locally. Verify every assumed session."""
    if current == target:
        return root
    result = root.client("sts").assume_role(
        RoleArn=f"arn:{partition}:iam::{target}:role/{role}", RoleSessionName=session_name)
    c = result["Credentials"]
    session = boto3.Session(aws_access_key_id=c["AccessKeyId"], aws_secret_access_key=c["SecretAccessKey"],
                            aws_session_token=c["SessionToken"], region_name=root.region_name)
    if session.client("sts").get_caller_identity()["Account"] != target:
        raise RuntimeError("Unexpected account")
    return session
