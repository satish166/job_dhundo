from django.urls import path

from . import views

urlpatterns = [
    path('', views.index, name='index'),
    path('api/status/', views.api_status, name='api_status'),
    path('api/auth/me/', views.api_auth_me, name='api_auth_me'),
    path('api/auth/check-exists/', views.api_auth_check_exists, name='api_auth_check_exists'),
    path('api/auth/signup/', views.api_auth_signup, name='api_auth_signup'),
    path('api/auth/login/', views.api_auth_login, name='api_auth_login'),
    path('api/auth/logout/', views.api_auth_logout, name='api_auth_logout'),
    path('api/auth/google/start/', views.api_auth_google_start, name='api_auth_google_start'),
    path('api/auth/google/callback/', views.api_auth_google_callback, name='api_auth_google_callback'),
    path('api/email/status/', views.api_email_status, name='api_email_status'),
    path('api/email/connect-app-password/', views.api_email_connect_app_password, name='api_email_connect_app_password'),
    path('api/email/disconnect/', views.api_email_disconnect, name='api_email_disconnect'),
    path('api/email/sync/', views.api_email_sync, name='api_email_sync'),
    path('api/profile/', views.api_profile, name='api_profile'),
    path('api/profile/resume-upload/', views.api_profile_resume_upload, name='api_profile_resume_upload'),
    path('api/jobs/search/', views.api_jobs_search, name='api_jobs_search'),
    path('api/jobs/find-contact/', views.api_jobs_find_contact, name='api_jobs_find_contact'),
    path('api/jobs/match/', views.api_jobs_match, name='api_jobs_match'),
    path('api/jobs/followups/', views.api_jobs_followups, name='api_jobs_followups'),
    path('api/jobs/log/', views.api_jobs_log, name='api_jobs_log'),
    path('api/jobs/export/', views.api_tracker_export_csv, name='api_tracker_export_csv'),
    path('api/jobs/log/<path:dedupe_key>/', views.api_job_delete, name='api_job_delete'),
    path('api/jobs/parse/', views.api_jobs_parse, name='api_jobs_parse'),
    path('api/whatsapp/queue/', views.api_whatsapp_queue, name='api_whatsapp_queue'),
    path('api/apply/email/', views.api_apply_email, name='api_apply_email'),
    path('api/apply/whatsapp-sent/', views.api_apply_whatsapp_sent, name='api_apply_whatsapp_sent'),
    path('api/assistant/chat/', views.api_assistant_chat, name='api_assistant_chat'),
    path('api/assistant/voice/', views.api_assistant_voice, name='api_assistant_voice'),
]
