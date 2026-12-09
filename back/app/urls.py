from django.urls import path

from app import views
from app.notifications import notifications_view
from app.session import logout_view, session_view
from app.notif.views import dashboard_view as notif_dashboard_view, test_view as notif_test_view


urlpatterns = [
    path("api/auth/session", session_view),
    path("api/auth/logout", logout_view),
    path("api/notif", notif_dashboard_view),
    path("api/notif/test", notif_test_view),
    path("api/notifications", notifications_view),
    path("api/config", views.config_view),
    path("api/profile", views.profile_view),
    path("api/reports/oncall", views.oncall_report_view),
    path("api/teams", views.teams_view),
    path("api/teams/<str:team_id>/report", views.team_report_view),
    path("api/teams/<str:team_id>/members", views.team_members_view),
    path("api/teams/<str:team_id>/draft", views.schedule_draft_view),
    path("api/teams/<str:team_id>/template", views.team_template_view),
    path("api/calendar", views.calendar_view),
    path("api/workbook", views.workbook_view),
    path("api/export", views.export_view),
    path("api/availability-notes", views.availability_notes_view),
    path("api/availability-notes/<int:note_id>", views.availability_note_detail_view),
    path("api/requests", views.requests_view),
    path("api/requests/export", views.requests_export_view),
    path("api/requests/upload", views.request_upload_view),
    path("api/requests/finalize", views.requests_finalize_view),
    path("api/requests/<int:request_id>", views.request_detail_view),
    path("api/requests/<int:request_id>/review", views.request_review_view),
    path("api/requests/<int:request_id>/events", views.request_events_view),
    path("api/requests/<int:request_id>/export", views.request_export_view),
    path("api/mattermost/send", views.mattermost_send_view),
    path("api/final-exports", views.final_exports_view),
    path("api/final-exports/<int:export_id>", views.final_export_detail_view),
    path("api/final-exports/<int:export_id>/xlsx", views.final_export_detail_view, {"extension": "xlsx"}),
    path("api/final-exports/<int:export_id>/pdf", views.final_export_detail_view, {"extension": "pdf"}),
    path("api/schedules", views.schedules_view),
    path("api/schedules/suggest", views.schedule_suggest_view),
    path("api/schedules/insights", views.schedule_insights_view),
    path("api/schedules/<int:schedule_id>", views.schedule_detail_view),
    path("api/schedules/<int:schedule_id>/export", views.schedule_detail_view),
    path("healthz", views.health_view),
    path("readyz", views.readiness_view),
]
