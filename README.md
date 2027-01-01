# slack-member-doctor

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/aamirtechs/slack-member-doctor/blob/main/LICENSE) [![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](https://github.com/aamirtechs/slack-member-doctor/issues)

A zero-dependency Python CLI that audits a Slack
workspace member or analytics CSV export offline. A
Slack workspace will happily keep a deactivated
member in the billable seat export, a paid member
who last opened Slack eight months ago, a guest
account from a project that ended last year, an
external account from a domain nobody recognizes,
the same person twice under two emails, a deploy bot
holding an admin role, five workspace owners for
forty members, a work account signed up with a
personal Gmail address, a member who joined in
August and has posted zero messages, and account
types filed as `Member` and `member` as if they were
two kinds of account, and nobody notices until the
renewal invoice or the access review. Slack analytics
charts activity as recorded. This tool audits the
export itself for the seat waste and the access rot,
and writes the deactivation candidate list.

It runs on your own machine, in CI, or inside a
cleanup script, with no account, no API token and no
network. No member data leaves the machine, which
matters when the file is the whole workspace member
list, names and emails included.

## Try it in your browser

No install needed:
[aamirtechs.github.io/slack-member-doctor](https://aamirtechs.github.io/slack-member-doctor/)
runs the same audit 100% in your browser, with the
bundled sample loaded. Nothing is uploaded.

## Install

Requires Python 3.9 or newer. No dependencies beyond
the standard library.

```bash
pip install slack-member-doctor
```

Or run it straight from the source checkout:

```bash
python3 slack_member_doctor.py examples/sample.csv --as-of 2026-12-27 --own-domain example.com --seat-cost 12.50
```

## Input

One member per row, as a Slack member list,
workspace analytics, or Enterprise Grid export
writes it. The three exports do not agree on header
names, so header aliases detect every field:
`Display Name` or `Username`, `Real Name`, `Full
Name`, or a plain `Name`, `Email` or `Email Address`,
`Account Type` or `Membership Type`, `Role`, `Status`
or `Account Status`, `Joined`, `Date Joined`, or
`Joined Workspace`, `Last Active` or `Last Seen`,
`Messages Posted` or `Message Count`, `Billable`,
`Billing Status`, or `Seat Type`, `User ID`, and the
boolean flag columns some exports carry instead
(`Is Bot`, `Is Guest`, `Is Admin`, `Is Owner`, `Is
External`). Header matching is case-insensitive, and
underscores, hyphens, slashes, and parentheses fold
to spaces.

Account kind is read from the type, role, and flag
columns together: primary owner and owner imply
admin, single-channel and multi-channel guests are
guests, bots, apps, integrations, and workflows are
bot accounts, and external, shared, and connect
accounts are external. Status is classified as
active, deactivated (deactivated, deleted, disabled,
suspended, removed), invited, inactive, or unknown.

When the export has no billable column, regular
members, admins, owners, and multi-channel guests
are assumed to hold paid seats, the way Slack bills
those accounts, and the inactive finding says so.
Single-channel guests and bots read as unpaid in
that case. A deactivated member is only called
billable when a billing column actually says so;
without one it is a warning to confirm the seat.

Checks that cannot apply to this export, because a
column is absent, no `--own-domain` was given, or no
`--seat-cost` was given, are named as skipped in the
report, so a narrow export never reads as a clean
full audit.

Dates accept ISO 8601 with or without a timezone and
the forms spreadsheet round trips produce, such as
`December 27, 2026`, `27 Dec 2026`, and `27/12/2026`.
Message counts accept thousands grouping, such as
`4,210`.

Inactivity and future dates are judged as of now by
default. `--as-of YYYY-MM-DD` pins the audit date,
which is how the bundled examples are run below so
their numbers never drift.

## Usage

```bash
# Audit a member export (exit 1 if any error is found)
python3 slack_member_doctor.py members.csv

# Read a semicolon-delimited spreadsheet export
python3 slack_member_doctor.py members.csv --delimiter ';'

# Seat cleanup before renewal: flag inactive seats,
# price the saving, and write the candidate list
python3 slack_member_doctor.py members.csv --inactive-days 90 --seat-cost 12.50 --cleanup-out cleanup.csv

# Flag every account outside your own domains
python3 slack_member_doctor.py members.csv --own-domain example.com --own-domain example.org

# CI gate: fail on warnings too
python3 slack_member_doctor.py members.csv --strict

# Machine-readable findings for a fixing spreadsheet
python3 slack_member_doctor.py members.csv --format csv --out findings.csv
python3 slack_member_doctor.py members.csv --json

# Read from stdin
cat members.csv | python3 slack_member_doctor.py -
```

| Flag | Default | Meaning |
| --- | --- | --- |
| `csv_file` | required | Slack member CSV path, or `-` for stdin |
| `--delimiter CHAR` | `,` | Single input separator for files or stdin. Findings and cleanup CSVs still use commas. |
| `--inactive-days N` | `90` | A paid member or guest inactive for more than this many days is flagged |
| `--seat-cost AMOUNT` | off | Monthly cost of one paid seat; enables the estimated saving |
| `--own-domain DOMAIN` | off | A domain that belongs to your organization; repeat for several |
| `--cleanup-out FILE` | off | Write the deactivation candidate list to this CSV file |
| `--format text\|json\|csv` | `text` | Report format; csv is one finding per row |
| `--json` | off | Shortcut for `--format json` |
| `--check` | off | CI gate: exit 1 when any error is found |
| `--strict` | off | Exit 1 on warnings as well as errors |
| `--fail-on error\|warning\|never` | `error` | Fail level; `--strict` and `--check` override it |
| `--as-of YYYY-MM-DD` | now | Judge inactivity and future dates as of this date |
| `--verbose` | off | Show every finding, not just examples |
| `--max-examples N` | `5` | Example findings per check code in text mode |
| `--out FILE` | stdout | Write the report to a file |

Exit codes: 0 clean at the fail level, 1 findings at
or above the fail level, 2 file or usage error
(missing file, no header row, or a bad flag value).

The cleanup list holds one row per deactivation
candidate with name, display name, email, account
type, role, status, joined, last active, messages,
and every reason that put the account on the list:
deactivated but billable, paid member inactive,
inactive or year-old guest, external guest, joined
long ago with zero messages, duplicate email, and
bot, app, or guest holding an admin role.

## Example

Real output from the bundled messy sample
(`examples/sample.csv`, 41 data rows, one of them
malformed, so 40 members), run with `--as-of
2026-12-27 --own-domain example.com --seat-cost
12.50`, first 45 lines:

```text
slack-member-doctor 1.0.0
Members: 40  Columns: 12
Audit date: 2026-12-27 00:00  Inactive after: 90 days  Own domains: example.com
Seat cost: 12.50 a month  Estimated saving: 75.00 a month (900.00 a year) from 6 seats
Health score: 43/100
Errors: 17  Warnings: 29  Active: 35  Deactivated: 3  Guests: 4  Bots and apps: 2
Owners: 5  Admins and owners: 10  Billable seats: 34  Cleanup candidates: 14
Deactivated billable: 2  Inactive paid: 4  Inactive guests: 1  External outside own domains: 4
Duplicate emails: 2  Duplicate names: 1  Bots with admin: 1  Never active: 1
Missing emails: 1  Invalid emails: 1  Personal emails: 1

Per-member health table (riskiest first):
member                           errors warnings score risk  
Ben Carter                            3        0    30 HIGH  
Fay Future                            2        0    20 HIGH  
Eli Early                             1        1    13 MEDIUM
Gail Guest                            1        1    13 MEDIUM
Ana Clone                             1        0    10 MEDIUM
Ana Ruiz Work                         1        0    10 MEDIUM
Bea Mail                              1        0    10 MEDIUM
Dan Date                              1        0    10 MEDIUM
Deploy Bot                            1        0    10 MEDIUM
Kim Novak                             1        0    10 MEDIUM
Mia Messages                          1        0    10 MEDIUM
Noah Email                            1        0    10 MEDIUM
Sam Ortiz                             1        0    10 MEDIUM
Jo Ellis                              0        3     9 MEDIUM
Pat Morgan                            0        3     9 MEDIUM
Dee Raman                             0        2     6 MEDIUM
Gus Hart                              0        2     6 MEDIUM
Omar Haddad                           0        2     6 MEDIUM
Alex Morgan                           0        1     3 LOW   
Max Weber                             0        1     3 LOW   
Otto Odd                              0        1     3 LOW   
Quinn Quiet                           0        1     3 LOW   
Ruth Adeyemi                          0        1     3 LOW   
Sue Space                             0        1     3 LOW   
Sue State                             0        1     3 LOW   
Wren NoDisplay                        0        1     3 LOW   
Zoe Laurent                           0        1     3 LOW   
noname                                0        1     3 LOW   
row 41                                0        1     3 LOW   
Alex Morgan                           0        0     0 LOW   
Ana Ruiz                              0        0     0 LOW   
Ben Carter                            0        0     0 LOW   
```

Every finding then prints grouped by code, with the
member and what is wrong. The sample exits 1. Its 17
errors and 29 warnings cover most checks in the
tool: two deactivated or deleted members still
billable, two duplicate emails, two duplicate user
ids, a duplicate full row, a bot and a guest holding
admin roles, a missing and an invalid email, a
future join date, two last active dates before the
join date, an unreadable join date, a message count
that is not a number, and a malformed row, plus
warnings for four inactive paid members (one of them
an inactive admin), an inactive guest, four guests
open for over a year, four accounts outside the own
domain, a duplicate name, a personal Gmail address,
a member who joined 146 days ago and posted zero
messages, five owners and ten admins and owners for
39 live members, a deactivated admin, a billable
single-channel guest, account type and status case
variants, missing display and real names, an unknown
account type and status, whitespace in a display
name, and an empty row. The estimated saving is
75.00 a month, 900.00 a year, from the four inactive
paid seats and two deactivated billable seats at
12.50 a seat, and 14 accounts land on the cleanup
list.

The other bundled examples, run with the same flags:

* `examples/clean.csv`: 12 members, 0 errors, 0
  warnings, health 100/100, exit 0. Two owners, one
  admin, a recent multi-channel guest, and a deploy
  bot with a member role, everyone active this week
  on the own domain.
* `examples/warnings-only.csv`: 12 members, 0
  errors, 11 warnings (one owner for 12 members, an
  inactive paid member, an inactive external guest, a
  second external account on a personal Gmail
  address, a duplicate name, account type and status
  case variants, a missing display name, and a member
  who joined 87 days ago and posted zero messages),
  health 82/100, exit 0 by default and with `--check`,
  and 1 with `--strict`.

All people in the examples are fictional.

## What it checks

Errors:

* `deactivated-billable`: a deactivated or deleted
  member still marked billable, so the workspace may
  be paying for a seat nobody can use.
* `duplicate-email`: the same email on two accounts,
  compared case-insensitively.
* `duplicate-user-id`: the same user id on two rows,
  so a sync keyed on the id merges them into one.
* `duplicate-row`: a row identical in every column
  to an earlier one, the classic double export.
* `bot-admin`: a bot or app account holding an admin
  or owner role, so a leaked app token carries
  workspace-wide power.
* `guest-admin`: a guest account holding an admin or
  owner role.
* `missing-email`: a human account with no email, so
  resets, invites, and single sign-on have nothing to
  match. Bots are exempt.
* `invalid-email`: an email value that is not a
  valid email address.
* `last-active-before-join`: activity that predates
  the account.
* `future-join-date`, `future-last-active`: dates
  after the audit date.
* `invalid-date`: a join or last active value that
  does not parse as a date.
* `invalid-messages`: a message count that is not a
  whole number, or below zero.
* `no-workspace-owner`: no active human owner in the
  export, so nobody in the list can change billing
  or workspace settings.
* `duplicate-column-name`: the same column name
  twice, so imports mapping by name silently pick
  one.
* `malformed-row`: more or fewer cells than the
  header, the sign of an unquoted delimiter shifting the
  columns. The row is skipped and reported.

Warnings:

* `inactive-paid`: a paid member last active more
  than `--inactive-days` days ago (default 90), with
  the monthly saving named when `--seat-cost` is
  given. Exactly at the limit is clean.
* `inactive-admin`: an admin or owner inactive past
  the same limit, dormant privilege nobody watches.
* `inactive-guest`: a guest inactive past the limit,
  or joined past the limit with no recorded
  activity.
* `long-lived-guest`: a guest account still open
  more than 365 days after joining.
* `external-member`: an email domain outside every
  `--own-domain` (subdomains of an own domain count
  as own), an external or shared-channel account to
  confirm still needs access.
* `duplicate-name`: the same name with different
  emails, so mentions and search cannot tell the
  accounts apart.
* `personal-email`: a personal free-mail domain such
  as gmail.com on a work workspace.
* `never-active`: joined more than 30 days ago with
  zero messages posted.
* `deactivated-member`: a deactivated account still
  in the export when billing is unknown, to confirm
  it holds no paid seat.
* `deactivated-admin`: a deactivated account still
  carrying an admin or owner role in the export.
* `billable-single-channel-guest`: a single-channel
  guest marked billable.
* `too-many-owners`: more active owners than both 3
  and 10% of the members.
* `too-many-admins`: more active admins and owners
  than both 5 and 20% of the members.
* `single-owner`: exactly one active owner for 10 or
  more members, a bus-factor risk.
* `account-type-case-variants`,
  `status-case-variants`, `role-case-variants`:
  values such as `Member` and `member` that differ
  only by case or punctuation, so filters split one
  value into several.
* `missing-display-name`, `missing-real-name`,
  `missing-name`: no display or real name, so
  mentions, search, and the member list cannot say
  who the account is.
* `unknown-account-type`, `missing-account-type`: a
  type matching no known Slack account kind, or no
  type or role at all.
* `unknown-status`, `missing-status`: a status
  matching no known member status, or no status.
* `whitespace-value`: leading or trailing whitespace
  in a name, email, type, or status, so exact-match
  filters miss the member.
* `empty-member`: a row blank in every column.
* `blank-column-name`: a column with no name, so
  imports and scripts cannot address it by name.

The health score is 100 minus (100 times errors plus
20 times warnings) divided by members, floored at 0.

## Judgment calls

* Inactivity is strictly more than `--inactive-days`:
  a member last active exactly 90 days ago at the
  default limit is not flagged, one day more is. The
  same limit judges guests, because one threshold is
  easier to defend in a cleanup meeting than two.
* Without a billing column, regular members are
  assumed paid and the finding says so, because that
  is how Slack bills them; but a deactivated member
  is never called billable on an assumption, only
  warned about until a billing export confirms it.
* A subdomain of an own domain counts as own, so
  `eu.example.com` is not external when `example.com`
  is given, while a lookalike such as
  `notexample.com` is.
* Bots are exempt from the missing email, personal
  email, missing name, and external checks, because
  app accounts legitimately have none of those; a
  bot with an admin role is still an error.
* Invited members are exempt from inactivity and
  never-active checks, because they have not arrived
  yet. Deactivated members are exempt from both too;
  their problem is the seat, not the silence.
* Owner and admin ceilings need both a floor and a
  share of the workspace, so five owners in a
  100-member workspace is cover, while five owners
  in a 40-member workspace is sprawl. Exactly one
  owner only warns from 10 members up.
* The estimated saving counts inactive paid seats
  and deactivated billable seats only, the two groups
  a deactivation definitely stops paying for. Guests
  and never-active members are on the cleanup list
  but not in the money number, because their billing
  depends on the plan.

## Development

```bash
python3 -m unittest discover -s tests
```

192 tests, standard library only.

## License

MIT. See [LICENSE](LICENSE).
