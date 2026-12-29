import base64
import binascii
import hmac
import os

from django.conf import settings
from django.http import HttpResponse


class SitePasswordMiddleware:
    """Protect the entire Django site with HTTP Basic Auth using SITE_PASSWORD."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        expected_password = os.environ.get('SITE_PASSWORD', '')
        if not expected_password:
            if settings.DEBUG:
                return self.get_response(request)
            return HttpResponse(
                'Service Unavailable: SITE_PASSWORD is not configured.',
                status=503,
                content_type='text/plain',
            )

        if not self._is_authorized(request.META.get('HTTP_AUTHORIZATION', ''), expected_password):
            response = HttpResponse('Unauthorized', status=401, content_type='text/plain')
            response['WWW-Authenticate'] = 'Basic realm="Job Dhundo"'
            return response

        return self.get_response(request)

    @staticmethod
    def _is_authorized(auth_header: str, expected_password: str) -> bool:
        if not auth_header:
            return False

        parts = auth_header.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != 'basic':
            return False

        try:
            raw_bytes = base64.b64decode(parts[1].strip(), validate=True)
        except (binascii.Error, ValueError):
            return False

        try:
            decoded = raw_bytes.decode('utf-8')
        except UnicodeDecodeError:
            decoded = raw_bytes.decode('latin-1')

        if ':' not in decoded:
            return False

        _, provided_password = decoded.split(':', 1)
        return hmac.compare_digest(
            provided_password.encode('utf-8'),
            expected_password.encode('utf-8'),
        )
