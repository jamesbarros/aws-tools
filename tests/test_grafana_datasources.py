"""Exercise the real CLI with an isolated environment and fake HTTPS transport."""
import csv
import io
import json
import os
import unittest
from unittest.mock import patch

from scripts import grafana_datasources as cli


class GrafanaInventory(unittest.TestCase):
    def setUp(self):
        self.env = {"GRAFANA_URL": "https://demo.invalid/grafana/", "GRAFANA_TOKEN": "fake-token"}
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self.source = dict(orgId=4, uid="cw", name="East\tCloud", type="cloudwatch",
                           isDefault=True, url="private-url", jsonData={"key": "private-setting"})

    def invoke(self, payload, status=200):
        with (patch.dict(os.environ, self.env, clear=True),
              patch("socket.socket.connect", side_effect=AssertionError("network")),
              patch("http.client.HTTPSConnection") as transport,
              patch("sys.stdout", self.stdout), patch("sys.stderr", self.stderr)):
            self.transport = transport
            response = transport.return_value.getresponse.return_value
            response.status = status
            response.read.return_value = payload
            cli.main()

    def test_only_inventory_fields_and_org_scoped_links(self):
        other = dict(self.source, uid="metrics", type="prometheus", name="Metrics", isDefault=False)
        self.invoke(json.dumps([self.source, other]))
        self.transport.assert_called_once_with("demo.invalid", None, timeout=30)
        self.transport.return_value.request.assert_called_once_with(
            "GET", "/grafana/api/datasources", headers={"Authorization": "Bearer fake-token"})
        rows = list(csv.reader(io.StringIO(self.stdout.getvalue()), delimiter="\t"))
        self.assertEqual(rows[1], ["4", "cw", "East\tCloud", "cloudwatch", "true",
                                   "https://demo.invalid/grafana/connections/datasources/edit/cw?orgId=4"])
        self.assertEqual(rows[2][1:5], ["metrics", "Metrics", "prometheus", "false"])
        for secret in ("private-url", "private-setting", "fake-token"):
            self.assertNotIn(secret, self.stdout.getvalue() + self.stderr.getvalue())

    def test_empty_success(self):
        self.invoke("[]")
        self.assertEqual(self.stdout.getvalue(), "org_id\tuid\tname\ttype\tis_default\tsettings_url\n")

    def test_redirect_and_denied_read_stop_without_output(self):
        for status in (302, 401, 403):
            with self.assertRaisesRegex(SystemExit, f"HTTP {status}") as error:
                self.invoke("private-body", status)
            self.assertNotIn("private-body", str(error.exception))
            self.transport.return_value.request.assert_called_once()
            self.assertEqual(self.stdout.getvalue(), "")

    def test_bad_data_never_emits_partial_inventory(self):
        for payload in ("<html>", "{}", json.dumps([self.source, {}])):
            with self.assertRaisesRegex(SystemExit, "Invalid Grafana"):
                self.invoke(payload)
            self.assertEqual(self.stdout.getvalue(), "")

    def test_no_request_for_insecure_url_or_missing_token(self):
        for key, value in (("GRAFANA_URL", "http://insecure.invalid"), ("GRAFANA_TOKEN", "")):
            with patch.dict(self.env, {key: value}), self.assertRaises(SystemExit):
                self.invoke("[]")
            self.transport.assert_not_called()
