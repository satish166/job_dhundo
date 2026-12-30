"""URL configuration for job_dhundo project."""
from django.contrib import admin
from django.http import HttpResponse
from django.urls import include, path

FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<defs><linearGradient id="ujh-g-fav" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0%" stop-color="#4f46e5"/><stop offset="55%" stop-color="#7c3aed"/><stop offset="100%" stop-color="#10b981"/>'
    '</linearGradient></defs>'
    '<rect x="2" y="2" width="60" height="60" rx="16" fill="url(#ujh-g-fav)"/>'
    '<path d="M19 21V36C19 43.8 24.8 49 32 49C39.2 49 45 43.8 45 36V21" fill="none" stroke="#ffffff" stroke-width="6.5" stroke-linecap="round"/>'
    '<polygon points="32,14 34.5,19.5 40,22 34.5,24.5 32,30 29.5,24.5 24,22 29.5,19.5" fill="#6ee7b7"/>'
    '<circle cx="32" cy="22" r="2.2" fill="#ffffff"/>'
    '</svg>'
)


def favicon_view(request):
    return HttpResponse(FAVICON_SVG, content_type='image/svg+xml')


urlpatterns = [
    path('favicon.ico', favicon_view, name='favicon'),
    path('admin/', admin.site.urls),
    path('', include('jobs.urls')),
]
