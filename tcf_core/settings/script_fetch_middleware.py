import logging

from django.conf import settings
from django.http import HttpResponseForbidden

from tcf_website.search.browse_helpers import is_browse_results_partial_request

logger = logging.getLogger(__name__)


def _is_script_request(request) -> bool:
    mode = request.headers.get("Sec-Fetch-Mode")
    return (
        request.headers.get("Sec-Fetch-Dest") == "empty"
        and mode is not None
        and mode != "navigate"
    )


def _is_site_xhr(request) -> bool:
    """Our own fetch() calls all send this header; pasted scraper loops usually don't."""
    return request.headers.get("X-Requested-With") == "XMLHttpRequest"


def _is_anonymous_allowed(request) -> bool:
    return (request.path == "/search/" and _is_site_xhr(request)) or (
        request.path == "/browse/" and is_browse_results_partial_request(request)
    )


def _is_allowed(request) -> bool:
    if request.user.is_authenticated:
        return _is_site_xhr(request)
    return _is_anonymous_allowed(request)


def _blocked_message() -> str:
    return (
        "Scraping theCourseForum is not allowed.\n"
        "Course listings and grade distributions are free to download as CSV at "
        f"{settings.DATA_SITE_URL}\n"
        "For access to review data, email support@thecourseforum.com\n"
    )


class ScriptFetchLoginMiddleware:
    """Block in-browser scripted requests and point scrapers to the open data site.

    Only requests a browser marks as script fetches (Sec-Fetch-Dest: empty) are
    checked. Logged-in users may make them only with X-Requested-With, which the
    site's own JS sends; anonymous users only for search autocomplete and browse
    results.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        mode = settings.SCRIPT_FETCH_LOGIN
        if mode == "off" or not _is_script_request(request) or _is_allowed(request):
            return self.get_response(request)

        logger.warning(
            "Unapproved script request: method=%s path=%s user=%s xff=%s ua=%s "
            "sec_fetch_mode=%s sec_fetch_site=%s",
            request.method,
            request.get_full_path(),
            request.user.pk if request.user.is_authenticated else "anon",
            request.headers.get("X-Forwarded-For", ""),
            request.headers.get("User-Agent", ""),
            request.headers.get("Sec-Fetch-Mode", ""),
            request.headers.get("Sec-Fetch-Site", ""),
        )
        if mode == "enforce":
            return HttpResponseForbidden(
                _blocked_message(), content_type="text/plain; charset=utf-8"
            )
        return self.get_response(request)
