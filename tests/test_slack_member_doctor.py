"""Tests for slack_member_doctor."""

import csv
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from decimal import Decimal
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import slack_member_doctor as doctor

AS_OF = datetime(2026, 12, 27, tzinfo=timezone.utc)
EXAMPLES = os.path.join(os.path.dirname(__file__), "..", "examples")
EXAMPLE_ARGS = ["--as-of", "2026-12-27",
                "--own-domain", "example.com",
                "--seat-cost", "12.50"]

HEADER = ["User ID", "Display Name", "Real Name", "Email",
          "Account Type", "Role", "Status", "Joined",
          "Last Active", "Messages Posted", "Billable",
          "Notes"]


def audit_text(text, **opt_overrides):
    opts = doctor.default_opts()
    opts.update(opt_overrides)
    records, findings = doctor.parse_csv_text(text, AS_OF, opts)
    findings.extend(doctor.audit(records, AS_OF, opts))
    return records, findings


def audit_rows(header, rows, **opt_overrides):
    lines = [",".join(header)]
    for row in rows:
        cells = []
        for value in row:
            value = str(value)
            if "," in value or '"' in value:
                value = '"%s"' % value.replace('"', '""')
            cells.append(value)
        lines.append(",".join(cells))
    return audit_text("\n".join(lines) + "\n", **opt_overrides)


def member(user_id="U001", display="ana", real="Ana Ruiz",
           email="ana@example.com", account_type="Member",
           role="Owner", status="Active",
           joined="2025-01-06", last_active="2026-12-26",
           messages="100", billable="Yes", notes=""):
    return [user_id, display, real, email, account_type,
            role, status, joined, last_active, messages,
            billable, notes]


def codes(findings):
    return [item.code for item in findings]


def run_cli(argv):
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = doctor.main(argv)
    return code, out.getvalue(), err.getvalue()


def write_temp(text):
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".csv", delete=False, encoding="utf-8")
    handle.write(text)
    handle.close()
    return handle.name


