# Changelog

## 1.0.0 - 2026-12-28

Initial release.

* Offline audit of one Slack member or analytics CSV
  export, one member per row, as the member list,
  workspace analytics, and Enterprise Grid exports
  write it. Header aliases detect every field
  (display name, real name, email, account type,
  role, status, join date, last active, messages
  posted, billable or seat fields, user id, and the
  Is Bot, Is Guest, Is Admin, Is Owner, and Is
  External flag columns), because the three exports
  do not agree on header names. Header matching is
  case-insensitive, and underscores, hyphens,
  slashes, and parentheses fold to spaces. Checks
  that cannot apply are named as skipped in the
  report. A file with no header row is rejected with
  exit 2.
* Account kind is read from type, role, and flag
  columns together: owner implies admin,
  single-channel and multi-channel guests are
  guests, bots, apps, integrations, and workflows
  are bot accounts, and external, shared, and
  connect accounts are external. Status is
  classified as active, deactivated (deactivated,
  deleted, disabled, suspended, removed), invited,
  inactive, or unknown. With no billable column,
  regular members, admins, owners, and multi-channel
  guests are assumed paid and the finding says so,
  while single-channel guests and bots read as
  unpaid; a deactivated member is only called
  billable when a billing column says so.
* Errors: deactivated or deleted members still
  billable, duplicate emails (case-insensitive),
  duplicate user ids, duplicate full rows, bots and
  apps with admin or owner roles, guests with admin
  or owner roles, missing email on a human account,
  invalid emails, last active before join, future
  join and last active dates, unparseable dates,
  message counts that are not whole numbers or are
  below zero, no active human owner, duplicate
  column names, malformed rows.
* Warnings: paid members inactive for more than
  `--inactive-days` days (default 90, exactly at the
  limit is clean) with the monthly saving named when
  `--seat-cost` is given, inactive admins, inactive
  guests, guests still open after 365 days, email
  domains outside every repeatable `--own-domain`
  (subdomains of an own domain count as own),
  duplicate names with different emails, personal
  free-mail emails, members joined more than 30
  days ago with zero messages, deactivated members
  with unknown billing, deactivated admins,
  billable single-channel guests, too many owners
  (more than both 3 and 10% of members), too many
  admins and owners (more than both 5 and 20%),
  exactly one owner for 10 or more members, account
  type, status, and role case variants, missing
  display and real names, unknown or missing account
  type and status, leading or trailing whitespace,
  empty rows, blank column names.
* Dates accept ISO 8601 with or without a timezone
  and the forms spreadsheet round trips produce,
  such as December 27, 2026 and 27/12/2026. Message
  counts accept thousands grouping.
* Report: members, columns, audit date, inactive
  limit, own domains, seat cost and estimated
  monthly and annual saving (inactive paid plus
  deactivated billable seats), health score (100
  minus (100 times errors plus 20 times warnings)
  divided by members, floored at 0), active,
  deactivated, guest, and bot counts, owner, admin,
  billable seat, and cleanup candidate counts,
  deactivated billable, inactive paid, inactive
  guest, and external counts, duplicate email and
  name, bot admin, and never-active counts, missing,
  invalid, and personal email counts, skipped
  checks, per-member health table ranked riskiest
  first, findings by code, findings grouped by code.
  `--cleanup-out` writes the deactivation candidate
  list as CSV, one row per candidate with every
  reason merged.
* Flags: `--inactive-days`, `--seat-cost`,
  `--own-domain` (repeatable), `--cleanup-out`,
  `--format text|json|csv`, `--json`, `--check`,
  `--strict`, `--fail-on error|warning|never`,
  `--as-of`, `--verbose`, `--max-examples`, `--out`.
  Exit codes 0 clean at the fail level, 1 findings
  at or above it, 2 file or usage error.
* Examples, all run with `--as-of 2026-12-27
  --own-domain example.com --seat-cost 12.50` and
  fictional people only: `examples/clean.csv` (12
  members, health 100, exit 0),
  `examples/warnings-only.csv` (12 members, 0
  errors, 11 warnings, health 82, exit 0 by default
  and 1 with `--strict`), `examples/sample.csv` (41
  data rows, one malformed, 40 members, 17 errors,
  29 warnings, health 43, exit 1, estimated saving
  75.00 a month from 6 seats, 14 cleanup candidates).
* Judgment calls: one inactivity threshold judges
  paid members and guests; bots are exempt from
  missing email, personal email, missing name, and
  external checks but not from the bot admin error;
  invited and deactivated members are exempt from
  inactivity and never-active checks; owner and
  admin ceilings need both a floor and a share of
  the workspace; the saving estimate counts only
  inactive paid and deactivated billable seats.
* Zero dependencies, Python 3.9 or newer. 188 tests.
