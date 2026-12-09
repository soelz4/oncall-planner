from datetime import date, datetime, time, timedelta
import unittest

import jdatetime

from app.notif.planning import TEHRAN, TEAMS, canonical_name, persian_date, reminders, slot

TODAY = date(2026, 11, 7)
TOMORROW = TODAY + timedelta(days=1)


def rows(team, role, dates, name="علی رضایی"):
    return [{"team_id": team, "role": role, "person_name": name,
             "jalali_date": jdatetime.date.fromgregorian(date=day).strftime("%Y/%m/%d")} for day in dates]


def member(team, name="علی رضایی", email="user@example.test", role="l1", **extra):
    first, _, last = name.partition(" ")
    return {"team_id": team, "role": role, "first_name": first, "last_name": last, "email": email, **extra}


def plan(assignments, members, now=None):
    return reminders(assignments, members, now or datetime.combine(TODAY, time(11), TEHRAN), time(11))


class PlanningTests(unittest.TestCase):
    def test_all_teams_and_worker_admins_receive_their_actual_ranges(self):
        for team in TEAMS:
            with self.subTest(team=team):
                role = "internal_m" if team == "monitoring" else "l1"
                values, errors = plan(rows(team, role, [TOMORROW, TOMORROW + timedelta(days=1)]),
                                      [member(team, role="internal" if team == "monitoring" else "l1", is_admin=True)])
                self.assertEqual(errors, [])
                self.assertEqual(len(values), 1)
                self.assertEqual(values[0].duties[0].end, TOMORROW + timedelta(days=1))
                self.assertIn(persian_date(TOMORROW), values[0].message())

    def test_future_reminders_begin_at_11_tehran(self):
        source = rows("db", "l2", [TOMORROW])
        for hour, minute, count in ((10, 59, 0), (11, 0, 1), (23, 59, 1)):
            values, errors = plan(source, [member("db")], datetime.combine(TODAY, time(hour, minute), TEHRAN))
            self.assertEqual((len(values), errors), (count, []))
        # An equivalent UTC clock must produce the same result.
        values, _ = plan(source, [member("db")], datetime.fromisoformat("2026-11-07T07:30:00+00:00"))
        self.assertEqual(len(values), 1)

    def test_db_l1_gaps_are_not_joined_but_l2_weeks_are_continuous(self):
        source = rows("db", "l1", [TOMORROW, TOMORROW + timedelta(days=4)])
        source += rows("db", "l2", [TOMORROW + timedelta(days=i) for i in range(14)])
        values, errors = plan(source, [member("db")])
        self.assertEqual(errors, [])
        self.assertEqual(len(values), 1)
        spans = {duty.labels[0]: duty for duty in values[0].duties}
        self.assertEqual(spans["L1"].end, TOMORROW)
        self.assertEqual(spans["L2"].end, TOMORROW + timedelta(days=13))

    def test_historical_l3_is_not_lost_and_onsite_presence_is_not_oncall(self):
        source = rows("db", "l3", [TOMORROW]) + rows("cm", "onsite", [TOMORROW])
        values, errors = plan(source, [member("db"), member("cm")])
        self.assertEqual(errors, [])
        self.assertEqual(len(values), 1)
        self.assertEqual(values[0].duties[0].labels, ("L3",))

    def test_period_boundaries_do_not_split_a_continuous_assignment(self):
        start = jdatetime.date(1405, 12, 28).togregorian()
        source = rows("infra", "l1", [start + timedelta(days=i) for i in range(7)])
        values, errors = plan(source, [member("infra")], datetime.combine(start - timedelta(days=1), time(11), TEHRAN))
        self.assertEqual(errors, [])
        self.assertEqual(values[0].duties[0].end, start + timedelta(days=6))

    def test_monitoring_seats_and_cross_group_assignments_do_not_duplicate_dms(self):
        source = rows("monitoring", "cm_m1", [TOMORROW]) + rows("monitoring", "cm_m2", [TOMORROW])
        source += rows("monitoring", "cbs_m", [TOMORROW + timedelta(days=1)])
        values, errors = plan(source, [member("monitoring", role="internal")])
        self.assertEqual(errors, [])
        self.assertEqual(len(values), 1)
        self.assertEqual(len(values[0].duties), 1)
        self.assertEqual(values[0].duties[0].labels, ("C&M", "CBS"))
        self.assertEqual(values[0].duties[0].end, TOMORROW + timedelta(days=1))

    def test_monitoring_shift_types_stay_separate_but_message_has_only_dates(self):
        source = rows("monitoring", "crm_m", [TOMORROW]) + rows("monitoring", "internal_n", [TOMORROW])
        values, errors = plan(source, [member("monitoring", role="crm")])
        self.assertEqual(errors, [])
        self.assertEqual({duty.shift for duty in values[0].duties}, {"morning", "night"})
        night = next(duty for duty in values[0].duties if duty.shift == "night")
        self.assertEqual(night.end, TOMORROW)
        message = values[0].message()
        self.assertEqual(message, f"شما در روز {persian_date(TOMORROW)} آنکال هستید.")
        self.assertNotIn("ساعت", message)
        self.assertNotIn("شیفت", message)

    def test_late_retry_keeps_absolute_dates_and_original_period_key(self):
        source = rows("db", "l2", [TODAY - timedelta(days=2), TODAY - timedelta(days=1), TODAY])
        values, _ = plan(source, [member("db")], datetime.combine(TODAY, time(10), TEHRAN))
        self.assertEqual(values[0].start, TODAY - timedelta(days=2))
        self.assertEqual(values[0].message(), f"شما از {persian_date(TODAY - timedelta(days=2))} تا {persian_date(TODAY)} آنکال هستید.")
        source = rows("db", "l1", [TODAY])
        values, _ = plan(source, [member("db")])
        self.assertEqual(values[0].message(), f"شما در روز {persian_date(TODAY)} آنکال هستید.")

    def test_retries_expire_after_last_recorded_calendar_date(self):
        source = rows("monitoring", "cbs_n", [TODAY - timedelta(days=1)])
        for hour, count in ((0, 0), (7, 0), (18, 0)):
            values, errors = plan(source, [member("monitoring", role="cbs")], datetime.combine(TODAY, time(hour), TEHRAN))
            self.assertEqual((len(values), errors), (count, []))
        values, _ = plan(rows("db", "l1", [TODAY - timedelta(days=1)]), [member("db")])
        self.assertEqual(values, [])

    def test_exact_name_normalization_and_email_matching_without_guessing(self):
        self.assertEqual(canonical_name("\u200fكاربر آزمايشي"), "کاربر آزمایشی")
        source = rows("monitoring", "crm_m", [TOMORROW], "كاربر آزمايشي")
        contacts = [member("monitoring", "کاربر آزمایشی", " USER@EXAMPLE.TEST ", role="crm"),
                    member("monitoring", "کاربر آزمایشی", "user@example.test", role="internal")]
        values, errors = plan(source, contacts)
        self.assertEqual(errors, [])
        self.assertEqual(values[0].email, "user@example.test")
        contacts.append(member("monitoring", "کاربر آزمایشی", "other@example.test", role="cbs"))
        values, errors = plan(source, contacts)
        self.assertFalse(values)
        self.assertIn("ambiguous", errors[0])

    def test_missing_email_or_planner_only_identity_is_not_notified(self):
        for contact in (member("cbs", email=""), member("cbs", role="planners")):
            values, errors = plan(rows("cbs", "l1", [TOMORROW]), [contact])
            self.assertEqual(values, [])
            self.assertEqual(len(errors), 1)

    def test_monitoring_historical_extra_seats_and_invalid_roles(self):
        self.assertEqual(slot("monitoring", "cm_n3"), ("night", "C&M"))
        self.assertEqual(slot("monitoring", "crm_m2"), ("morning", "CRM"))
        for role in ("planners", "cm_m", "cbs_n0", "unknown_n"):
            with self.assertRaises(ValueError):
                slot("monitoring", role)

    def test_one_message_combines_teams_starting_on_same_date(self):
        source = rows("infra", "l1", [TOMORROW]) + rows("db", "l2", [TOMORROW])
        values, errors = plan(source, [member("infra"), member("db")])
        self.assertEqual((len(values), errors), (1, []))
        self.assertEqual({duty.team for duty in values[0].duties}, {"infra", "db"})

    def test_monitoring_needs_no_shift_clock_configuration(self):
        values, errors = plan(rows("monitoring", "cbs_n", [TODAY]), [member("monitoring", role="cbs")])
        self.assertEqual(len(values), 1)
        self.assertEqual(errors, [])
        self.assertEqual(values[0].message(), f"شما در روز {persian_date(TODAY)} آنکال هستید.")
        values, errors = plan(rows("monitoring", "cbs_n", [TOMORROW]), [member("monitoring", role="cbs")])
        self.assertEqual(len(values), 1)
        self.assertEqual(errors, [])
        self.assertEqual(values[0].message(), f"شما در روز {persian_date(TOMORROW)} آنکال هستید.")

    def test_combined_duties_render_one_plain_date_range(self):
        source = rows("infra", "l1", [TOMORROW])
        source += rows("db", "l2", [TOMORROW + timedelta(days=i) for i in range(7)])
        values, errors = plan(source, [member("infra"), member("db")])
        self.assertEqual(errors, [])
        self.assertEqual(len(values), 1)
        self.assertEqual(values[0].message(), f"شما از {persian_date(TOMORROW)} تا {persian_date(TOMORROW + timedelta(days=6))} آنکال هستید.")


if __name__ == "__main__":
    unittest.main()
