"""Slack member audit CLI.

Reads a Slack workspace member or analytics CSV
export (one row per member, as the member list,
workspace analytics, and Enterprise Grid exports
write it) and audits it for the seat and access rot
Slack itself never reports in one place: deactivated
or deleted members still sitting in a billable seat
export, paid members who have not been active for
months, guest accounts nobody remembered to remove,
external members from domains outside your own,
duplicate emails, duplicate names with different
emails, bots and apps holding admin or owner roles,
far more owners and admins than the workspace size
justifies, missing, invalid, and personal free-mail
emails, date contradictions, members who joined long
ago and never posted, account type and status values
filed in several cases, and missing display or real
names that break mentions and search.

Member list, analytics, and Enterprise Grid exports
do not agree on header names, so header aliases
detect every field: display name, real name, email,
account type, role, status, join date, last active,
messages posted, billable or seat fields, and user
id. Header matching is case-insensitive, and
underscores, hyphens, slashes, and parentheses fold
to spaces.

Checks that cannot apply to this export, because a
column is absent or no --own-domain was given, are
named as skipped in the report, so a narrow export
never reads as a clean full audit.

Each problem is a finding with a member label (the
real name, else the display name, else the email,
else the row number, or "workspace" for a whole-file
finding), a check code, a severity (error or
warning), and a message. Errors are contradictions
and badly recorded values; warnings are patterns
worth investigating. By default the run exits 1 when
any error is found; --strict also fails on warnings,
and --fail-on never makes the run report only.

A bad row is reported as a finding and skipped, so
one bad row never crashes the run.

Zero dependencies, Python 3.9 or newer, standard
library only.

Usage:
    python3 slack_member_doctor.py examples/sample.csv --as-of 2026-12-27 --own-domain example.com --seat-cost 12.50
    python3 slack_member_doctor.py members.csv --json --check
    python3 slack_member_doctor.py members.csv --inactive-days 60 --cleanup-out cleanup.csv
    cat members.csv | python3 slack_member_doctor.py -
"""

import argparse
import csv
import io
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

__version__ = "1.0.0"
VERSION = __version__

DEFAULT_INACTIVE_DAYS = 90
DEFAULT_MAX_EXAMPLES = 5
# A member who joined more than this many days ago
# and has posted zero messages never really arrived.
NEVER_ACTIVE_DAYS = 30
# A guest account still open after a year is an
# access leak even when it was used recently.
LONG_LIVED_GUEST_DAYS = 365
# Owner and admin ceilings: more owners than both
# this floor and this share of the workspace, or
# more admins and owners combined than both, is
# privilege sprawl rather than cover for holidays.
OWNER_FLOOR = 3
OWNER_SHARE = 0.10
ADMIN_FLOOR = 5
ADMIN_SHARE = 0.20
# Exactly one owner is only a bus-factor warning
# once the workspace is big enough to have cover.
SINGLE_OWNER_MIN_MEMBERS = 10

# Personal free-mail domains. One on a work workspace
# usually means a personal account holding company
# access, or a signup that bypassed single sign-on.
FREE_MAIL_DOMAINS = frozenset((
    "gmail.com", "googlemail.com", "yahoo.com",
    "yahoo.co.uk", "ymail.com", "hotmail.com",
    "hotmail.co.uk", "outlook.com", "live.com",
    "msn.com", "icloud.com", "me.com", "mac.com",
    "aol.com", "protonmail.com", "proton.me",
    "gmx.com", "gmx.net", "mail.com", "yandex.com",
    "zoho.com", "fastmail.com", "tutanota.com",
))

TRUE_WORDS = ("true", "yes", "y", "1", "checked", "x",
              "\u2713", "\u2714", "\u2611")
FALSE_WORDS = ("false", "no", "n", "0", "unchecked",
               "\u2610")

# Billable cell spellings. Enterprise Grid and
# billing exports write paid, billable, or a seat
# word; member lists re-saved by hand write yes/no.
BILLABLE_TRUE = ("yes", "true", "1", "paid",
                 "billable", "billed", "active seat",
                 "seat", "full", "pro", "business")
BILLABLE_FALSE = ("no", "false", "0", "free",
                  "unpaid", "not billable",
                  "non billable", "none", "-")

EMAIL_RE = re.compile(
    r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PLAIN_INT_RE = re.compile(r"^[+-]?\d+$")
GROUPED_INT_RE = re.compile(r"^[+-]?\d{1,3}(,\d{3})+$")

TIMESTAMP_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d/%b/%y %I:%M %p",
    "%d/%b/%Y %I:%M %p",
    "%d/%b/%y %H:%M",
    "%d/%b/%Y %H:%M",
    "%d/%b/%y",
    "%d/%b/%Y",
    "%d %b %Y %H:%M",
    "%d %b %Y",
    "%b %d %Y %I:%M %p",
    "%b %d %Y %H:%M",
    "%b %d %Y",
    "%B %d %Y %I:%M %p",
    "%B %d %Y",
    "%d %B %Y",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%d/%m/%Y %H:%M",
    "%m/%d/%Y %H:%M",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%m-%d-%Y",
    "%d.%m.%Y",
    "%Y.%m.%d",
)

# Canonical field -> accepted header spellings.
# Member list exports say Display Name and Account
# Type, analytics exports say Name, Last Active, and
# Messages Posted, and Enterprise Grid exports say
# User ID, Billing Status, and Date Joined. All of
# them land on the same fields here. A field may
# match several columns at once; the first non-empty
# scalar value wins.
FIELD_HEADERS = {
    "display_name": ("display name", "username",
                     "user name", "handle",
                     "slack handle", "display"),
    "real_name": ("real name", "full name",
                  "member name", "name", "member",
                  "user", "person"),
    "email": ("email", "email address", "e mail",
              "work email", "user email",
              "member email"),
    "account_type": ("account type", "type",
                     "member type", "user type",
                     "account", "membership type",
                     "membership"),
    "role": ("role", "roles", "workspace role",
             "permission", "permissions",
             "access level", "admin status"),
    "status": ("status", "account status",
               "member status", "user status",
               "state", "active status"),
    "joined": ("joined", "join date", "date joined",
               "joined date", "joined on",
               "created", "created at",
               "date created", "account created",
               "member since", "joined workspace"),
    "last_active": ("last active", "last activity",
                    "last active date",
                    "last seen", "last login",
                    "last signed in",
                    "most recent activity",
                    "last message", "active date"),
    "messages": ("messages", "messages posted",
                 "message count", "total messages",
                 "messages sent", "posts",
                 "number of messages"),
    "billable": ("billable", "billing status",
                 "billing", "seat", "seat type",
                 "paid", "is billable",
                 "billable seat", "plan seat",
                 "license", "licence"),
    "user_id": ("user id", "member id", "id",
                "slack id", "account id",
                "user key"),
    "is_bot": ("is bot", "bot", "is app", "app",
               "is integration"),
    "is_guest": ("is guest", "guest",
                 "is restricted", "restricted"),
    "is_admin": ("is admin", "admin"),
    "is_owner": ("is owner", "owner",
                 "is primary owner"),
    "is_external": ("is external", "external",
                    "is shared", "shared channel"),
}

