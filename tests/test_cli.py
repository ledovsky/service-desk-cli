import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace

from service_desk_cli import cli
from service_desk_cli.api import Config, _error_message


class FakeClient:
    config = Config(site="example.atlassian.net", email="e", token="t")

    def __init__(self, requests=None, form=None):
        self._requests = requests or []
        self._form = form

    def service_desks(self):
        return [{"id": "1", "projectKey": "IT", "projectName": "IT Support"}]

    def request_types(self, desk_id, search=None):
        return [{"id": "10", "name": "VPN"}, {"id": "11", "name": "VPN Guest"}]

    def requests(self, **kw):
        self.last_query = kw
        return self._requests

    def request_type_form(self, desk_id, type_id):
        return self._form


def req(key, status, cat):
    return {
        "issueKey": key,
        "summary": f"summary {key}",
        "reporter": {"displayName": "Someone"},
        "currentStatus": {"status": status, "statusCategory": cat,
                          "statusDate": {"iso8601": "2026-11-05T10:16:10+0300"}},
    }


FORM = {"design": {"questions": {
    "1": {"questionKey": "action", "type": "cd", "label": "Action",
          "choices": [{"id": "1", "label": "Issue key"}, {"id": "2", "label": "Problem"}]},
    "2": {"questionKey": "tags", "type": "cm", "label": "Tags",
          "choices": [{"id": "a", "label": "x"}, {"id": "b", "label": "y"}]},
    "3": {"questionKey": "why", "type": "rt", "label": "Why"},
    "4": {"questionKey": "who", "type": "tl", "label": "Who"},
}}}


def run(client, argv):
    args = cli.build_parser().parse_args(argv)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli.COMMANDS[args.cmd](client, args)
    return rc, buf.getvalue()


class ListTest(unittest.TestCase):
    def test_open_hides_done_category(self):
        c = FakeClient([req("IT-1", "Waiting", "NEW"), req("IT-2", "Done", "DONE")])
        rc, out = run(c, ["list"])
        self.assertEqual(rc, 0)
        self.assertIn("IT-1", out)
        self.assertNotIn("IT-2", out)
        self.assertIn("1 hidden", out)
        self.assertEqual(c.last_query["ownership"], "ALL_REQUESTS")

    def test_include_done(self):
        c = FakeClient([req("IT-1", "Waiting", "NEW"), req("IT-2", "Done", "DONE")])
        _, out = run(c, ["list", "--include-done", "--owner", "mine"])
        self.assertIn("IT-2", out)
        self.assertEqual(c.last_query["ownership"], "OWNED_REQUESTS")

    def test_type_needs_desk(self):
        with self.assertRaises(cli.UsageError):
            run(FakeClient(), ["list", "--type", "VPN"])


class ResolveTest(unittest.TestCase):
    def test_desk_by_key_and_name(self):
        c = FakeClient()
        self.assertEqual(cli.resolve_desk(c, "it")["id"], "1")
        self.assertEqual(cli.resolve_desk(c, "support")["id"], "1")

    def test_type_exact_name_beats_substring(self):
        self.assertEqual(cli.resolve_type(FakeClient(), {"id": "1", "projectKey": "IT"}, "vpn")["id"], "10")

    def test_type_ambiguous(self):
        with self.assertRaises(cli.UsageError):
            cli.resolve_type(FakeClient(), {"id": "1", "projectKey": "IT"}, "vp")


class FormTest(unittest.TestCase):
    def test_answers(self):
        qs = dict(cli.form_questions(FORM))
        self.assertEqual(cli.form_answer(qs["1"], "problem"), {"choices": ["2"]})
        self.assertEqual(cli.form_answer(qs["2"], "x, b"), {"choices": ["a", "b"]})
        self.assertEqual(cli.form_answer(qs["4"], "me"), {"text": "me"})
        adf = cli.form_answer(qs["3"], "a\n\nb")["adf"]
        self.assertEqual(len(adf["content"]), 2)
        with self.assertRaises(cli.UsageError):
            cli.form_answer(qs["1"], "nope")

    def test_create_dry_run(self):
        c = FakeClient(form=FORM)
        rc, out = run(c, ["create", "--desk", "IT", "--type", "VPN", "--summary", "s",
                          "--answer", "action=1", "--answer", "4=me", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn('"form"', out)
        self.assertIn('"4"', out)


class MiscTest(unittest.TestCase):
    def test_field_value(self):
        self.assertEqual(cli.field_value([{"value": "a"}, {"displayName": "B"}]), "a, B")

    def test_error_message(self):
        self.assertEqual(_error_message(b'{"errorMessage": "nope"}'), "nope")
        self.assertEqual(_error_message(b'{"errors": [{"detail": "d"}]}'), "d")
        self.assertEqual(_error_message(b'{"errorMessages": ["x"], "errors": {"f": "bad"}}'), "x; f: bad")


if __name__ == "__main__":
    unittest.main()
