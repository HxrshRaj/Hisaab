"""End-to-end check of a running Hisaab, using the official MCP client.

    python scripts/mcp_smoke.py http://localhost:8000/mcp/<your-token>

It lists the tools, creates an invoice through create_invoice, then opens the
public link like a client would and checks the total, QR code and UPI link.
Note: this really creates an invoice in that account.
"""

import asyncio
import json
import sys

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

EXPECTED_TOOLS = {
    "create_invoice",
    "list_invoices",
    "get_invoice",
    "update_invoice",
    "mark_invoice_paid",
    "cancel_invoice",
    "get_summary",
    "update_business_profile",
    "send_payment_reminder",
    "list_clients",
    "save_client",
    "create_recurring_invoice",
}


def check(condition: bool, message: str) -> None:
    print(("PASS " if condition else "FAIL ") + message)
    if not condition:
        sys.exit(1)


async def main(url: str) -> None:
    async with streamablehttp_client(url) as (read, write, _), ClientSession(read, write) as session:
        info = await session.initialize()
        check(info.serverInfo.name == "Hisaab", f"connected to {info.serverInfo.name}")

        tools = {tool.name for tool in (await session.list_tools()).tools}
        check(tools == EXPECTED_TOOLS, f"{len(tools)} tools: {', '.join(sorted(tools))}")

        result = await session.call_tool(
            "create_invoice",
            {
                "client_name": "Smoke Test Pvt Ltd",
                "line_items": [
                    {"description": "November logo + brand guide", "quantity": 1, "unit_price_rupees": 45000}
                ],
                "due_in_days": 15,
                "gst_rate": 18,
                "notes": "Created by scripts/mcp_smoke.py",
            },
        )
        check(not result.isError, "create_invoice succeeded")
        invoice = result.structuredContent
        print(json.dumps(invoice, indent=2, ensure_ascii=False))
        check(invoice["total"] == "₹53,100.00", f"total is {invoice['total']}")

        bad = await session.call_tool("create_invoice", {"client_name": "X", "line_items": [], "gst_rate": 7})
        check(bad.isError, "bad input is refused: " + bad.content[0].text)

        listed = await session.call_tool("list_invoices", {"client_name": "Smoke Test"})
        numbers = [i["invoice_number"] for i in listed.structuredContent["invoices"]]
        check(invoice["invoice_number"] in numbers, "list_invoices finds it")

    page = httpx.get(invoice["public_link"], timeout=30)
    check(page.status_code == 200, f"public page {invoice['public_link']} opens")
    check("₹53,100.00" in page.text, "public page shows the total")
    check("<svg" in page.text and "<path" in page.text, "public page has the QR code")
    check("am=53100.00" in page.text and "upi://pay?" in page.text, "public page has the UPI link")

    wrong = httpx.post(url.rsplit("/", 1)[0] + "/wrong-token", json={}, timeout=30)
    check(wrong.status_code == 401, "a wrong token gets 401")
    print("All checks passed.")


if __name__ == "__main__":
    if len(sys.argv) != 2 or "/mcp/" not in sys.argv[1]:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1]))
