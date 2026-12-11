# Slack connector

| | |
|---|---|
| Phase | POC: simulator-tested; not yet run against a real workspace |
| APIs | Web API (`slack.com/api`) for users and user groups; SCIM v2 (`api.slack.com/scim/v2`) for deactivate and reactivate |
| Auth | One user token (`xoxp-`) from an app installed by a workspace/org owner or admin |
| Plan needed | User groups need a paid plan; SCIM needs Business+ or Enterprise Grid |
| Sandbox | A Slack developer sandbox or test workspace. Never production |
| Capabilities | 6 reads, 4 writes, 1 event source. Run `acf catalog connectors/slack` |
| Handbook | Slack connector — development & testing handbook (team docs) |

## Run the POC offline
```
python poc/run_poc.py slack
acf run slack-lab list_privileged_accounts
acf run slack-lab add_to_group -i account=tom.ng@acme.example -i group=finance-team --apply
```

## Token scopes
`users:read`, `users:read.email`, `usergroups:read`, `usergroups:write`, and `admin` (SCIM only). Bot tokens cannot hold `admin`, so this is a user token. Treat it as a privileged credential: vault only, rotated, owned by a named admin.

## Slack behaviour the connector handles
- Errors come back as HTTP 200 with `ok: false`. Every call checks `ok` and maps the error to a canonical code.
- Paging follows `next_cursor` until it is empty.
- `usergroups.users.update` replaces the whole member list. The connector re-reads it right before writing, so someone else's change made in between is not lost. It refuses to empty a group, and refuses Slack-managed admin/owner groups.
- Bots, apps and Slackbot are services. Guests and Slack Connect people from other teams are guests. Neither can join user groups.
- Admins and owners are never deactivated by App Pilot.