class TestParsingHelpers(unittest.TestCase):
    def test_parse_timestamp_iso_z(self):
        parsed = doctor.parse_timestamp("2026-12-12T09:30:00Z")
        self.assertEqual(parsed.hour, 9)
        self.assertEqual(parsed.tzinfo, timezone.utc)

    def test_parse_timestamp_iso_offset(self):
        parsed = doctor.parse_timestamp("2026-12-12T09:30:00+02:00")
        self.assertEqual(parsed.utcoffset().total_seconds(), 7200)

    def test_parse_timestamp_plain_date(self):
        parsed = doctor.parse_timestamp("2026-12-27")
        self.assertEqual((parsed.year, parsed.month, parsed.day),
                         (2026, 12, 27))

    def test_parse_timestamp_month_name(self):
        parsed = doctor.parse_timestamp("December 27, 2026")
        self.assertEqual((parsed.month, parsed.day), (12, 27))

    def test_parse_timestamp_day_month_name(self):
        parsed = doctor.parse_timestamp("27 Dec 2026")
        self.assertEqual((parsed.month, parsed.day), (12, 27))

    def test_parse_timestamp_slash(self):
        parsed = doctor.parse_timestamp("27/12/2026")
        self.assertEqual((parsed.month, parsed.day), (12, 27))

    def test_parse_timestamp_invalid(self):
        self.assertIsNone(doctor.parse_timestamp("next Friday"))

    def test_parse_timestamp_bad_month(self):
        self.assertIsNone(doctor.parse_timestamp("2026-13-45"))

    def test_parse_timestamp_blank(self):
        self.assertIsNone(doctor.parse_timestamp("  "))

    def test_parse_timestamp_none(self):
        self.assertIsNone(doctor.parse_timestamp(None))

    def test_normalize_header_folds(self):
        self.assertEqual(doctor.normalize_header("Last_Active"),
                         "last active")
        self.assertEqual(doctor.normalize_header("LAST-ACTIVE"),
                         "last active")

    def test_normalize_value_folds_punctuation(self):
        self.assertEqual(doctor.normalize_value("Ana Ruiz!"),
                         doctor.normalize_value("ana-ruiz"))

    def test_valid_email(self):
        self.assertTrue(doctor.is_valid_email("ana@example.com"))

    def test_invalid_email_no_at(self):
        self.assertFalse(doctor.is_valid_email("ana-at-example"))

    def test_invalid_email_no_tld(self):
        self.assertFalse(doctor.is_valid_email("ana@example"))

    def test_email_domain(self):
        self.assertEqual(doctor.email_domain("Ana@Example.COM"),
                         "example.com")

    def test_email_domain_missing(self):
        self.assertEqual(doctor.email_domain("ana"), "")

    def test_free_mail_gmail(self):
        self.assertTrue(doctor.is_free_mail("ana@gmail.com"))

    def test_free_mail_work_domain(self):
        self.assertFalse(doctor.is_free_mail("ana@example.com"))

    def test_normalize_domain_strips_at(self):
        self.assertEqual(doctor.normalize_domain("@Example.com"),
                         "example.com")

    def test_normalize_domain_strips_www(self):
        self.assertEqual(
            doctor.normalize_domain("https://www.example.com/x"),
            "example.com")

    def test_domain_is_own_exact(self):
        self.assertTrue(
            doctor.domain_is_own("example.com", ["example.com"]))

    def test_domain_is_own_subdomain(self):
        self.assertTrue(
            doctor.domain_is_own("eu.example.com", ["example.com"]))

    def test_domain_is_own_lookalike(self):
        self.assertFalse(
            doctor.domain_is_own("notexample.com", ["example.com"]))

    def test_domain_is_own_empty(self):
        self.assertFalse(doctor.domain_is_own("", ["example.com"]))

    def test_parse_billable_yes(self):
        self.assertTrue(doctor.parse_billable("Yes"))

    def test_parse_billable_paid(self):
        self.assertTrue(doctor.parse_billable("Paid"))

    def test_parse_billable_no(self):
        self.assertFalse(doctor.parse_billable("No"))

    def test_parse_billable_free(self):
        self.assertFalse(doctor.parse_billable("Free"))

    def test_parse_billable_not_billable(self):
        self.assertFalse(doctor.parse_billable("Not billable"))

    def test_parse_billable_blank(self):
        self.assertIsNone(doctor.parse_billable(""))

    def test_parse_billable_unknown(self):
        self.assertIsNone(doctor.parse_billable("Maybe"))

    def test_parse_count_plain(self):
        self.assertEqual(doctor.parse_count("4210"), 4210)

    def test_parse_count_grouped(self):
        self.assertEqual(doctor.parse_count("4,210"), 4210)

    def test_parse_count_zero(self):
        self.assertEqual(doctor.parse_count("0"), 0)

    def test_parse_count_negative(self):
        self.assertEqual(doctor.parse_count("-3"), -3)

    def test_parse_count_text(self):
        self.assertIsNone(doctor.parse_count("lots"))

    def test_parse_count_decimal(self):
        self.assertIsNone(doctor.parse_count("4.5"))

    def test_parse_count_blank(self):
        self.assertIsNone(doctor.parse_count(""))

    def test_parse_bool_word_yes(self):
        self.assertTrue(doctor.parse_bool_word("yes"))

    def test_parse_bool_word_no(self):
        self.assertFalse(doctor.parse_bool_word("no"))

    def test_parse_bool_word_unknown(self):
        self.assertIsNone(doctor.parse_bool_word("perhaps"))

    def test_classify_status_active(self):
        self.assertEqual(doctor.classify_status("Active"), "active")

    def test_classify_status_deactivated_not_active(self):
        self.assertEqual(doctor.classify_status("Deactivated"),
                         "deactivated")

    def test_classify_status_deleted(self):
        self.assertEqual(doctor.classify_status("Deleted"),
                         "deactivated")

    def test_classify_status_invited(self):
        self.assertEqual(doctor.classify_status("Invited"),
                         "invited")

    def test_classify_status_inactive(self):
        self.assertEqual(doctor.classify_status("Inactive"),
                         "inactive")

    def test_classify_status_unknown(self):
        self.assertEqual(doctor.classify_status("On Leave"),
                         "unknown")

    def test_classify_status_blank(self):
        self.assertEqual(doctor.classify_status(""), "")

    def test_classify_owner_implies_admin(self):
        kind = doctor.classify_member("Member", "Owner")
        self.assertTrue(kind["owner"])
        self.assertTrue(kind["admin"])

    def test_classify_primary_owner(self):
        kind = doctor.classify_member("Primary Owner", "")
        self.assertTrue(kind["owner"])

    def test_classify_single_channel_guest(self):
        kind = doctor.classify_member("Single-Channel Guest",
                                      "Guest")
        self.assertTrue(kind["guest"])
        self.assertTrue(kind["single_channel_guest"])
        self.assertFalse(kind["multi_channel_guest"])

    def test_classify_multi_channel_guest(self):
        kind = doctor.classify_member("Multi-Channel Guest", "")
        self.assertTrue(kind["multi_channel_guest"])

    def test_classify_bot(self):
        kind = doctor.classify_member("Bot", "Member")
        self.assertTrue(kind["bot"])
        self.assertFalse(kind["member"])

    def test_classify_app_as_bot(self):
        self.assertTrue(
            doctor.classify_member("App", "")["bot"])

    def test_classify_external(self):
        self.assertTrue(
            doctor.classify_member("External", "")["external"])

    def test_classify_flag_columns(self):
        kind = doctor.classify_member(
            "", "", {"is_bot": True, "is_admin": True})
        self.assertTrue(kind["bot"])
        self.assertTrue(kind["admin"])

    def test_classify_plain_member(self):
        kind = doctor.classify_member("Member", "Member")
        self.assertTrue(kind["member"])
        self.assertFalse(kind["admin"])

    def test_known_type_member(self):
        self.assertTrue(doctor.is_known_type("Member", ""))

    def test_known_type_unknown_not_masked_by_role(self):
        self.assertFalse(
            doctor.is_known_type("Superuser", "Member"))

    def test_known_type_role_fallback(self):
        self.assertTrue(doctor.is_known_type("", "Admin"))

    def test_format_money(self):
        self.assertEqual(
            doctor.format_money(Decimal("12.5")), "12.50")

    def test_parse_seat_cost_plain(self):
        self.assertEqual(doctor.parse_seat_cost("12.50"),
                         Decimal("12.50"))

    def test_parse_seat_cost_dollar(self):
        self.assertEqual(doctor.parse_seat_cost("$12.50"),
                         Decimal("12.50"))

    def test_parse_seat_cost_bad(self):
        self.assertIsNone(doctor.parse_seat_cost("free"))

    def test_parse_seat_cost_none(self):
        self.assertIsNone(doctor.parse_seat_cost(None))

    def test_risk_levels(self):
        self.assertEqual(doctor.risk_level(20), "HIGH")
        self.assertEqual(doctor.risk_level(6), "MEDIUM")
        self.assertEqual(doctor.risk_level(0), "LOW")

    def test_finding_str_and_dict(self):
        item = doctor.Finding("Ana", "x-code", "error", "bad")
        self.assertIn("ERROR [x-code] Ana: bad", str(item))
        self.assertEqual(item.as_dict()["code"], "x-code")


