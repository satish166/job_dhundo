"""URL configuration for job_dhundo project."""
from django.contrib import admin
from django.http import HttpResponse
from django.urls import include, path

FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="16" fill="#4f46e5"/>'
    '<circle cx="32" cy="32" r="16" fill="none" stroke="#fff" stroke-width="5"/>'
    '<polygon points="32,20 38,32 32,44 26,32" fill="#34d399"/>'
    '</svg>'
)


def favicon_view(request):
    return HttpResponse(FAVICON_SVG, content_type='image/svg+xml')


urlpatterns = [
    path('favicon.ico', favicon_view, name='favicon'),
    path('admin/', admin.site.urls),
    path('', include('jobs.urls')),
]
