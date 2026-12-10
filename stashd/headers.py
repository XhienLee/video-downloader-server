"""Security headers on every response. Plain ASGI like gate.py, so streaming responses (events, ZIP) pass through.

The Content-Security-Policy only allows scripts and styles from Stashd itself, so a script injected through a video
title or channel name could not run even if the page failed to escape it once. Thumbnails of a link you have just
checked come straight from the platform over https, hence img-src https:. The page's font comes from Google Fonts, so exactly those two hosts are allowed."""
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; img-src 'self' https: data: blob:; "
       "font-src 'self' data: https://fonts.gstatic.com; connect-src 'self'; media-src 'self' blob:; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")
HEADERS = ((b"content-security-policy", CSP.encode()), (b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"))


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with(message):
            if message["type"] == "http.response.start":
                have = {k.lower() for k, _ in message.get("headers", [])}
                message = {**message, "headers": [*message.get("headers", []), *[h for h in HEADERS if h[0] not in have]]}
            await send(message)

        await self.app(scope, receive, send_with)
