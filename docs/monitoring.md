# Production monitoring audit

## First step • Identify Grafana data sources

Use Python 3.10+ and an existing read-only service account with data source read access in the Grafana organization being examined. This command needs no AWS credentials or Python packages. In Bash on macOS or Linux, use the trusted HTTPS base URL, including any reverse proxy subpath. Enter the token at the hidden prompt.

```bash
(
  export GRAFANA_URL=https://grafana.example.com
  read -r -s -p 'Grafana service account token: ' GRAFANA_TOKEN || exit 1
  echo >&2
  export GRAFANA_TOKEN
  python3 scripts/grafana_datasources.py
)
```

Redirect the subshell's stdout to a private TSV if desired. Check the exit status before using it. The subshell keeps the token out of shell history and releases its environment on exit. Never commit credentials or real inventories.

[The script](../scripts/grafana_datasources.py) validates inputs, sends one authenticated GET, checks the response and writes one row per source. The TSV contains Grafana organization ID, source UID, name, plugin type, default status and a settings link. Use the site, organization ID and UID together to match future rules. Opening a link may require more privileges than reading the inventory. Treat names as text when importing into spreadsheets.

A CloudWatch row establishes that the plugin is configured. It does not identify which rules use it or prove connectivity. A header alone means the API returned an empty list. Check token scope and compare with the Grafana UI. Repeat with appropriate credentials for other Grafana organizations.

The [Grafana data source API](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/data_source/) has no pagination and a configurable limit (5,000 by default). Grafana began deprecating the legacy API in v13. Verify the endpoint and settings links on the installed release. The collector rejects redirects, HTTP errors and malformed responses. No automatic fallback or full-coverage claim.

## Planned audit flow

1. Run infrastructure, CloudWatch and SNS readers in each workload account and region. A future wrapper supplies isolated temporary credentials and collates successful TSVs. Require an explicit role. Never assume an administrator policy is a role name.
2. Collect Grafana rules, data source UIDs, contact points and effective notification policies centrally. Keep raw inputs immutable. Combine evidence across accounts before filtering.
3. Apply [monitoring.yaml](../config/monitoring.yaml) offline. Match each account and workload name independently. Include a workload if either qualifies. Include dependent RDS members and EC2 capacity supporting production, including shared and idle production pool members. Fargate has no EC2 host requirement. Flag unresolved dependencies separately.
4. Compare every applicable rule against the expected measurement. Match account, region and metric dimensions or verified query selectors. An individual five-minute average above 80% qualifies, as does an earlier threshold such as 75%. Flag a different statistic, window or extra pending delay for review. Verify equivalent available-memory calculations. For conventional RDS compare free bytes to allocated GiB converted to bytes. Reassess after resizing. Review Aurora separately where no equivalent denominator is established.
5. Evaluate each alert independently, including warnings. Trace enabled alarm actions through confirmed SNS subscriptions or effective Grafana routes. Identify direct Slack webhooks without storing their URLs. Record PagerDuty, Slack and email separately as YES, NO or UNKNOWN. Filter for any non-YES result. Configured routing alone cannot establish delivery.
6. Report CloudWatch-only coverage as a migration candidate. Compare duplicates and retain operational actions for review. Never disable an alarm automatically.

For each finding retain the resource link, scope reason, expected and observed values, alert UID or ARN, links to the rule and routing configuration, account, region and observation time. For absent checks show searches attempted and the last successful lookup. Distinguish missing checks from denied access and unsupported queries. These later stages are design requirements only. The collector does not evaluate or load the policy.
