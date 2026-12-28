# Good first issues

Seeded issues for new contributors. File each one on GitHub with
the `good first issue` and `help wanted` labels.

## 1. Limit the per-member table with --top

Title: Add a --top flag to limit the per-member health table

Description: The per-member health table prints one
row for every member, riskiest first, so a workspace
with thousands of members buries the findings under
pages of zero-score rows. Add a `--top N` flag that
prints only the N riskiest rows of the table in text
mode, with a closing line naming how many members
were left out. The full table stays the default, the
JSON `per_record` list is unchanged, and the browser
demo is out of scope for this issue.

Difficulty: Easy

Acceptance criteria: the bundled sample run with
`--top 5` at `--as-of 2026-12-27 --own-domain
example.com --seat-cost 12.50` prints the same five
riskiest members as today plus a line naming the 35
members left out, and still reports 40 members, 17
errors, 29 warnings, and health 43; `--top 0` and a
negative value exit 2 with a clean usage error;
running without the flag on the three bundled
examples is byte-identical to today; tests cover the
limited, default, and bad value cases.

## 2. Support semicolon delimited exports

Title: Add a --delimiter flag for semicolon delimited exports

Description: A member file re-saved by a European
spreadsheet often arrives semicolon delimited,
because the comma is the decimal separator there.
The audit reads commas only, so such a file parses
as one wide column and every check misfires or is
skipped. Add a `--delimiter CHAR` flag that reads
the CSV with the named delimiter instead, so those
exports audit as the member list they are. Comma
stays the default, and the browser demo is out of
scope for this issue.

Difficulty: Easy

Acceptance criteria: a semicolon version of the
bundled sample audits with `--delimiter ';'` and
reports the same 40 members, 17 errors, 29 warnings,
and health 43 at `--as-of 2026-12-27 --own-domain
example.com --seat-cost 12.50`; a delimiter that is
not a single character exits 2 with a clean usage
error; running without the flag on the three bundled
examples is byte-identical to today; tests cover the
semicolon, default, and bad delimiter cases.

## 3. Read re-saved exports in other encodings

Title: Add an --encoding flag for latin-1 and windows-1252 exports

Description: The export is opened as UTF-8 only, so
a member file re-saved by a spreadsheet in latin-1
or windows-1252, which is how accented real names
often arrive from a European Excel, fails with a
decode error and cannot be audited at all. Add an
`--encoding NAME` flag that opens the CSV with the
named encoding instead, so those exports audit with
the names intact. UTF-8 with an optional byte order
mark stays the default.

Difficulty: Easy

Acceptance criteria: a latin-1 fixture with an
accented real name audits cleanly with
`--encoding latin-1` and the name prints intact; the
same fixture without the flag exits 2 with a clean
decode error instead of a traceback; an unknown
encoding name is a usage error with exit 2; running
without the flag on the three bundled examples is
byte-identical to today; tests cover the latin-1,
default and unknown cases.

## 4. Add a second-file diff mode

Title: Add a diff mode comparing two member exports

Description: Add a `--diff OLD.csv` flag that
compares two exports by user id, or email when both
files carry no id, and reports members added,
members removed, and members whose account type,
role, status, or billable state changed since the
old export. A monthly seat cleanup then answers
"who joined, who left, and did the deactivations
actually happen" without a spreadsheet VLOOKUP
session. The normal audit of the new file still
runs.

Difficulty: Medium

Acceptance criteria: diffing the sample against the
clean file lists the added and removed members; a
status change on a shared member is reported with
old and new values; JSON gains a `diff` block;
running without `--diff` is byte-identical to today;
tests cover added, removed, changed and unchanged.