# Checks switched off when a field is absent, named
# for the skipped-checks note in the report.
SKIPPED_BY_FIELD = (
    ("email", "email checks (no Email column)"),
    ("account_type",
     "account type checks (no Account Type column)"),
    ("status", "status checks (no Status column)"),
    ("joined", "join date checks (no Joined or "
               "Date Joined column)"),
    ("last_active",
     "inactivity checks (no Last Active column)"),
    ("messages",
     "never-active checks (no Messages Posted "
     "column)"),
    ("billable",
     "billable seat checks (no Billable or Billing "
     "Status column; regular members are assumed "
     "paid)"),
    ("user_id", "duplicate user id checks "
                "(no User ID column)"),
    ("display_name",
     "missing display name checks (no Display Name "
     "column)"),
    ("real_name",
     "missing real name checks (no Real Name or "
     "Name column)"),
)

# Status words, matched on the folded status text.
DEACTIVATED_WORDS = ("deactivated", "deleted",
                     "disabled", "suspended",
                     "removed", "terminated",
                     "archived")
INVITED_WORDS = ("invited", "pending", "invite")
ACTIVE_WORDS = ("active", "enabled", "current",
                "confirmed")
KNOWN_STATUS_WORDS = (DEACTIVATED_WORDS + INVITED_WORDS
                      + ACTIVE_WORDS + ("inactive",))
KNOWN_TYPE_WORDS = ("owner", "admin", "member",
                    "guest", "bot", "app",
                    "integration", "workflow",
                    "external", "shared", "regular",
                    "full", "restricted", "connect",
                    "primary", "single channel",
                    "multi channel", "multichannel",
                    "singlechannel")


class Finding:
    """One audit finding for one member.

    record is the member label (real name, else
    display name, else email, else the row number, or
    "workspace" for a whole-file finding); code is
    the check code, for example "inactive-paid".
    """

    def __init__(self, record, code, severity, message,
                 line=None):
        self.record = record
        self.code = code
        self.severity = severity
        self.message = message
        self.line = line

    def as_dict(self):
        """Return the finding as a plain dict."""
        return {"record": self.record, "code": self.code,
                "severity": self.severity,
                "message": self.message}

    def __str__(self):
        return "%s [%s] %s: %s" % (self.severity.upper(),
                                   self.code, self.record,
                                   self.message)


