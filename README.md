# sdesk: Jira Service Management from the command line

`sdesk` works with Jira Service Management requests the way the customer portal does: lists the
requests you raised or take part in, shows one with its fields, status history and comments,
adds comments, answers approvals, runs customer transitions and raises new requests, including
requests whose type is a JSM form.

It talks to the customer REST API (`/rest/servicedeskapi`) and, for forms, to the Forms API at
`api.atlassian.com`. Basic auth with an Atlassian API token. No runtime dependencies (Python stdlib
only). Plain-text output for people and agents, `--json` on every command for scripting.

`acli` (the Atlassian CLI) has no service desk commands, which is why this tool exists.

## Install

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv tool install "git+https://github.com/ledovsky/service-desk-cli@v0.1.0"
sdesk --version

# hack on it
git clone https://github.com/ledovsky/service-desk-cli.git
cd service-desk-cli && uv run python -m unittest discover -s tests
uv run sdesk desks
```

## Configuration

Environment variables win over the config file:

```yaml
- env: SDESK_SITE
  config: site
  example: example.atlassian.net
- env: SDESK_EMAIL
  config: email
  example: you@example.com
- env: SDESK_TOKEN
  config: token, token_file or token_command
  example: Atlassian API token (id.atlassian.com → Security → API tokens)
- env: SDESK_CONFIG
  config: "-"
  example: path of the config file, default ~/.config/sdesk/config.toml
```

`~/.config/sdesk/config.toml` (mode 600). `token_command` runs through the shell and its stdout is
the token, so the token can stay in a password manager:

```toml
site = "example.atlassian.net"
email = "you@example.com"
token_command = "pass show atlassian/api-token"
```

Without site, email or token every command exits with status 2. The token is never printed.

## Commands

```text
sdesk desks                                  service desks (portals) you can use
sdesk types DESK [--search TEXT]             request types of a desk
sdesk fields DESK TYPE                       fields and form questions of a request type
sdesk list [filters]                         requests, newest first
sdesk view KEY [-c [N]]                      one request; -c adds comments (last N)
sdesk comments KEY [--public|--internal] [--last N]
sdesk comment KEY --body TEXT | --body-file FILE|- [--internal]
sdesk approvals KEY
sdesk approve KEY [APPROVAL_ID]              id optional when only one is yours to answer
sdesk decline KEY [APPROVAL_ID]
sdesk transitions KEY                        customer transitions available to you
sdesk transition KEY ID|NAME [--comment TEXT | --comment-file FILE]
sdesk create --desk D --type T --summary S [--description TEXT | --description-file FILE]
             [--field NAME=VALUE] [--field-json NAME=JSON]
             [--answer KEY=VALUE] [--answer-json KEY=JSON] [--dry-run]
```

`DESK` is the desk id, project key (`IT`) or a unique part of its name. `TYPE` is the request
type id, its exact name or a unique part of it.

Exit codes: 0 ok, 1 API or usage error (the message is on stderr), 2 missing configuration.

### list

```text
$ sdesk list
key          status                status since      reporter        summary
IT-142       In Progress           2026-11-10 11:32  Jane Doe        Laptop replacement
LEGAL-37     Waiting for customer  2026-11-05 10:16  Jane Doe        Review of a vendor contract
2 request(s), 5 hidden with a done-category status (--include-done shows them)
```

- `--owner all|mine|participated|approver`: `all` (default) is everything you reported, take part
  in or approve; `mine` is only what you reported.
- `--status open|closed|all`, default `open`. JSM counts a request as open until it gets a
  resolution, so many requests in a `Done`-like status stay "open". With `--status open` such
  requests (status category DONE) are hidden unless `--include-done`.
- `--desk`, `--type` (needs `--desk`), `--search TEXT`, `--limit N` (default 50).

### Requests with forms

Many request types collect their data in a JSM form instead of fields. `sdesk fields` shows the
questions:

```text
$ sdesk fields IT vpn
IT / 12 VPN access

Form questions (create --answer KEY=VALUE, KEY is the id or the key):
id  key        required  type       label                  choices
1   action     yes       dropdown   Action                 1:Issue a key, 2:Report a problem
2   recipient  yes       long text  Who needs access
...
```

Answer them with `--answer KEY=VALUE`, where `KEY` is the question id or key. Choices go by id or
label, comma-separated for multiple choice; rich text is split into paragraphs on blank lines;
dates are `YYYY-MM-DD`; users are account ids. `--answer-json KEY=JSON` sends a raw Forms answer
object. Check the payload with `--dry-run` first.

Some questions show only for certain answers; the server rejects the request if a required
visible question is missing.

## Limits

- Form answers of existing requests are not readable with customer permissions (the Forms API
  answers 404), so `view` shows only fields.
- Queues need agent permissions and are not covered.
- `create` with form answers is checked with `--dry-run` and unit tests; the payload follows the
  JSM API docs but has not been sent to a live portal yet.
