from django.urls import reverse


class PrivatePageNoIndexMiddleware:
    """Prevent private and account pages from being indexed by search engines."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        public_paths = {
            reverse("public_home"),
            reverse("robots_txt"),
            reverse("sitemap_xml"),
        }
        if request.path not in public_paths:
            response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        return response
