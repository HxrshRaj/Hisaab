"""End-to-end check of Hisaab's OAuth connector flow, using the official MCP SDK's OAuth client.

    python scripts/oauth_smoke.py https://<host> <email> <password>

The SDK client does what Claude does: it gets a 401 from /mcp, reads the protected-resource
metadata, registers itself (dynamic client registration), and runs the authorization-code flow
with PKCE. Where a browser would show the consent page, this script signs in with the given
password account (the demo account works) and presses Allow. Then it lists the tools and reads
the summary with the bearer token it was given. Nothing is created in the account.
"""

import asyncio
import sys
from urllib.parse import parse_qs, urlsplit

import httpx
from mcp import ClientSession
from mcp.client.auth import OAuthClientProvider, TokenStorage
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

CALLBACK = "http://localhost:3999/callback"


class MemoryStorage(TokenStorage):
    def __init__(self):
        self.tokens: OAuthToken | None = None
        self.client: OAuthClientInformationFull | None = None

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, tokens):
        self.tokens = tokens

    async def get_client_info(self):
        return self.client

    async def set_client_info(self, client_info):
        self.client = client_info


def check(condition: bool, message: str) -> None:
    print(("PASS " if condition else "FAIL ") + message)
    if not condition:
        sys.exit(1)


async def main(base: str, email: str, password: str) -> None:
    base = base.rstrip("/")
    browser = httpx.AsyncClient(base_url=base, follow_redirects=False, timeout=60)
    result: dict[str, str] = {}

    async def redirect_handler(authorization_url: str) -> None:
        """Play the person in the browser: sign in, then allow access."""
        consent = (await browser.get(authorization_url)).headers["location"]
        page = await browser.get(consent)  # not signed in yet: sent to the login page
        login_page = await browser.get(page.headers["location"])
        csrf = login_page.text.split('name="csrf_token" value="')[1].split('"')[0]
        await browser.post(
            "/login",
            data={"email": email, "password": password, "csrf_token": csrf, "next": "/dashboard"},
        )
        page = await browser.get(consent)
        check("Allow" in page.text and page.status_code == 200, "consent page shown after sign-in")
        csrf = page.text.split('name="csrf_token" value="')[1].split('"')[0]
        request_value = consent.split("request=")[1]
        answer = await browser.post(
            "/oauth/consent", data={"request": request_value, "decision": "allow", "csrf_token": csrf}
        )
        query = parse_qs(urlsplit(answer.headers["location"]).query)
        result["code"], result["state"] = query["code"][0], query.get("state", [None])[0]

    async def callback_handler() -> tuple[str, str | None]:
        return result["code"], result["state"]

    auth = OAuthClientProvider(
        server_url=f"{base}/mcp",
        client_metadata=OAuthClientMetadata(
            client_name="Hisaab OAuth smoke test",
            redirect_uris=[CALLBACK],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
        ),
        storage=MemoryStorage(),
        redirect_handler=redirect_handler,
        callback_handler=callback_handler,
    )
    async with streamablehttp_client(f"{base}/mcp", auth=auth) as (read, write, _):
        async with ClientSession(read, write) as session:
            info = await session.initialize()
            check(info.serverInfo.name == "Hisaab", "initialized over OAuth")
            tools = (await session.list_tools()).tools
            check(len(tools) >= 12, f"{len(tools)} tools listed with the bearer token")
            summary = await session.call_tool("get_summary", {})
            check(not summary.isError, f"get_summary: outstanding {summary.structuredContent['outstanding']}")
    await browser.aclose()


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    asyncio.run(main(*sys.argv[1:]))
