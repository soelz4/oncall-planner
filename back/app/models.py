from datetime import timedelta

import jdatetime
from django.db import models


class ReportingPeriod(models.Model):
    period_year = models.IntegerField(editable=False)
    period_month = models.IntegerField(editable=False)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        end = jdatetime.date(self.year, self.month, self.day) + timedelta(days=self.count - 1)
        self.period_year, self.period_month = end.year, end.month
        super().save(*args, **kwargs)


class CalendarHolidayOverride(models.Model):
    jalali_date = models.CharField(max_length=10, primary_key=True)
    is_holiday = models.BooleanField()
    updated_by_subject = models.CharField(max_length=220, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "calendar_holiday_overrides"


class Schedule(ReportingPeriod):
    team_id = models.CharField(max_length=80, default="infra", db_index=True)
    year = models.IntegerField()
    month = models.IntegerField()
    day = models.IntegerField()
    count = models.IntegerField()
    title = models.CharField(max_length=160)
    revision = models.IntegerField(default=1)
    status = models.CharField(max_length=20, default="submitted")
    workbook_bytes = models.BinaryField(null=True)
    final_export = models.ForeignKey("FinalExport", on_delete=models.CASCADE, null=True, related_name="schedules")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "schedules"
        constraints = [models.UniqueConstraint(fields=("team_id", "year", "month", "day", "revision"), name="uq_schedule_team_revision")]
        indexes = [models.Index(fields=("team_id", "period_year", "period_month", "status"), name="ix_schedule_period_status")]


class Assignment(models.Model):
    schedule = models.ForeignKey(Schedule, on_delete=models.CASCADE, related_name="assignments")
    role = models.CharField(max_length=24)
    position = models.IntegerField()
    jalali_date = models.CharField(max_length=10)
    person_name = models.CharField(max_length=220)
    is_holiday = models.BooleanField(default=False)

    class Meta:
        db_table = "assignments"
        ordering = ("position", "id")
        constraints = [models.UniqueConstraint(fields=("schedule", "role", "position"), name="uq_assignment_position")]
        indexes = [models.Index(fields=("role", "person_name", "is_holiday"), name="ix_assignment_history")]


class ScheduleNote(models.Model):
    schedule = models.ForeignKey(Schedule, on_delete=models.CASCADE, related_name="notes", null=True)
    code = models.CharField(max_length=50)
    message = models.CharField(max_length=500)

    class Meta:
        db_table = "schedule_notes"
        ordering = ("id",)


class FinalExport(ReportingPeriod):
    year = models.IntegerField()
    month = models.IntegerField()
    day = models.IntegerField()
    count = models.IntegerField()
    title = models.CharField(max_length=160)
    revision = models.IntegerField(default=1)
    request_ids = models.JSONField(default=list)
    xlsx_placeholder = models.BooleanField(default=False)
    xlsx_bytes = models.BinaryField()
    pdf_bytes = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "final_exports"
        constraints = [models.UniqueConstraint(fields=("period_year", "period_month", "revision"), name="uq_final_export_revision")]


class OncallRequest(ReportingPeriod):
    team_id = models.CharField(max_length=80, db_index=True)
    requester_subject = models.CharField(max_length=220)
    requester_name = models.CharField(max_length=220, default="")
    requester_email = models.CharField(max_length=220, default="")
    year = models.IntegerField()
    month = models.IntegerField()
    day = models.IntegerField()
    count = models.IntegerField()
    title = models.CharField(max_length=160)
    revision = models.IntegerField(default=1)
    workbook_bytes = models.BinaryField(null=True)
    holidays_json = models.TextField(default="[]")
    status = models.CharField(max_length=20, default="pending", db_index=True)
    review_note = models.CharField(max_length=600, default="")
    reviewer_subject = models.CharField(max_length=220, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True)
    mattermost_sent_at = models.DateTimeField(null=True)
    mattermost_sent_channels = models.JSONField(default=dict, db_default={})
    monitoring_options = models.JSONField(default=dict, db_default={})
    deleted_at = models.DateTimeField(null=True)
    deleted_by = models.CharField(max_length=220, default="")

    class Meta:
        db_table = "oncall_requests"
        constraints = [models.UniqueConstraint(fields=("team_id", "period_year", "period_month", "revision"), name="uq_request_period_revision")]
        indexes = [
            models.Index(fields=("team_id", "status", "created_at"), name="ix_oncall_request_scope"),
            models.Index(fields=("period_year", "period_month", "status"), name="ix_request_period_status"),
        ]


class RequestAssignment(models.Model):
    request = models.ForeignKey(OncallRequest, on_delete=models.CASCADE, related_name="assignments")
    role = models.CharField(max_length=24)
    position = models.IntegerField()
    jalali_date = models.CharField(max_length=10)
    person_name = models.CharField(max_length=220)
    is_holiday = models.BooleanField(default=False)

    class Meta:
        db_table = "oncall_request_assignments"
        ordering = ("position", "id")
        constraints = [models.UniqueConstraint(fields=("request", "role", "position"), name="uq_request_assignment_position")]


class RequestEvent(models.Model):
    request = models.ForeignKey(OncallRequest, on_delete=models.CASCADE, related_name="events")
    event_type = models.CharField(max_length=30)
    actor_subject = models.CharField(max_length=220, default="")
    actor_name = models.CharField(max_length=220, default="")
    note = models.CharField(max_length=600, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "oncall_request_events"
        ordering = ("created_at", "id")
        indexes = [
            models.Index(fields=("request", "created_at"), name="ix_request_event_request_time"),
            models.Index(fields=("created_at",), name="ix_request_event_time"),
        ]


class NotificationState(models.Model):
    subject = models.CharField(max_length=220, primary_key=True)
    read_event_id = models.PositiveBigIntegerField(default=0)
    reminder_read_day = models.CharField(max_length=10, default="")

    class Meta:
        db_table = "notification_states"


class DataRevision(models.Model):
    key = models.CharField(max_length=120, primary_key=True)
    version = models.PositiveBigIntegerField(default=0)

    class Meta:
        db_table = "data_revisions"


class TeamMember(models.Model):
    team_id = models.CharField(max_length=80, db_index=True)
    role = models.CharField(max_length=24)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=160, default="")
    country_code = models.CharField(max_length=8, default="+98")
    phone = models.CharField(max_length=24, default="")
    email = models.CharField(max_length=160, default="")
    is_admin = models.BooleanField(default=False)

    class Meta:
        db_table = "team_members"
        constraints = [models.UniqueConstraint(fields=("team_id", "role", "first_name", "last_name"), name="uq_team_member_name")]


class ScheduleDraft(models.Model):
    team_id = models.CharField(max_length=80)
    year = models.IntegerField()
    month = models.IntegerField()
    day = models.IntegerField()
    count = models.IntegerField()
    assignments = models.JSONField(default=dict)
    distribution_notes = models.JSONField(default=dict)
    monitoring_options = models.JSONField(default=dict, db_default={})
    updated_by_subject = models.CharField(max_length=220, default="")
    updated_by_name = models.CharField(max_length=220, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "schedule_drafts"
        constraints = [models.UniqueConstraint(fields=("team_id", "year", "month", "day"), name="uq_schedule_draft_period")]


class AvailabilityNote(models.Model):
    team_id = models.CharField(max_length=80, db_index=True)
    member_name = models.CharField(max_length=220)
    year = models.IntegerField()
    month = models.IntegerField()
    day = models.IntegerField()
    shift = models.CharField(max_length=10, default="all", db_default="all")
    kind = models.CharField(max_length=12, default="unavailable", db_default="unavailable")
    description = models.CharField(max_length=800, default="")
    created_by_subject = models.CharField(max_length=220, default="")
    created_by_name = models.CharField(max_length=220, default="")
    created_by_email = models.CharField(max_length=220, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True)
    deleted_by = models.CharField(max_length=220, default="")

    class Meta:
        db_table = "availability_notes"
        indexes = [
            models.Index(fields=("team_id", "year", "month", "day"), name="ix_availability_note_team_date"),
            models.Index(fields=("team_id", "member_name"), name="ix_avail_note_team_member"),
        ]