class TestParsingAndAliases(unittest.TestCase):
    def test_member_list_headers(self):
        records, findings = audit_rows(HEADER, [member()])
        self.assertEqual(records[0]["real_name"], "Ana Ruiz")
        self.assertEqual(findings, [])

    def test_analytics_headers(self):
        header = ["Name", "Email Address", "Last Active",
                  "Messages Posted", "Date Joined"]
        row = ["Ana Ruiz", "ana@example.com", "2026-12-26",
               "100", "2025-01-06"]
        records, findings = audit_rows(header, [row])
        self.assertEqual(records[0]["messages_raw"], "100")
        self.assertNotIn("never-active", codes(findings))

    def test_enterprise_grid_headers(self):
        header = ["User ID", "Full Name", "Work Email",
                  "Membership Type", "Billing Status",
                  "Account Status", "Joined Workspace"]
        row = ["U1", "Ana Ruiz", "ana@example.com", "Member",
               "Paid", "Active", "2025-01-06"]
        records, _ = audit_rows(header, [row])
        self.assertEqual(records[0]["billable_raw"], "Paid")
        self.assertEqual(records[0]["status"], "Active")

    def test_header_case_and_underscore_folding(self):
        header = ["REAL_NAME", "EMAIL", "ACCOUNT_TYPE",
                  "STATUS"]
        row = ["Ana Ruiz", "ana@example.com", "Member",
               "Active"]
        records, _ = audit_rows(header, [row])
        self.assertEqual(records[0]["account_type"], "Member")

    def test_bom_header(self):
        text = "\ufeffReal Name,Email\nAna Ruiz,ana@example.com\n"
        records, _ = audit_text(text)
        self.assertEqual(records[0]["real_name"], "Ana Ruiz")

    def test_malformed_row_skipped(self):
        text = ("Real Name,Email\nAna Ruiz,ana@example.com\n"
                "Broken,only,three\n")
        records, findings = audit_text(text)
        self.assertEqual(len(records), 1)
        self.assertIn("malformed-row", codes(findings))

    def test_duplicate_column_name(self):
        text = "Real Name,Email,Email\nAna,ana@example.com,x\n"
        _, findings = audit_text(text)
        self.assertIn("duplicate-column-name", codes(findings))

    def test_blank_column_name(self):
        text = "Real Name,,Email\nAna,x,ana@example.com\n"
        _, findings = audit_text(text)
        self.assertIn("blank-column-name", codes(findings))

    def test_empty_file_rejected(self):
        with self.assertRaises(ValueError):
            doctor.parse_csv_text("", AS_OF)

    def test_blank_header_rejected(self):
        with self.assertRaises(ValueError):
            doctor.parse_csv_text(",,\n1,2,3\n", AS_OF)

    def test_header_only_no_members(self):
        records, findings = audit_rows(HEADER, [])
        self.assertEqual(records, [])
        self.assertEqual(findings, [])

    def test_label_falls_back_to_email(self):
        records, _ = audit_rows(
            HEADER, [member(display="", real="")])
        self.assertEqual(records[0]["label"],
                         "ana@example.com")

    def test_label_falls_back_to_row(self):
        records, _ = audit_rows(
            HEADER, [member(display="", real="", email="")])
        self.assertEqual(records[0]["label"], "row 2")

    def test_skipped_checks_named(self):
        records, _ = audit_text(
            "Real Name\nAna Ruiz\n")
        skipped = records[0]["skipped_checks"]
        self.assertTrue(any("no Email column" in note
                            for note in skipped))
        self.assertTrue(any("--own-domain" in note
                            for note in skipped))
        self.assertTrue(any("--seat-cost" in note
                            for note in skipped))

    def test_no_skipped_when_full_and_flags_given(self):
        records, _ = audit_rows(
            HEADER, [member()],
            own_domains=["example.com"],
            seat_cost=Decimal("12.50"))
        self.assertEqual(records[0]["skipped_checks"], [])

    def test_flag_columns_parsed(self):
        header = ["Real Name", "Email", "Is Bot", "Is Admin"]
        row = ["Deploy Bot", "bot@example.com", "Yes", "Yes"]
        _, findings = audit_rows(header, [row])
        self.assertIn("bot-admin", codes(findings))