def parse_timestamp(text):
    """Parse a timestamp string into an aware datetime, or None.

    Accepts ISO 8601 with or without a timezone (a
    trailing Z is handled) plus the date forms Slack
    exports and spreadsheet round trips produce, such
    as December 27, 2026 and 27/12/2026. A naive
    timestamp is read as UTC. Returns None for an
    empty string or a value that matches no known
    format, so callers can report it instead of
    crashing.
    """
    if text is None:
        return None
    text = text.strip()
    if not text:
        return None
    candidate = text.replace(",", " ")
    candidate = " ".join(candidate.split())
    iso_candidate = text
    if iso_candidate.endswith(("Z", "z")):
        iso_candidate = iso_candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError:
        parsed = None
    if parsed is None:
        for fmt in TIMESTAMP_FORMATS:
            try:
                parsed = datetime.strptime(candidate, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def normalize_header(name):
    """Fold a header name for alias matching."""
    folded = re.sub(r"[^a-z0-9]+", " ",
                    (name or "").strip().lower())
    return " ".join(folded.split())


def normalize_value(text):
    """Fold a value for duplicate comparison."""
    folded = re.sub(r"[^a-z0-9]+", " ",
                    (text or "").strip().lower())
    return " ".join(folded.split())


def fold_label(text):
    """Fold a type, role, or status label for matching."""
    return normalize_value(text)


def is_valid_email(text):
    """Return True when text is a plain email address."""
    return bool(EMAIL_RE.match((text or "").strip()))


def email_domain(text):
    """Return the lowercased domain of an email, or ''."""
    text = (text or "").strip().lower()
    if "@" not in text:
        return ""
    return text.rsplit("@", 1)[1].strip().strip(".")


def is_free_mail(text):
    """Return True for a personal free-mail address."""
    return email_domain(text) in FREE_MAIL_DOMAINS


def normalize_domain(text):
    """Fold an --own-domain value to a bare domain."""
    domain = (text or "").strip().lower()
    domain = domain.lstrip("@")
    if "://" in domain:
        domain = domain.split("://", 1)[1]
    domain = domain.split("/", 1)[0]
    if domain.startswith("www."):
        domain = domain[4:]
    return domain.strip(".")


def domain_is_own(domain, own_domains):
    """Return True when domain is an own domain or below one."""
    domain = normalize_domain(domain)
    if not domain:
        return False
    for own in own_domains:
        own = normalize_domain(own)
        if domain == own or domain.endswith("." + own):
            return True
    return False


def parse_bool_word(text):
    """Parse a yes/no cell into True, False, or None."""
    folded = fold_label(text)
    if folded in TRUE_WORDS:
        return True
    if folded in FALSE_WORDS:
        return False
    return None


def parse_billable(text):
    """Parse a billable cell into True, False, or None."""
    folded = fold_label(text)
    if not folded:
        return None
    if folded in BILLABLE_TRUE:
        return True
    if folded in BILLABLE_FALSE:
        return False
    if "not billable" in folded or "non billable" in folded:
        return False
    if "billable" in folded or "paid" in folded:
        return True
    if folded.startswith("free"):
        return False
    return None


def parse_count(text):
    """Parse a messages cell into an int, or None.

    Accepts plain integers and thousands-grouped
    integers such as 1,234. Returns None for blank,
    text, decimals, and anything else, so callers can
    report it instead of guessing.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    if PLAIN_INT_RE.match(cleaned):
        return int(cleaned)
    if GROUPED_INT_RE.match(cleaned):
        return int(cleaned.replace(",", ""))
    return None


def classify_status(text):
    """Classify a status label.

    Returns "deactivated", "invited", "active",
    "inactive", "unknown", or "" for a blank cell.
    Deactivated words win first, so "Deactivated"
    never reads as active through its substring.
    """
    folded = fold_label(text)
    if not folded:
        return ""
    for word in DEACTIVATED_WORDS:
        if word in folded:
            return "deactivated"
    for word in INVITED_WORDS:
        if word in folded:
            return "invited"
    if "inactive" in folded:
        return "inactive"
    for word in ACTIVE_WORDS:
        if word in folded:
            return "active"
    return "unknown"


def classify_member(account_type, role, flags=None):
    """Classify a member from type, role, and flag columns.

    flags is an optional dict of boolean columns such
    as is_bot and is_guest. Returns a dict of booleans:
    owner, admin, guest, single_channel_guest,
    multi_channel_guest, bot, external, member.
    Owner implies admin. A plain member with no other
    signal reads as member True.
    """
    combined = fold_label("%s %s" % (account_type or "",
                                     role or ""))
    flags = flags or {}
    bot = bool(flags.get("is_bot")) or any(
        word in combined for word in
        ("bot", "app", "integration", "workflow"))
    guest = bool(flags.get("is_guest")) or "guest" in combined \
        or "restricted" in combined
    single = guest and ("single" in combined)
    multi = guest and ("multi" in combined)
    owner = bool(flags.get("is_owner")) or "owner" in combined
    admin = bool(flags.get("is_admin")) or owner \
        or "admin" in combined
    external = bool(flags.get("is_external")) or any(
        word in combined for word in
        ("external", "shared", "connect"))
    member = not (bot or guest) and (
        "member" in combined or "regular" in combined
        or "full" in combined or admin or owner
        or not combined)
    return {
        "owner": owner,
        "admin": admin,
        "guest": guest,
        "single_channel_guest": single,
        "multi_channel_guest": multi,
        "bot": bot,
        "external": external,
        "member": member,
    }


def is_known_type(account_type, role):
    """Return True when a type or role label is recognized.

    The account type is judged on its own when present,
    so a known role such as Member never masks an
    unknown type such as Superuser.
    """
    label = fold_label(account_type) or fold_label(role)
    if not label:
        return False
    return any(word in label
               for word in KNOWN_TYPE_WORDS)


def format_money(amount):
    """Format a Decimal amount with two places."""
    return "%.2f" % amount


def default_opts():
    """Return the default audit options."""
    return {
        "inactive_days": DEFAULT_INACTIVE_DAYS,
        "seat_cost": None,
        "own_domains": [],
        "max_examples": DEFAULT_MAX_EXAMPLES,
        "verbose": False,
    }


def _field_columns(header):
    """Map canonical fields to column indexes for a header row."""
    normalized = [normalize_header(name) for name in header]
    columns = {}
    for field, spellings in FIELD_HEADERS.items():
        indexes = []
        for spelling in spellings:
            indexes.extend(
                index for index, name in enumerate(normalized)
                if name == spelling)
        if indexes:
            columns[field] = sorted(set(indexes))
    return columns, normalized


def parse_csv_text(text, as_of, opts=None, delimiter=","):
    """Parse CSV text and return (records, findings)."""
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    return _parse_reader(reader, "<text>", as_of, opts)


def parse_csv(path, as_of, opts=None, delimiter=","):
    """Parse a Slack member CSV export.

    Returns (records, findings). Rows with the wrong
    number of fields are reported and skipped, never
    a crash. A UTF-8 BOM header is handled. The path
    "-" reads from stdin.
    """
    if path == "-":
        reader = csv.reader(sys.stdin, delimiter=delimiter)
        return _parse_reader(reader, "stdin", as_of, opts)
    try:
        handle = open(path, newline="",
                      encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError("cannot read %s: %s" % (path, exc))
    with handle:
        reader = csv.reader(handle, delimiter=delimiter)
        return _parse_reader(reader, path, as_of, opts)


def _parse_reader(reader, source, as_of, opts):
    """Parse rows from a csv reader into records and findings."""
    if opts is None:
        opts = default_opts()
    findings = []
    records = []
    try:
        header = next(reader)
    except StopIteration:
        raise ValueError("%s is empty, no header row found"
                         % source)
    except csv.Error as exc:
        raise ValueError("%s is not a readable CSV file: %s"
                         % (source, exc))
    header = [name.strip().lstrip("\ufeff")
              for name in header]
    if not header or all(not name for name in header):
        raise ValueError(
            "%s has no header row, so it does not look "
            "like a Slack member export" % source)
    columns, _ = _field_columns(header)
    # Header hygiene: a duplicated or blank column
    # name makes every downstream mapping guesswork.
    seen_headers = {}
    for index, name in enumerate(header):
        if not name:
            findings.append(Finding(
                "workspace", "blank-column-name", "warning",
                "column %d has a blank name, so imports "
                "and scripts cannot address it by name"
                % (index + 1)))
            continue
        key = normalize_header(name)
        if key in seen_headers:
            findings.append(Finding(
                "workspace", "duplicate-column-name",
                "error",
                "column name %r appears more than once "
                "(columns %d and %d), so imports mapping "
                "by name will silently pick one"
                % (name, seen_headers[key] + 1, index + 1)))
        else:
            seen_headers[key] = index

    def cell(row, field):
        """First non-empty scalar value across repeats."""
        for index in columns.get(field, []):
            value = row[index].strip()
            if value:
                return value
        return ""

    for line_number, row in enumerate(reader, start=2):
        if not row:
            continue
        if len(row) != len(header):
            findings.append(Finding(
                "row %d" % line_number, "malformed-row",
                "error",
                "row has %d fields but the header has %d, "
                "so the row was skipped"
                % (len(row), len(header)),
                line=line_number))
            continue
        display_name = cell(row, "display_name")
        real_name = cell(row, "real_name")
        email = cell(row, "email")
        label = (real_name or display_name or email
                 or "row %d" % line_number)
        flags = {}
        for flag in ("is_bot", "is_guest", "is_admin",
                     "is_owner", "is_external"):
            raw = cell(row, flag)
            flags[flag] = parse_bool_word(raw) is True
        account_type = cell(row, "account_type")
        role = cell(row, "role")
        status = cell(row, "status")
        record = {
            "label": label,
            "display_name": display_name,
            "real_name": real_name,
            "email": email,
            "account_type": account_type,
            "role": role,
            "status": status,
            "status_class": classify_status(status),
            "joined_raw": cell(row, "joined"),
            "last_active_raw": cell(row, "last_active"),
            "messages_raw": cell(row, "messages"),
            "billable_raw": cell(row, "billable"),
            "user_id": cell(row, "user_id"),
            "flags": flags,
            "kind": classify_member(account_type, role,
                                    flags),
            "headers": header,
            "values": row,
            "line": line_number,
            "cleanup_reasons": [],
        }
        for field in FIELD_HEADERS:
            record["has_%s_column" % field] = \
                field in columns
        records.append(record)
    return records, findings


def _is_empty_record(record):
    """Return True when every cell in the row is blank."""
    return all(not value.strip()
               for value in record["values"])


def _paid_state(record):
    """Return (paid, assumed) for a record.

    paid is True, False, or None when unknown.
    assumed is True when there is no billable column
    and a regular member, admin, owner, or
    multi-channel guest is read as a paid seat, the
    way Slack bills those accounts. Single-channel
    guests and bots read as unpaid in that case.
    """
    if record["has_billable_column"]:
        return parse_billable(record["billable_raw"]), False
    kind = record["kind"]
    if kind["bot"] or kind["single_channel_guest"]:
        return False, True
    if kind["guest"] and not kind["multi_channel_guest"]:
        return None, True
    return True, True


def _variant_findings(add, label, field_name, values):
    """Flag values that differ only by case or punctuation."""
    by_folded = defaultdict(set)
    for value in values:
        if value:
            by_folded[normalize_value(value)].add(value)
    for folded in sorted(by_folded):
        spellings = sorted(by_folded[folded])
        if len(spellings) > 1:
            add(label, "%s-case-variants" % field_name,
                "warning",
                "%s values %s differ only by case or "
                "punctuation, so filters and grouped "
                "reports split one value into several"
                % (field_name.replace("-", " "),
                   ", ".join(repr(item)
                             for item in spellings)))


def audit(records, as_of, opts=None):
    """Audit parsed records and return findings."""
    if opts is None:
        opts = default_opts()
    findings = []
    if not records:
        return findings
    header = records[0]["headers"]
    columns, _ = _field_columns(header)
    own_domains = [normalize_domain(item) for item in
                   opts.get("own_domains") or []]
    own_domains = [item for item in own_domains if item]
    inactive_days = opts["inactive_days"]
    seat_cost = opts.get("seat_cost")

    skipped = []
    for field, note in SKIPPED_BY_FIELD:
        if field not in columns:
            skipped.append(note)
    if not own_domains:
        skipped.append(
            "external domain checks (no --own-domain "
            "given)")
    if seat_cost is None:
        skipped.append(
            "seat saving estimate (no --seat-cost given)")
    records[0]["skipped_checks"] = skipped
    for record in records:
        record["cleanup_reasons"] = []

    def add(record, code, severity, message):
        if isinstance(record, dict):
            findings.append(Finding(
                record["label"], code, severity, message,
                line=record["line"]))
        else:
            findings.append(Finding(
                record, code, severity, message))

    def cleanup(record, reason):
        if reason not in record["cleanup_reasons"]:
            record["cleanup_reasons"].append(reason)

    live = [record for record in records
            if not _is_empty_record(record)]
    for record in records:
        if _is_empty_record(record):
            add(record, "empty-member", "warning",
                "row is blank in every column, a ghost "
                "member inflating the count")

    # Duplicate full rows, emails, ids, and names.
    seen_rows = {}
    seen_emails = {}
    seen_ids = {}
    names_to_emails = defaultdict(set)
    names_to_records = defaultdict(list)
    for record in live:
        row_key = tuple(value.strip()
                        for value in record["values"])
        if row_key in seen_rows:
            add(record, "duplicate-row", "error",
                "row is identical in every column to "
                "line %d, the classic double export or "
                "double import" % seen_rows[row_key])
        else:
            seen_rows[row_key] = record["line"]
        email_key = record["email"].strip().lower()
        if email_key:
            if email_key in seen_emails:
                add(record, "duplicate-email", "error",
                    "email %s also appears on line %d, so "
                    "one person holds two accounts or "
                    "two people share one address"
                    % (record["email"],
                       seen_emails[email_key]))
                cleanup(record, "duplicate email")
            else:
                seen_emails[email_key] = record["line"]
        user_id = record["user_id"].strip()
        if user_id:
            if user_id in seen_ids:
                add(record, "duplicate-user-id", "error",
                    "user id %s also appears on line %d, "
                    "so a sync keyed on the id merges "
                    "the two rows into one"
                    % (user_id, seen_ids[user_id]))
            else:
                seen_ids[user_id] = record["line"]
        name = record["real_name"] or record["display_name"]
        name_key = normalize_value(name)
        if name_key and email_key:
            names_to_emails[name_key].add(email_key)
            names_to_records[name_key].append(record)
    for name_key in sorted(names_to_emails):
        emails = names_to_emails[name_key]
        if len(emails) > 1:
            group = names_to_records[name_key]
            add(group[0], "duplicate-name", "warning",
                "name %r appears with %d different "
                "emails (%s), so mentions and search "
                "cannot tell the accounts apart"
                % (group[0]["real_name"]
                   or group[0]["display_name"],
                   len(emails),
                   ", ".join(sorted(emails))))

    human_owners = 0
    human_admins = 0
    for record in live:
        kind = record["kind"]
        if kind["bot"]:
            continue
        if record["status_class"] == "deactivated":
            continue
        if kind["owner"]:
            human_owners += 1
        if kind["admin"]:
            human_admins += 1

    for record in live:
        kind = record["kind"]
        status_class = record["status_class"]
        deactivated = status_class == "deactivated"
        invited = status_class == "invited"
        paid, paid_assumed = _paid_state(record)
        joined = parse_timestamp(record["joined_raw"])
        last_active = parse_timestamp(
            record["last_active_raw"])
        messages = parse_count(record["messages_raw"])
        joined_days = ((as_of - joined).days
                       if joined else None)
        inactive_for = ((as_of - last_active).days
                        if last_active else None)

        # Names.
        if record["has_display_name_column"] \
                and not record["display_name"] \
                and not kind["bot"]:
            add(record, "missing-display-name", "warning",
                "no display name, so mentions and search "
                "fall back to whatever Slack invents")
        if record["has_real_name_column"] \
                and not record["real_name"] \
                and not kind["bot"]:
            add(record, "missing-real-name", "warning",
                "no real name, so the member list cannot "
                "say who this account belongs to")
        if not record["has_display_name_column"] \
                and not record["has_real_name_column"] \
                and not record["email"]:
            add(record, "missing-name", "warning",
                "no name or email column value, so this "
                "row cannot be identified at all")

        # Email.
        if record["has_email_column"]:
            if not record["email"]:
                if not kind["bot"]:
                    add(record, "missing-email", "error",
                        "no email address, so password "
                        "resets, invites, and single "
                        "sign-on have nothing to match")
            elif not is_valid_email(record["email"]):
                add(record, "invalid-email", "error",
                    "email %r is not a valid email "
                    "address" % record["email"])
            elif is_free_mail(record["email"]) \
                    and not kind["bot"]:
                add(record, "personal-email", "warning",
                    "email %s is on a personal free-mail "
                    "domain, so a personal account may "
                    "hold workspace access"
                    % record["email"])

        # External domains.
        if own_domains and record["email"] \
                and is_valid_email(record["email"]) \
                and not kind["bot"] and not deactivated:
            domain = email_domain(record["email"])
            if not domain_is_own(domain, own_domains):
                add(record, "external-member", "warning",
                    "email domain %s is outside the own "
                    "domains (%s), an external or "
                    "shared-channel account to confirm "
                    "still needs access"
                    % (domain, ", ".join(own_domains)))
                if kind["guest"] or kind["external"]:
                    cleanup(record,
                            "external guest account")

        # Type and status sanity.
        if (record["account_type"] or record["role"]) \
                and not is_known_type(
                    record["account_type"], record["role"]):
            add(record, "unknown-account-type", "warning",
                "account type %r and role %r match no "
                "known Slack account kind, so seat and "
                "access rules cannot be applied to it"
                % (record["account_type"], record["role"]))
        if not record["account_type"] and not record["role"] \
                and (record["has_account_type_column"]
                     or record["has_role_column"]):
            add(record, "missing-account-type", "warning",
                "no account type or role, so nobody can "
                "tell what access this account holds")
        if record["status"] and status_class == "unknown":
            add(record, "unknown-status", "warning",
                "status %r matches no known member "
                "status, so active and deactivated "
                "filters will both miss this row"
                % record["status"])
        if not record["status"] \
                and record["has_status_column"]:
            add(record, "missing-status", "warning",
                "no status, so nobody can tell whether "
                "this account is active or deactivated")

        # Bots, apps, and guests with privilege.
        if kind["bot"] and kind["admin"]:
            add(record, "bot-admin", "error",
                "bot or app account holds an admin or "
                "owner role, so a leaked app token "
                "carries workspace-wide power")
            cleanup(record, "bot or app with admin role")
        if kind["guest"] and kind["admin"] \
                and not kind["bot"]:
            add(record, "guest-admin", "error",
                "guest account holds an admin or owner "
                "role, far more access than a guest "
                "should ever carry")
            cleanup(record, "guest with admin role")

        # Deactivated members and billing.
        if deactivated:
            if record["has_billable_column"] \
                    and paid is True:
                add(record, "deactivated-billable",
                    "error",
                    "status is %r but the account is "
                    "still in the billable seat export, "
                    "so the workspace may be paying for "
                    "a seat nobody can use"
                    % record["status"])
                cleanup(record,
                        "deactivated but billable")
            elif paid is not False:
                add(record, "deactivated-member",
                    "warning",
                    "status is %r and the account is "
                    "still in the member export; confirm "
                    "it is not holding a paid seat"
                    % record["status"])
                cleanup(record, "deactivated member")
            if kind["admin"] and not kind["bot"]:
                add(record, "deactivated-admin", "warning",
                    "deactivated account still carries "
                    "an admin or owner role in the "
                    "export, stale privilege to strip "
                    "before any reactivation")

        # Billable single-channel guests.
        if kind["single_channel_guest"] and paid is True \
                and record["has_billable_column"] \
                and not deactivated:
            add(record, "billable-single-channel-guest",
                "warning",
                "single-channel guest is marked "
                "billable, so check the seat is really "
                "meant to be paid")

        # Dates.
        if record["joined_raw"] and joined is None:
            add(record, "invalid-date", "error",
                "join date %r does not parse as a date"
                % record["joined_raw"])
        if record["last_active_raw"] \
                and last_active is None:
            add(record, "invalid-date", "error",
                "last active date %r does not parse "
                "as a date" % record["last_active_raw"])
        if joined and joined > as_of:
            add(record, "future-join-date", "error",
                "join date %s is after the audit date "
                "%s, so the account joins in the future"
                % (joined.strftime("%Y-%m-%d"),
                   as_of.strftime("%Y-%m-%d")))
        if last_active and last_active > as_of:
            add(record, "future-last-active", "error",
                "last active date %s is after the "
                "audit date %s"
                % (last_active.strftime("%Y-%m-%d"),
                   as_of.strftime("%Y-%m-%d")))
        if joined and last_active \
                and last_active < joined:
            add(record, "last-active-before-join",
                "error",
                "last active %s is before the join "
                "date %s, so the activity predates "
                "the account"
                % (last_active.strftime("%Y-%m-%d"),
                   joined.strftime("%Y-%m-%d")))

        # Messages.
        if record["messages_raw"] and messages is None:
            add(record, "invalid-messages", "error",
                "messages posted %r is not a whole "
                "number" % record["messages_raw"])
        elif messages is not None and messages < 0:
            add(record, "invalid-messages", "error",
                "messages posted is %d, below zero"
                % messages)

        active_human = (not kind["bot"]
                        and not deactivated
                        and not invited)

        # Inactive paid members.
        if active_human and not kind["guest"] \
                and paid is True \
                and inactive_for is not None \
                and inactive_for > inactive_days:
            saving = ""
            if seat_cost is not None:
                saving = ("; deactivating saves about "
                          "%s a month at the given seat "
                          "cost" % format_money(seat_cost))
            assumed = (" (assumed paid, no billing "
                       "column)" if paid_assumed else "")
            add(record, "inactive-paid", "warning",
                "paid member%s last active %d days "
                "ago, over the %d day limit%s"
                % (assumed, inactive_for, inactive_days,
                   saving))
            cleanup(record,
                    "paid member inactive %d days"
                    % inactive_for)
            if kind["admin"]:
                add(record, "inactive-admin", "warning",
                    "admin or owner last active %d days "
                    "ago, dormant privilege nobody is "
                    "watching" % inactive_for)

        # Guests: inactive, old, or both.
        if active_human and kind["guest"]:
            guest_inactive = (
                inactive_for is not None
                and inactive_for > inactive_days)
            guest_old_no_activity = (
                last_active is None
                and joined_days is not None
                and joined_days > inactive_days)
            if guest_inactive or guest_old_no_activity:
                detail = (
                    "last active %d days ago"
                    % inactive_for if guest_inactive
                    else "joined %d days ago with no "
                         "recorded activity"
                         % joined_days)
                add(record, "inactive-guest", "warning",
                    "guest account %s, over the %d day "
                    "limit; guest access nobody uses is "
                    "an access leak" % (detail,
                                        inactive_days))
                cleanup(record, "inactive guest account")
            if joined_days is not None \
                    and joined_days > LONG_LIVED_GUEST_DAYS:
                add(record, "long-lived-guest", "warning",
                    "guest account joined %d days ago "
                    "and is still open, over a year of "
                    "guest access to re-justify"
                    % joined_days)
                cleanup(record,
                        "guest account over a year old")

        # Never really arrived.
        if active_human and not kind["guest"] \
                and messages == 0 \
                and joined_days is not None \
                and joined_days > NEVER_ACTIVE_DAYS:
            add(record, "never-active", "warning",
                "joined %d days ago and has posted "
                "zero messages, a seat that never "
                "really arrived" % joined_days)
            cleanup(record,
                    "joined %d days ago, zero messages"
                    % joined_days)

        # Whitespace that breaks exact-match filters.
        for field, value in (
                ("display name", record["display_name"]),
                ("real name", record["real_name"]),
                ("email", record["email"]),
                ("account type", record["account_type"]),
                ("status", record["status"])):
            raw_indexes = columns.get(
                field.replace(" ", "_"), [])
            for index in raw_indexes:
                raw = record["values"][index]
                if raw and raw != raw.strip():
                    add(record, "whitespace-value",
                        "warning",
                        "%s %r has leading or trailing "
                        "whitespace, so exact-match "
                        "filters miss this member"
                        % (field, raw))
                    break

    # Whole-workspace privilege checks.
    member_count = len(live)
    if member_count:
        has_role_data = bool(
            columns.get("account_type")
            or columns.get("role")
            or columns.get("is_owner")
            or columns.get("is_admin"))
        if has_role_data and human_owners == 0:
            add("workspace", "no-workspace-owner", "error",
                "no active human owner in the export, "
                "so nobody in this list can change "
                "billing, owners, or workspace settings")
        if human_owners == 1 \
                and member_count >= SINGLE_OWNER_MIN_MEMBERS:
            add("workspace", "single-owner", "warning",
                "exactly one active owner for %d "
                "members, so one departure or lockout "
                "strands the workspace" % member_count)
        if human_owners > OWNER_FLOOR \
                and human_owners > OWNER_SHARE * member_count:
            add("workspace", "too-many-owners", "warning",
                "%d active owners for %d members, over "
                "both the %d owner floor and %d%% of "
                "the workspace; owners can delete the "
                "workspace and change billing"
                % (human_owners, member_count,
                   OWNER_FLOOR, int(OWNER_SHARE * 100)))
        if human_admins > ADMIN_FLOOR \
                and human_admins > ADMIN_SHARE * member_count:
            add("workspace", "too-many-admins", "warning",
                "%d active admins and owners for %d "
                "members, over both the %d admin floor "
                "and %d%% of the workspace; privilege "
                "sprawl widens every incident"
                % (human_admins, member_count,
                   ADMIN_FLOOR, int(ADMIN_SHARE * 100)))

    _variant_findings(
        add, "workspace", "account-type",
        [record["account_type"] for record in live])
    _variant_findings(
        add, "workspace", "status",
        [record["status"] for record in live])
    _variant_findings(
        add, "workspace", "role",
        [record["role"] for record in live])
    return findings


def risk_level(score):
    """Return the risk level for a per-member risk score."""
    if score >= 20:
        return "HIGH"
    if score >= 6:
        return "MEDIUM"
    return "LOW"


def cleanup_candidates(records):
    """Return records with cleanup reasons, in row order."""
    return [record for record in records
            if record.get("cleanup_reasons")]


def summarize(records, findings, as_of, opts=None):
    """Return the summary counts for records and findings."""
    if opts is None:
        opts = default_opts()
    errors = [item for item in findings
              if item.severity == "error"]
    warnings = [item for item in findings
                if item.severity == "warning"]
    by_line = defaultdict(lambda: [0, 0])
    for item in findings:
        if item.line is None:
            continue
        if item.severity == "error":
            by_line[item.line][0] += 1
        else:
            by_line[item.line][1] += 1

    per_record = []
    for record in records:
        record_errors, record_warnings = by_line[record["line"]]
        score = 10 * record_errors + 3 * record_warnings
        per_record.append({
            "record": record["label"],
            "errors": record_errors,
            "warnings": record_warnings,
            "score": score,
            "risk": risk_level(score),
        })
    per_record.sort(key=lambda entry: (-entry["score"],
                                       entry["record"]))

    header = records[0]["headers"] if records else []

    def count_code(code):
        return sum(1 for item in findings if item.code == code)

    skipped = (records[0].get("skipped_checks", [])
               if records else [])
    denom = max(len(records), 1)
    health = max(
        0, 100 - (100 * len(errors)
                  + 20 * len(warnings)) // denom)
    by_code = Counter(item.code for item in findings)

    def count_kind(key):
        return sum(1 for record in records
                   if record["kind"][key]
                   and not _is_empty_record(record))

    deactivated = sum(
        1 for record in records
        if record["status_class"] == "deactivated")
    billable = sum(
        1 for record in records
        if _paid_state(record)[0] is True
        and not _is_empty_record(record))
    candidates = cleanup_candidates(records)
    seat_cost = opts.get("seat_cost")
    saving_seats = (count_code("inactive-paid")
                    + count_code("deactivated-billable"))
    monthly_saving = None
    annual_saving = None
    if seat_cost is not None:
        monthly_saving = format_money(
            seat_cost * saving_seats)
        annual_saving = format_money(
            seat_cost * saving_seats * 12)
    return {
        "records": len(records),
        "members": len(records),
        "columns": len(header),
        "active_members": sum(
            1 for record in records
            if record["status_class"] in ("active", "")
            and not _is_empty_record(record)),
        "deactivated_members": deactivated,
        "guests": count_kind("guest"),
        "bots": count_kind("bot"),
        "external_members": count_kind("external"),
        "owners": sum(
            1 for record in records
            if record["kind"]["owner"]
            and not record["kind"]["bot"]
            and record["status_class"] != "deactivated"),
        "admins": sum(
            1 for record in records
            if record["kind"]["admin"]
            and not record["kind"]["bot"]
            and record["status_class"] != "deactivated"),
        "billable_seats": billable,
        "findings": len(findings),
        "errors": len(errors),
        "warnings": len(warnings),
        "health_score": health,
        "deactivated_billable":
            count_code("deactivated-billable"),
        "inactive_paid": count_code("inactive-paid"),
        "inactive_guests": count_code("inactive-guest"),
        "external_outside_domain":
            count_code("external-member"),
        "duplicate_emails": count_code("duplicate-email"),
        "duplicate_names": count_code("duplicate-name"),
        "bot_admins": count_code("bot-admin"),
        "never_active": count_code("never-active"),
        "missing_emails": count_code("missing-email"),
        "invalid_emails": count_code("invalid-email"),
        "personal_emails": count_code("personal-email"),
        "cleanup_candidates": len(candidates),
        "saving_seats": saving_seats,
        "seat_cost": (format_money(seat_cost)
                      if seat_cost is not None else None),
        "estimated_monthly_saving": monthly_saving,
        "estimated_annual_saving": annual_saving,
        "own_domains": [normalize_domain(item) for item in
                        opts.get("own_domains") or []],
        "inactive_days": opts["inactive_days"],
        "skipped_checks": skipped,
        "findings_by_code": dict(sorted(
            by_code.items(),
            key=lambda item: (-item[1], item[0]))),
        "per_record": per_record,
    }


def render_text(summary, findings, opts, as_of):
    """Render the text report."""
    lines = []
    lines.append("slack-member-doctor %s" % VERSION)
    lines.append("Members: %d  Columns: %d"
                 % (summary["members"],
                    summary["columns"]))
    own = ", ".join(summary["own_domains"]) or "not given"
    lines.append(
        "Audit date: %s  Inactive after: %d days  "
        "Own domains: %s"
        % (as_of.strftime("%Y-%m-%d %H:%M"),
           opts["inactive_days"], own))
    if summary["seat_cost"] is not None:
        lines.append(
            "Seat cost: %s a month  Estimated saving: "
            "%s a month (%s a year) from %d seats"
            % (summary["seat_cost"],
               summary["estimated_monthly_saving"],
               summary["estimated_annual_saving"],
               summary["saving_seats"]))
    lines.append("Health score: %d/100"
                 % summary["health_score"])
    lines.append(
        "Errors: %d  Warnings: %d  Active: %d  "
        "Deactivated: %d  Guests: %d  Bots and apps: %d"
        % (summary["errors"], summary["warnings"],
           summary["active_members"],
           summary["deactivated_members"],
           summary["guests"], summary["bots"]))
    lines.append(
        "Owners: %d  Admins and owners: %d  "
        "Billable seats: %d  Cleanup candidates: %d"
        % (summary["owners"], summary["admins"],
           summary["billable_seats"],
           summary["cleanup_candidates"]))
    lines.append(
        "Deactivated billable: %d  Inactive paid: %d  "
        "Inactive guests: %d  External outside own "
        "domains: %d"
        % (summary["deactivated_billable"],
           summary["inactive_paid"],
           summary["inactive_guests"],
           summary["external_outside_domain"]))
    lines.append(
        "Duplicate emails: %d  Duplicate names: %d  "
        "Bots with admin: %d  Never active: %d"
        % (summary["duplicate_emails"],
           summary["duplicate_names"],
           summary["bot_admins"],
           summary["never_active"]))
    lines.append(
        "Missing emails: %d  Invalid emails: %d  "
        "Personal emails: %d"
        % (summary["missing_emails"],
           summary["invalid_emails"],
           summary["personal_emails"]))
    if summary["skipped_checks"]:
        lines.append("Skipped checks (no matching column): %s"
                     % "; ".join(summary["skipped_checks"]))
    lines.append("")
    lines.append("Per-member health table (riskiest first):")
    lines.append("%-32s %6s %8s %5s %-6s"
                 % ("member", "errors", "warnings",
                    "score", "risk"))
    for entry in summary["per_record"]:
        lines.append("%-32s %6d %8d %5d %-6s"
                     % (entry["record"][:32],
                        entry["errors"], entry["warnings"],
                        entry["score"], entry["risk"]))
    if findings:
        lines.append("")
        lines.append("Findings by code:")
        for code, count in \
                summary["findings_by_code"].items():
            lines.append("  %s x%d" % (code, count))
        lines.append("")
        lines.append("Findings:")
        grouped = defaultdict(list)
        for item in findings:
            grouped[(item.severity, item.code)].append(item)
        for (severity, code), group in sorted(
                grouped.items(),
                key=lambda kv: (
                    0 if kv[0][0] == "error" else 1,
                    -len(kv[1]), kv[0][1])):
            lines.append("[%s] %s x%d"
                         % (severity.upper(), code,
                            len(group)))
            if opts["verbose"]:
                shown = group
            else:
                shown = group[:opts["max_examples"]]
            for item in shown:
                lines.append("  %s: %s"
                             % (item.record, item.message))
            if len(group) > len(shown):
                lines.append(
                    "  ... and %d more (use --verbose)"
                    % (len(group) - len(shown)))
    else:
        lines.append("")
        lines.append("No findings. This export is clean.")
    return "\n".join(lines) + "\n"


def render_json(summary, findings, as_of):
    """Render the JSON report."""
    report = {
        "tool": "slack-member-doctor",
        "version": VERSION,
        "as_of": as_of.strftime("%Y-%m-%dT%H:%M:%S"),
        "summary": summary,
        "findings": [item.as_dict() for item in findings],
    }
    return json.dumps(report, indent=2) + "\n"


def render_csv(findings):
    """Render findings as CSV, one finding per row."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["record", "code", "severity", "message"])
    for item in findings:
        writer.writerow([item.record, item.code,
                         item.severity, item.message])
    return buffer.getvalue()


def render_cleanup_csv(records):
    """Render the deactivation candidate list as CSV."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["name", "display_name", "email",
                     "account_type", "role", "status",
                     "joined", "last_active", "messages",
                     "reasons"])
    for record in cleanup_candidates(records):
        writer.writerow([
            record["real_name"] or record["label"],
            record["display_name"],
            record["email"],
            record["account_type"],
            record["role"],
            record["status"],
            record["joined_raw"],
            record["last_active_raw"],
            record["messages_raw"],
            "; ".join(record["cleanup_reasons"]),
        ])
    return buffer.getvalue()


def parse_as_of(text):
    """Parse an --as-of date into an aware datetime, or None."""
    if text is None:
        return datetime.now(timezone.utc)
    return parse_timestamp(text)


def parse_seat_cost(text):
    """Parse a --seat-cost value into a Decimal, or None."""
    if text is None:
        return None
    cleaned = text.strip().lstrip("$").replace(",", "")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def build_parser():
    """Build the command line parser."""
    parser = argparse.ArgumentParser(
        prog="slack-member-doctor",
        description="Audit a Slack member or analytics "
                    "CSV export for deactivated members "
                    "still billable, inactive paid "
                    "seats, stale guests, external "
                    "accounts, duplicate emails, bots "
                    "with admin roles, and privilege "
                    "sprawl.")
    parser.add_argument("csv_file",
                        help="Slack member CSV to audit, "
                        "or - to read from stdin")
    parser.add_argument(
        "--delimiter", metavar="CHAR", default=",",
        help="single input CSV delimiter, for example "
        "';' for a spreadsheet export (default: comma)")
    parser.add_argument(
        "--inactive-days", type=int,
        default=DEFAULT_INACTIVE_DAYS,
        help="a paid member or guest inactive for "
        "more than this many days is flagged "
        "(default: 90)")
    parser.add_argument(
        "--seat-cost", default=None,
        help="monthly cost of one paid seat, for "
        "example 12.50; enables the estimated "
        "saving from inactive and deactivated "
        "billable seats")
    parser.add_argument(
        "--own-domain", action="append", default=[],
        metavar="DOMAIN",
        help="a domain that belongs to your "
        "organization; repeat for several. Members "
        "on other domains are flagged external")
    parser.add_argument(
        "--cleanup-out", default=None,
        help="write the deactivation candidate list "
        "to this CSV file")
    parser.add_argument(
        "--as-of", default=None,
        help="date to judge inactivity and future "
        "dates against, for example 2026-12-27 "
        "(default: now)")
    parser.add_argument(
        "--format", choices=["text", "json", "csv"],
        default=None,
        help="report format; csv is one finding per "
        "row (default: text)")
    parser.add_argument("--json", action="store_true",
                        help="emit JSON instead of text")
    parser.add_argument("--check", action="store_true",
                        help="exit 1 if any error is found")
    parser.add_argument(
        "--strict", action="store_true",
        help="also exit 1 on warnings")
    parser.add_argument(
        "--fail-on", choices=["error", "warning",
                              "never"],
        default="error",
        help="severity that makes the run exit 1 "
        "(default: error; never is report only)")
    parser.add_argument(
        "--verbose", action="store_true",
        help="show every finding, not just examples")
    parser.add_argument(
        "--max-examples", type=int,
        default=DEFAULT_MAX_EXAMPLES,
        help="findings shown per code in the text "
        "report (default: 5)")
    parser.add_argument("--out", default=None,
                        help="write the report to a file")
    parser.add_argument("--version", action="version",
                        version="slack-member-doctor "
                        + VERSION)
    return parser


def main(argv=None):
    """Run the CLI and return the exit code."""
    args = build_parser().parse_args(argv)
    if len(args.delimiter) != 1:
        print("error: --delimiter must be a single character",
              file=sys.stderr)
        return 2
    for name, value in (
            ("--inactive-days", args.inactive_days),
            ("--max-examples", args.max_examples)):
        if value < 0:
            print("error: %s must be at least 0" % name,
                  file=sys.stderr)
            return 2
    seat_cost = parse_seat_cost(args.seat_cost)
    if args.seat_cost is not None and (
            seat_cost is None or seat_cost < 0
            or not seat_cost.is_finite()):
        print("error: --seat-cost %r is not a valid "
              "non-negative amount" % args.seat_cost,
              file=sys.stderr)
        return 2
    own_domains = [normalize_domain(item)
                   for item in args.own_domain]
    if any(not item or "." not in item
           for item in own_domains):
        print("error: --own-domain values must be "
              "domains such as example.com",
              file=sys.stderr)
        return 2
    as_of = parse_as_of(args.as_of)
    if as_of is None:
        print("error: --as-of %r is not a readable date"
              % args.as_of, file=sys.stderr)
        return 2
    opts = default_opts()
    opts.update({
        "inactive_days": args.inactive_days,
        "seat_cost": seat_cost,
        "own_domains": own_domains,
        "max_examples": args.max_examples,
        "verbose": args.verbose,
    })
    try:
        records, findings = parse_csv(args.csv_file, as_of, opts,
                                      delimiter=args.delimiter)
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    findings.extend(audit(records, as_of, opts))
    summary = summarize(records, findings, as_of, opts)
    if args.cleanup_out is not None:
        try:
            with open(args.cleanup_out, "w",
                      encoding="utf-8") as handle:
                handle.write(render_cleanup_csv(records))
        except OSError as exc:
            print("error: cannot write %s: %s"
                  % (args.cleanup_out, exc),
                  file=sys.stderr)
            return 2
    report_format = args.format or "text"
    if args.json:
        report_format = "json"
    if report_format == "json":
        report = render_json(summary, findings, as_of)
    elif report_format == "csv":
        report = render_csv(findings)
    else:
        report = render_text(summary, findings, opts,
                             as_of)
    if args.out is not None:
        try:
            with open(args.out, "w",
                      encoding="utf-8") as handle:
                handle.write(report)
        except OSError as exc:
            print("error: cannot write %s: %s"
                  % (args.out, exc), file=sys.stderr)
            return 2
    else:
        sys.stdout.write(report)
    fail_on = args.fail_on
    if args.strict:
        fail_on = "warning"
    elif args.check:
        fail_on = "error"
    if fail_on == "never":
        return 0
    if summary["errors"]:
        return 1
    if fail_on == "warning" and summary["warnings"]:
        return 1
    return 0


def main_entry():
    """Console script entry point."""
    sys.exit(main())


if __name__ == "__main__":
    main_entry()
