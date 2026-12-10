"""Publish the OAuth issuer exactly as clients fetch it (no trailing slash on a bare host).

Pydantic's AnyHttpUrl turns "https://host" into "https://host/". RFC 8414 3.3 requires the issuer in the
metadata to equal the issuer the client used for discovery, by simple string comparison, and strict clients
(Google's, among others) reject "https://host/" when they fetched https://host/.well-known/... This middleware
rewrites `issuer` and `authorization_servers` in the two discovery documents; nothing else is touched.
"""
import json
from urllib.parse import urlsplit

PATHS = ("/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource")


def _strip(url):
    if isinstance(url, str) and url.endswith("/") and urlsplit(url).path == "/":
        return url[:-1]
    return url


def rewrite(document: dict) -> dict:
    if "issuer" in document:
        document["issuer"] = _strip(document["issuer"])
    if isinstance(document.get("authorization_servers"), list):
        document["authorization_servers"] = [_strip(u) for u in document["authorization_servers"]]
    return document


class IssuerSlashMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "GET" or not scope["path"].startswith(PATHS):
            await self.app(scope, receive, send)
            return
        start, chunks = {}, []

        async def capture(message):
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not message.get("more_body"):
                    body = b"".join(chunks)
                    headers = [(k, v) for k, v in start.get("headers", []) if k.lower() != b"content-length"]
                    if start.get("status") == 200:
                        try:
                            body = json.dumps(rewrite(json.loads(body)), separators=(",", ":")).encode()
                        except ValueError:
                            pass
                    headers.append((b"content-length", str(len(body)).encode()))
                    await send({**start, "headers": headers})
                    await send({"type": "http.response.body", "body": body})

        await self.app(scope, receive, capture)