class TestMemberChecks(unittest.TestCase):
    def test_deactivated_billable_error(self):
        _, findings = audit_rows(
            HEADER, [member(status="Deactivated")])
        self.assertIn("deactivated-billable", codes(findings))

    def test_deleted_billable_error(self):
        _, findings = audit_rows(
            HEADER, [member(status="Deleted")])
        self.assertIn("deactivated-billable", codes(findings))

    def test_deactivated_not_billable_clean(self):
        rows = [member(),
                member(user_id="U002", display="kim",
                       real="Kim Novak",
                       email="kim@example.com", role="Member",
                       status="Deactivated", billable="No")]
        _, findings = audit_rows(HEADER, rows)
        self.assertNotIn("deactivated-billable",
                         codes(findings))
        self.assertNotIn("deactivated-member",
                         codes(findings))

    def test_deactivated_no_billing_column_warns(self):
        header = ["Real Name", "Email", "Account Type",
                  "Role", "Status"]
        row = ["Kim Novak", "kim@example.com", "Member",
               "Member", "Deactivated"]
        _, findings = audit_rows(header, [row])
        self.assertIn("deactivated-member", codes(findings))

    def test_deactivated_admin_warns(self):
        rows = [member(),
                member(user_id="U002", display="ruth",
                       real="Ruth Adeyemi",
                       email="ruth@example.com", role="Admin",
                       status="Deactivated", billable="No")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("deactivated-admin", codes(findings))

    def test_inactive_paid_warns(self):
        _, findings = audit_rows(
            HEADER, [member(last_active="2026-08-01")])
        self.assertIn("inactive-paid", codes(findings))

    def test_inactive_exactly_at_limit_clean(self):
        _, findings = audit_rows(
            HEADER, [member(last_active="2026-09-28")])
        self.assertNotIn("inactive-paid", codes(findings))

    def test_inactive_one_day_over_limit(self):
        _, findings = audit_rows(
            HEADER, [member(last_active="2026-09-27")])
        self.assertIn("inactive-paid", codes(findings))

    def test_inactive_days_flag_respected(self):
        _, findings = audit_rows(
            HEADER, [member(last_active="2026-11-01")],
            inactive_days=30)
        self.assertIn("inactive-paid", codes(findings))

    def test_inactive_unpaid_member_clean(self):
        _, findings = audit_rows(
            HEADER, [member(last_active="2026-01-01",
                            billable="No")])
        self.assertNotIn("inactive-paid", codes(findings))

    def test_inactive_assumed_paid_without_billing(self):
        header = ["Real Name", "Email", "Account Type",
                  "Role", "Status", "Last Active"]
        row = ["Ana Ruiz", "ana@example.com", "Member",
               "Owner", "Active", "2026-01-01"]
        _, findings = audit_rows(header, [row])
        self.assertIn("inactive-paid", codes(findings))
        message = [item.message for item in findings
                   if item.code == "inactive-paid"][0]
        self.assertIn("assumed paid", message)

    def test_inactive_seat_saving_in_message(self):
        _, findings = audit_rows(
            HEADER, [member(last_active="2026-08-01")],
            seat_cost=Decimal("12.50"))
        message = [item.message for item in findings
                   if item.code == "inactive-paid"][0]
        self.assertIn("12.50", message)

    def test_inactive_admin_also_warns(self):
        _, findings = audit_rows(
            HEADER, [member(last_active="2026-08-01")])
        self.assertIn("inactive-admin", codes(findings))

    def test_inactive_guest_warns(self):
        rows = [member(),
                member(user_id="U002", display="pat",
                       real="Pat Morgan",
                       email="pat@example.com",
                       account_type="Multi-Channel Guest",
                       role="Guest",
                       last_active="2026-06-01")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("inactive-guest", codes(findings))
        self.assertNotIn("inactive-paid", codes(findings))

    def test_guest_no_activity_old_warns(self):
        rows = [member(),
                member(user_id="U002", display="pat",
                       real="Pat Morgan",
                       email="pat@example.com",
                       account_type="Guest", role="Guest",
                       joined="2026-01-05", last_active="",
                       billable="No")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("inactive-guest", codes(findings))

    def test_long_lived_guest_warns(self):
        rows = [member(),
                member(user_id="U002", display="pat",
                       real="Pat Morgan",
                       email="pat@example.com",
                       account_type="Guest", role="Guest",
                       joined="2025-12-26", billable="No")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("long-lived-guest", codes(findings))

    def test_recent_guest_clean(self):
        rows = [member(),
                member(user_id="U002", display="pat",
                       real="Pat Morgan",
                       email="pat@example.com",
                       account_type="Multi-Channel Guest",
                       role="Guest", joined="2026-11-02")]
        _, findings = audit_rows(HEADER, rows)
        self.assertEqual(findings, [])

    def test_billable_single_channel_guest(self):
        rows = [member(),
                member(user_id="U002", display="jo",
                       real="Jo Ellis",
                       email="jo@example.com",
                       account_type="Single-Channel Guest",
                       role="Guest", joined="2026-11-02")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("billable-single-channel-guest",
                      codes(findings))

    def test_external_member_outside_own_domain(self):
        _, findings = audit_rows(
            HEADER, [member(email="ana@other.example.org")],
            own_domains=["example.com"])
        self.assertIn("external-member", codes(findings))

    def test_own_subdomain_not_external(self):
        _, findings = audit_rows(
            HEADER, [member(email="ana@eu.example.com")],
            own_domains=["example.com"])
        self.assertNotIn("external-member", codes(findings))

    def test_second_own_domain_accepted(self):
        _, findings = audit_rows(
            HEADER, [member(email="ana@partner.example.org")],
            own_domains=["example.com",
                         "partner.example.org"])
        self.assertNotIn("external-member", codes(findings))

    def test_no_own_domain_no_external_check(self):
        _, findings = audit_rows(
            HEADER, [member(email="ana@other.example.org")])
        self.assertNotIn("external-member", codes(findings))

    def test_duplicate_email_error(self):
        rows = [member(),
                member(user_id="U002", display="ana2",
                       real="Ana Work", role="Member")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("duplicate-email", codes(findings))

    def test_duplicate_email_case_insensitive(self):
        rows = [member(),
                member(user_id="U002", display="ana2",
                       real="Ana Work", role="Member",
                       email="ANA@example.com")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("duplicate-email", codes(findings))

    def test_duplicate_name_different_emails(self):
        rows = [member(),
                member(user_id="U002", display="ana2",
                       email="ana.ruiz@example.com",
                       role="Member")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("duplicate-name", codes(findings))

    def test_same_name_same_email_no_duplicate_name(self):
        rows = [member(),
                member(user_id="U002", display="ana2",
                       role="Member")]
        _, findings = audit_rows(HEADER, rows)
        self.assertNotIn("duplicate-name", codes(findings))

    def test_duplicate_user_id_error(self):
        rows = [member(),
                member(display="sara", real="Sara Kim",
                       email="sara@example.com",
                       role="Member")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("duplicate-user-id", codes(findings))

    def test_duplicate_row_error(self):
        _, findings = audit_rows(HEADER,
                                 [member(), member()])
        self.assertIn("duplicate-row", codes(findings))

    def test_bot_admin_error(self):
        rows = [member(),
                member(user_id="U002", display="bot",
                       real="Deploy Bot",
                       email="bot@example.com",
                       account_type="Bot", role="Admin",
                       billable="No")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("bot-admin", codes(findings))

    def test_bot_member_clean(self):
        rows = [member(),
                member(user_id="U002", display="bot",
                       real="Deploy Bot",
                       email="bot@example.com",
                       account_type="Bot", role="Member",
                       billable="No")]
        _, findings = audit_rows(HEADER, rows)
        self.assertEqual(findings, [])

    def test_guest_admin_error(self):
        rows = [member(),
                member(user_id="U002", display="gail",
                       real="Gail Guest",
                       email="gail@example.com",
                       account_type="Guest", role="Admin",
                       billable="No")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("guest-admin", codes(findings))

    def test_missing_email_error(self):
        _, findings = audit_rows(HEADER, [member(email="")])
        self.assertIn("missing-email", codes(findings))

    def test_bot_missing_email_clean(self):
        rows = [member(),
                member(user_id="U002", display="bot",
                       real="Deploy Bot", email="",
                       account_type="Bot", role="Member",
                       billable="No")]
        _, findings = audit_rows(HEADER, rows)
        self.assertNotIn("missing-email", codes(findings))

    def test_invalid_email_error(self):
        _, findings = audit_rows(
            HEADER, [member(email="ana-at-example")])
        self.assertIn("invalid-email", codes(findings))

    def test_personal_email_warns(self):
        _, findings = audit_rows(
            HEADER, [member(email="ana@gmail.com")])
        self.assertIn("personal-email", codes(findings))

    def test_last_active_before_join_error(self):
        _, findings = audit_rows(
            HEADER, [member(joined="2026-06-01",
                            last_active="2026-05-01")])
        self.assertIn("last-active-before-join",
                      codes(findings))

    def test_future_join_error(self):
        _, findings = audit_rows(
            HEADER, [member(joined="2027-02-01",
                            last_active="2027-02-02")])
        self.assertIn("future-join-date", codes(findings))

    def test_future_last_active_error(self):
        _, findings = audit_rows(
            HEADER, [member(last_active="2027-01-15")])
        self.assertIn("future-last-active", codes(findings))

    def test_invalid_join_date_error(self):
        _, findings = audit_rows(
            HEADER, [member(joined="next Monday")])
        self.assertIn("invalid-date", codes(findings))

    def test_invalid_last_active_date_error(self):
        _, findings = audit_rows(
            HEADER, [member(last_active="recently")])
        self.assertIn("invalid-date", codes(findings))

    def test_invalid_messages_text(self):
        _, findings = audit_rows(
            HEADER, [member(messages="lots")])
        self.assertIn("invalid-messages", codes(findings))

    def test_invalid_messages_negative(self):
        _, findings = audit_rows(
            HEADER, [member(messages="-3")])
        self.assertIn("invalid-messages", codes(findings))

    def test_grouped_messages_accepted(self):
        _, findings = audit_rows(
            HEADER, [member(messages="4,210")])
        self.assertEqual(findings, [])

    def test_never_active_warns(self):
        _, findings = audit_rows(
            HEADER, [member(joined="2026-11-26",
                            messages="0")])
        self.assertIn("never-active", codes(findings))

    def test_never_active_at_30_days_clean(self):
        _, findings = audit_rows(
            HEADER, [member(joined="2026-11-27",
                            messages="0")])
        self.assertNotIn("never-active", codes(findings))

    def test_never_active_with_messages_clean(self):
        _, findings = audit_rows(
            HEADER, [member(joined="2025-01-06",
                            messages="1")])
        self.assertNotIn("never-active", codes(findings))

    def test_account_type_case_variants(self):
        rows = [member(),
                member(user_id="U002", display="sara",
                       real="Sara Kim",
                       email="sara@example.com",
                       account_type="member", role="Member")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("account-type-case-variants",
                      codes(findings))

    def test_status_case_variants(self):
        rows = [member(),
                member(user_id="U002", display="sara",
                       real="Sara Kim",
                       email="sara@example.com",
                       role="Member", status="active")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("status-case-variants", codes(findings))

    def test_role_case_variants(self):
        rows = [member(),
                member(user_id="U002", display="sara",
                       real="Sara Kim",
                       email="sara@example.com", role="owner")]
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("role-case-variants", codes(findings))

    def test_missing_display_name_warns(self):
        _, findings = audit_rows(
            HEADER, [member(display="")])
        self.assertIn("missing-display-name", codes(findings))

    def test_missing_real_name_warns(self):
        _, findings = audit_rows(HEADER, [member(real="")])
        self.assertIn("missing-real-name", codes(findings))

    def test_unknown_account_type_warns(self):
        _, findings = audit_rows(
            HEADER, [member(account_type="Superuser")])
        self.assertIn("unknown-account-type", codes(findings))

    def test_missing_account_type_warns(self):
        _, findings = audit_rows(
            HEADER, [member(account_type="", role="")])
        self.assertIn("missing-account-type", codes(findings))

    def test_unknown_status_warns(self):
        _, findings = audit_rows(
            HEADER, [member(status="On Leave")])
        self.assertIn("unknown-status", codes(findings))

    def test_missing_status_warns(self):
        _, findings = audit_rows(HEADER, [member(status="")])
        self.assertIn("missing-status", codes(findings))

    def test_whitespace_value_warns(self):
        text = (",".join(HEADER) + "\n"
                "U001, ana,Ana Ruiz,ana@example.com,Member,"
                "Owner,Active,2025-01-06,2026-12-26,100,"
                "Yes,\n")
        _, findings = audit_text(text)
        self.assertIn("whitespace-value", codes(findings))

    def test_empty_member_warns_once(self):
        rows = [member(), [""] * len(HEADER)]
        _, findings = audit_rows(HEADER, rows)
        self.assertEqual(codes(findings), ["empty-member"])

    def test_invited_member_not_inactive(self):
        rows = [member(),
                member(user_id="U002", display="new",
                       real="New Joiner",
                       email="new@example.com", role="Member",
                       status="Invited",
                       last_active="2026-01-01",
                       messages="0")]
        _, findings = audit_rows(HEADER, rows)
        self.assertNotIn("inactive-paid", codes(findings))
        self.assertNotIn("never-active", codes(findings))


def crowd(count, owners=2, admins=0):
    rows = []
    for index in range(count):
        if index < owners:
            role = "Owner"
        elif index < owners + admins:
            role = "Admin"
        else:
            role = "Member"
        rows.append(member(
            user_id="U%03d" % index,
            display="user%d" % index,
            real="User %d" % index,
            email="user%d@example.com" % index,
            role=role))
    return rows


class TestWorkspaceChecks(unittest.TestCase):
    def test_no_workspace_owner_error(self):
        _, findings = audit_rows(HEADER, crowd(5, owners=0))
        self.assertIn("no-workspace-owner", codes(findings))

    def test_single_owner_big_workspace_warns(self):
        _, findings = audit_rows(HEADER, crowd(12, owners=1))
        self.assertIn("single-owner", codes(findings))

    def test_single_owner_small_workspace_clean(self):
        _, findings = audit_rows(HEADER, crowd(5, owners=1))
        self.assertNotIn("single-owner", codes(findings))

    def test_two_owners_clean(self):
        _, findings = audit_rows(HEADER, crowd(12, owners=2))
        self.assertEqual(findings, [])

    def test_too_many_owners_warns(self):
        _, findings = audit_rows(HEADER, crowd(20, owners=5))
        self.assertIn("too-many-owners", codes(findings))

    def test_many_owners_big_workspace_clean(self):
        _, findings = audit_rows(HEADER, crowd(100, owners=5))
        self.assertNotIn("too-many-owners", codes(findings))

    def test_too_many_admins_warns(self):
        _, findings = audit_rows(
            HEADER, crowd(20, owners=2, admins=6))
        self.assertIn("too-many-admins", codes(findings))

    def test_admins_at_floor_clean(self):
        _, findings = audit_rows(
            HEADER, crowd(20, owners=2, admins=3))
        self.assertNotIn("too-many-admins", codes(findings))

    def test_deactivated_owner_not_counted(self):
        rows = crowd(12, owners=1)
        rows.append(member(
            user_id="U999", display="old", real="Old Owner",
            email="old@example.com", role="Owner",
            status="Deactivated", billable="No"))
        _, findings = audit_rows(HEADER, rows)
        self.assertIn("single-owner", codes(findings))

    def test_cleanup_candidates_collected(self):
        rows = [member(),
                member(user_id="U002", display="tom",
                       real="Tom Reed",
                       email="tom@example.com", role="Member",
                       last_active="2026-08-01")]
        records, _ = audit_rows(HEADER, rows)
        candidates = doctor.cleanup_candidates(records)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["real_name"], "Tom Reed")

    def test_cleanup_reasons_merged(self):
        rows = [member(),
                member(user_id="U002", display="pat",
                       real="Pat Morgan",
                       email="pat@partner.example.org",
                       account_type="Guest", role="Guest",
                       joined="2024-01-08",
                       last_active="2026-06-01",
                       billable="No")]
        records, _ = audit_rows(
            HEADER, rows, own_domains=["example.com"])
        candidates = doctor.cleanup_candidates(records)
        self.assertEqual(len(candidates), 1)
        self.assertGreaterEqual(
            len(candidates[0]["cleanup_reasons"]), 3)

    def test_cleanup_csv_shape(self):
        rows = [member(last_active="2026-08-01")]
        records, _ = audit_rows(HEADER, rows)
        text = doctor.render_cleanup_csv(records)
        lines = text.strip().split("\n")
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("name,display_name"))
        self.assertIn("Ana Ruiz", lines[1])


class TestSummaryAndRender(unittest.TestCase):
    def test_health_score_formula(self):
        rows = [member(email="bad"), member(
            user_id="U002", display="sara", real="Sara Kim",
            email="sara@gmail.com", role="Member")]
        records, findings = audit_rows(HEADER, rows)
        summary = doctor.summarize(records, findings, AS_OF)
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(summary["warnings"], 1)
        self.assertEqual(summary["health_score"], 40)

    def test_health_floored_at_zero(self):
        rows = [member(email="bad", status="Deactivated")]
        records, findings = audit_rows(HEADER, rows)
        summary = doctor.summarize(records, findings, AS_OF)
        self.assertEqual(summary["health_score"], 0)

    def test_summary_counts(self):
        records, findings = audit_rows(
            HEADER, [member(last_active="2026-08-01")],
            seat_cost=Decimal("12.50"))
        opts = doctor.default_opts()
        opts["seat_cost"] = Decimal("12.50")
        summary = doctor.summarize(records, findings, AS_OF,
                                   opts)
        self.assertEqual(summary["inactive_paid"], 1)
        self.assertEqual(summary["saving_seats"], 1)
        self.assertEqual(
            summary["estimated_monthly_saving"], "12.50")
        self.assertEqual(
            summary["estimated_annual_saving"], "150.00")
        self.assertEqual(summary["owners"], 1)
        self.assertEqual(summary["billable_seats"], 1)

    def test_summary_no_seat_cost_no_saving(self):
        records, findings = audit_rows(HEADER, [member()])
        summary = doctor.summarize(records, findings, AS_OF)
        self.assertIsNone(summary["estimated_monthly_saving"])
        self.assertIsNone(summary["seat_cost"])

    def test_render_text_shape(self):
        records, findings = audit_rows(HEADER, [member()])
        opts = doctor.default_opts()
        summary = doctor.summarize(records, findings, AS_OF,
                                   opts)
        text = doctor.render_text(summary, findings, opts,
                                  AS_OF)
        self.assertIn("slack-member-doctor 1.0.0", text)
        self.assertIn("Health score: 100/100", text)
        self.assertIn("No findings", text)

    def test_render_text_findings_grouped(self):
        records, findings = audit_rows(
            HEADER, [member(email="bad")])
        opts = doctor.default_opts()
        summary = doctor.summarize(records, findings, AS_OF,
                                   opts)
        text = doctor.render_text(summary, findings, opts,
                                  AS_OF)
        self.assertIn("[ERROR] invalid-email x1", text)
        self.assertIn("Findings by code:", text)

    def test_render_json_shape(self):
        records, findings = audit_rows(HEADER, [member()])
        summary = doctor.summarize(records, findings, AS_OF)
        report = json.loads(
            doctor.render_json(summary, findings, AS_OF))
        self.assertEqual(report["tool"],
                         "slack-member-doctor")
        self.assertEqual(report["summary"]["members"], 1)
        self.assertEqual(report["findings"], [])

    def test_render_csv_shape(self):
        _, findings = audit_rows(HEADER, [member(email="bad")])
        text = doctor.render_csv(findings)
        lines = text.strip().split("\n")
        self.assertEqual(lines[0],
                         "record,code,severity,message")
        self.assertIn("invalid-email", lines[1])

    def test_max_examples_truncates(self):
        rows = crowd(8, owners=2)
        for row in rows:
            row[3] = "bad"
        records, findings = audit_rows(HEADER, rows)
        opts = doctor.default_opts()
        opts["max_examples"] = 2
        summary = doctor.summarize(records, findings, AS_OF,
                                   opts)
        text = doctor.render_text(summary, findings, opts,
                                  AS_OF)
        self.assertIn("and 6 more", text)

    def test_verbose_shows_all(self):
        rows = crowd(8, owners=2)
        for row in rows:
            row[3] = "bad"
        records, findings = audit_rows(HEADER, rows)
        opts = doctor.default_opts()
        opts["verbose"] = True
        summary = doctor.summarize(records, findings, AS_OF,
                                   opts)
        text = doctor.render_text(summary, findings, opts,
                                  AS_OF)
        self.assertNotIn("more (use --verbose)", text)


class TestCli(unittest.TestCase):
    def test_cli_semicolon_sample_matches_default(self):
        sample = os.path.join(EXAMPLES, "sample.csv")
        text = io.StringIO()
        with open(sample, newline="", encoding="utf-8-sig") as source:
            csv.writer(text, delimiter=";", lineterminator="\n").writerows(
                csv.reader(source))
        path = write_temp(text.getvalue())
        self.addCleanup(os.unlink, path)
        expected = run_cli([sample, "--json"] + EXAMPLE_ARGS)
        self.assertEqual(expected[0], 1)
        self.assertEqual(run_cli([path, "--delimiter", ";", "--json"]
                                 + EXAMPLE_ARGS), expected)

    def test_cli_delimiter_on_stdin_preserves_quoted_fields(self):
        text = 'Real Name;Email\n"Ruiz, Ana; Support";bad-email\n'
        with mock.patch.object(sys, "stdin", io.StringIO(text)):
            code, out, _ = run_cli(["-", "--delimiter", ";", "--format", "csv"])
        self.assertEqual(code, 1)
        self.assertIn('"Ruiz, Ana; Support",invalid-email,', out)

    def test_cli_explicit_comma_matches_default(self):
        for name in ("sample.csv", "clean.csv", "warnings-only.csv"):
            with self.subTest(name=name):
                args = [os.path.join(EXAMPLES, name)] + EXAMPLE_ARGS
                self.assertEqual(run_cli(args + ["--delimiter", ","]),
                                 run_cli(args))

    def test_cli_bad_delimiter_exit_two(self):
        for delimiter in ("", ";;"):
            with self.subTest(delimiter=delimiter):
                code, out, err = run_cli(["-", "--delimiter", delimiter])
                self.assertEqual((code, out), (2, ""))
                self.assertIn("--delimiter", err)
                self.assertIn("single character", err)

    def test_cli_clean_exit_zero(self):
        path = os.path.join(EXAMPLES, "clean.csv")
        code, out, _ = run_cli([path] + EXAMPLE_ARGS)
        self.assertEqual(code, 0)
        self.assertIn("Health score: 100/100", out)

    def test_cli_sample_exit_one(self):
        path = os.path.join(EXAMPLES, "sample.csv")
        code, out, _ = run_cli([path] + EXAMPLE_ARGS)
        self.assertEqual(code, 1)
        self.assertIn("Errors: 17", out)

    def test_cli_warnings_only_exit_zero(self):
        path = os.path.join(EXAMPLES, "warnings-only.csv")
        code, _, _ = run_cli([path] + EXAMPLE_ARGS)
        self.assertEqual(code, 0)

    def test_cli_warnings_only_strict_exit_one(self):
        path = os.path.join(EXAMPLES, "warnings-only.csv")
        code, _, _ = run_cli([path] + EXAMPLE_ARGS
                             + ["--strict"])
        self.assertEqual(code, 1)

    def test_cli_warnings_only_check_exit_zero(self):
        path = os.path.join(EXAMPLES, "warnings-only.csv")
        code, _, _ = run_cli([path] + EXAMPLE_ARGS
                             + ["--check"])
        self.assertEqual(code, 0)

    def test_cli_fail_on_never(self):
        path = os.path.join(EXAMPLES, "sample.csv")
        code, _, _ = run_cli([path] + EXAMPLE_ARGS
                             + ["--fail-on", "never"])
        self.assertEqual(code, 0)

    def test_cli_fail_on_warning(self):
        path = os.path.join(EXAMPLES, "warnings-only.csv")
        code, _, _ = run_cli([path] + EXAMPLE_ARGS
                             + ["--fail-on", "warning"])
        self.assertEqual(code, 1)

    def test_cli_json_flag(self):
        path = os.path.join(EXAMPLES, "clean.csv")
        code, out, _ = run_cli([path] + EXAMPLE_ARGS
                               + ["--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["summary"]
                         ["health_score"], 100)

    def test_cli_format_csv(self):
        path = os.path.join(EXAMPLES, "sample.csv")
        code, out, _ = run_cli([path] + EXAMPLE_ARGS
                               + ["--format", "csv"])
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith(
            "record,code,severity,message"))

    def test_cli_missing_file_exit_two(self):
        code, _, err = run_cli(["/no/such/file.csv"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_cli_bad_as_of_exit_two(self):
        path = os.path.join(EXAMPLES, "clean.csv")
        code, _, err = run_cli([path, "--as-of", "soon"])
        self.assertEqual(code, 2)
        self.assertIn("--as-of", err)

    def test_cli_negative_inactive_days_exit_two(self):
        path = os.path.join(EXAMPLES, "clean.csv")
        code, _, _ = run_cli([path, "--inactive-days", "-1"])
        self.assertEqual(code, 2)

    def test_cli_bad_seat_cost_exit_two(self):
        path = os.path.join(EXAMPLES, "clean.csv")
        code, _, _ = run_cli([path, "--seat-cost", "free"])
        self.assertEqual(code, 2)

    def test_cli_negative_seat_cost_exit_two(self):
        path = os.path.join(EXAMPLES, "clean.csv")
        code, _, _ = run_cli([path, "--seat-cost", "-5"])
        self.assertEqual(code, 2)

    def test_cli_bad_own_domain_exit_two(self):
        path = os.path.join(EXAMPLES, "clean.csv")
        code, _, _ = run_cli([path, "--own-domain", "example"])
        self.assertEqual(code, 2)

    def test_cli_repeatable_own_domain(self):
        path = os.path.join(EXAMPLES, "warnings-only.csv")
        code, out, _ = run_cli(
            [path, "--as-of", "2026-12-27",
             "--own-domain", "example.com",
             "--own-domain", "partner.example.org",
             "--own-domain", "gmail.com"])
        self.assertEqual(code, 0)
        self.assertIn("External outside own domains: 0", out)

    def test_cli_cleanup_out_written(self):
        path = os.path.join(EXAMPLES, "sample.csv")
        target = write_temp("")
        try:
            code, _, _ = run_cli(
                [path] + EXAMPLE_ARGS
                + ["--cleanup-out", target])
            self.assertEqual(code, 1)
            with open(target, encoding="utf-8") as handle:
                lines = handle.read().strip().split("\n")
            self.assertEqual(len(lines), 15)
            self.assertIn("deactivated but billable",
                          "\n".join(lines))
        finally:
            os.unlink(target)

    def test_cli_out_written(self):
        path = os.path.join(EXAMPLES, "clean.csv")
        target = write_temp("")
        try:
            code, out, _ = run_cli(
                [path] + EXAMPLE_ARGS + ["--out", target])
            self.assertEqual(code, 0)
            self.assertEqual(out, "")
            with open(target, encoding="utf-8") as handle:
                self.assertIn("Health score: 100/100",
                              handle.read())
        finally:
            os.unlink(target)

    def test_cli_stdin(self):
        text = (",".join(HEADER) + "\n"
                + ",".join(member()) + "\n")
        with mock.patch.object(sys, "stdin",
                               io.StringIO(text)):
            code, out, _ = run_cli(
                ["-", "--as-of", "2026-12-27"])
        self.assertEqual(code, 0)
        self.assertIn("Members: 1", out)

    def test_cli_version(self):
        out = io.StringIO()
        with redirect_stdout(out):
            with self.assertRaises(SystemExit) as caught:
                doctor.main(["--version"])
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("slack-member-doctor 1.0.0",
                      out.getvalue())


class TestExamples(unittest.TestCase):
    def audit_example(self, name):
        path = os.path.join(EXAMPLES, name)
        opts = doctor.default_opts()
        opts.update({"own_domains": ["example.com"],
                     "seat_cost": Decimal("12.50")})
        records, findings = doctor.parse_csv(path, AS_OF, opts)
        findings.extend(doctor.audit(records, AS_OF, opts))
        summary = doctor.summarize(records, findings, AS_OF,
                                   opts)
        return records, findings, summary

    def test_clean_example(self):
        records, findings, summary = self.audit_example(
            "clean.csv")
        self.assertEqual(len(records), 12)
        self.assertEqual(findings, [])
        self.assertEqual(summary["health_score"], 100)

    def test_warnings_only_example(self):
        records, findings, summary = self.audit_example(
            "warnings-only.csv")
        self.assertEqual(len(records), 12)
        self.assertEqual(summary["errors"], 0)
        self.assertEqual(summary["warnings"], 11)
        self.assertEqual(summary["health_score"], 82)
        self.assertEqual(summary["cleanup_candidates"], 3)

    def test_sample_example(self):
        records, findings, summary = self.audit_example(
            "sample.csv")
        self.assertEqual(len(records), 40)
        self.assertEqual(summary["errors"], 17)
        self.assertEqual(summary["warnings"], 29)
        self.assertEqual(summary["health_score"], 43)
        self.assertEqual(summary["cleanup_candidates"], 14)
        self.assertEqual(
            summary["estimated_monthly_saving"], "75.00")
        self.assertEqual(
            summary["estimated_annual_saving"], "900.00")

    def test_sample_covers_core_codes(self):
        _, findings, _ = self.audit_example("sample.csv")
        found = set(codes(findings))
        for code in ("deactivated-billable", "inactive-paid",
                     "inactive-guest", "external-member",
                     "duplicate-email", "duplicate-name",
                     "bot-admin", "too-many-owners",
                     "too-many-admins", "missing-email",
                     "invalid-email", "personal-email",
                     "last-active-before-join",
                     "future-join-date", "never-active",
                     "account-type-case-variants",
                     "status-case-variants",
                     "missing-display-name",
                     "missing-real-name", "malformed-row"):
            self.assertIn(code, found)


if __name__ == "__main__":
    unittest.main()
