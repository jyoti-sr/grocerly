from django.urls import reverse


PWA_HEAD = '''
    <meta name="theme-color" content="#fffaf5">
    <meta name="color-scheme" content="light">
    <meta name="application-name" content="Grocerly">
    <link rel="manifest" href="/manifest.webmanifest">
    <link rel="apple-touch-icon" href="/pwa-icon-512.png">
    <script defer src="/static/inventory/pwa-register.js"></script>
'''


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


class PwaHeadMiddleware:
    """Attach the install metadata to every HTML page without duplicating templates."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        content_type = response.get("Content-Type", "")
        if (
            response.status_code == 200
            and "text/html" in content_type
            and not getattr(response, "streaming", False)
        ):
            content = response.content.decode(response.charset or "utf-8")
            if "</head>" in content and "manifest.webmanifest" not in content:
                response.content = content.replace("</head>", f"{PWA_HEAD}</head>", 1).encode(
                    response.charset or "utf-8"
                )
                response["Content-Length"] = str(len(response.content))
        return response
