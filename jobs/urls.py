from django.urls import path

from . import views

urlpatterns = [
    path('', views.index, name='index'),
    path('api/status/', views.api_status, name='api_status'),
    path('api/profile/', views.api_profile, name='api_profile'),
    path('api/jobs/search/', views.api_jobs_search, name='api_jobs_search'),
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
