"""Input rules shared by the web forms and the MCP tools."""

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    WithJsonSchema,
    model_validator,
)

from app.gst import PLACES_OF_SUPPLY, gstin_problem, hsn_sac_problem

VPA_RE = re.compile(r"[A-Za-z0-9._-]{2,255}@[A-Za-z][A-Za-z0-9]{1,63}")
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s.]+")


class HisaabError(Exception):
    """A problem the user (or Claude) can fix. The message is safe to show."""


def _strip(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _clean_number(value: Any) -> Any:
    """Accept '₹45,000' as well as 45000."""
    return re.sub(r"[₹,\s]", "", value) if isinstance(value, str) else value


def check_vpa(value: str) -> str:
    if value and not VPA_RE.fullmatch(value):
        raise ValueError("UPI ID must look like name@bank, for example asha@okhdfcbank")
    return value


def check_gstin(value: str) -> str:
    value = value.upper().replace(" ", "")
    if value and (problem := gstin_problem(value)):
        raise ValueError(problem)
    return value


def check_hsn_sac(value: str) -> str:
    value = value.replace(" ", "").replace(".", "")
    if problem := hsn_sac_problem(value):
        raise ValueError(problem)
    return value


_STATE_BY_NAME = {name.casefold(): code for code, name in PLACES_OF_SUPPLY.items()}
_STATE_BY_NAME |= {"outside india": "96", "export": "96", "abroad": "96", "andhra pradesh": "37"}


def check_state(value: str) -> str:
    """Accept a GST state code ('29') or a state name ('Karnataka'); store the code."""
    if not value:
        return ""
    if value.isdigit() and len(value) <= 2:
        value = value.zfill(2)
        if value in PLACES_OF_SUPPLY:
            return value
    elif code := _STATE_BY_NAME.get(value.casefold()):
        return code
    raise ValueError("state must be a GST state code such as 29 or a state name such as Karnataka")


def check_email(value: str) -> str:
    if value and not EMAIL_RE.fullmatch(value):
        raise ValueError("email must look like name@company.com")
    return value


def _one_line(value: str) -> str:
    value = " ".join(value.split())
    if not value:
        raise ValueError("cannot be empty")
    return value


Stripped = BeforeValidator(_strip)
Name = Annotated[str, Stripped, AfterValidator(_one_line), Field(max_length=120)]
# For these, an empty string means "clear this field".
Vpa = Annotated[str, Stripped, AfterValidator(check_vpa), Field(max_length=120)]
Gstin = Annotated[str, Stripped, Field(max_length=20), AfterValidator(check_gstin)]
StateCode = Annotated[
    str,
    Stripped,
    Field(max_length=60),
    AfterValidator(check_state),
    WithJsonSchema(
        {
            "type": "string",
            "description": "GST state code (e.g. 29) or state name (e.g. Karnataka); 96 or "
            "'outside India' for a client abroad",
        }
    ),
]
HsnSac = Annotated[
    str,
    Stripped,
    Field(max_length=12, description="HSN code (goods, 4/6/8 digits) or SAC code (services, e.g. 998391)"),
    AfterValidator(check_hsn_sac),
]
IdempotencyKey = Annotated[
    str,
    Stripped,
    Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9._:-]+$"),
]
Email = Annotated[str, Stripped, AfterValidator(check_email), Field(max_length=200)]
Address = Annotated[str, Stripped, Field(max_length=500)]
Notes = Annotated[str, Stripped, Field(max_length=2000)]
GstRate = Annotated[Literal[0, 5, 12, 18, 28], Field(description="GST percent: 0, 5, 12, 18 or 28")]
Status = Literal["draft", "sent", "client_marked_paid", "paid", "cancelled"]
StatusFilter = Literal["draft", "sent", "client_marked_paid", "paid", "cancelled", "overdue"]


def _number_schema(description: str, **limits: int) -> WithJsonSchema:
    """Show Claude a plain JSON number; Pydantic's own Decimal schema is much noisier."""
    return WithJsonSchema({"type": "number", "description": description, **limits})


class LineItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: Annotated[str, Stripped, Field(min_length=1, max_length=300, description="What was done")]
    quantity: Annotated[
        Decimal,
        BeforeValidator(_clean_number),
        Field(gt=0, le=100_000, decimal_places=3),
        _number_schema("Units or hours; decimals allowed, e.g. 1.5", exclusiveMinimum=0, maximum=100_000),
    ]
    unit_price_rupees: Annotated[
        Decimal,
        BeforeValidator(_clean_number),
        Field(ge=0, le=100_000_000, decimal_places=2),
        _number_schema("Rupees per unit, before GST, e.g. 45000", minimum=0, maximum=100_000_000),
    ]
    hsn_sac: HsnSac = ""


LineItems = Annotated[list[LineItemIn], Field(min_length=1, max_length=50)]


class InvoiceForm(BaseModel):
    """What the invoice editor submits."""

    client_name: Name
    client_email: Email = ""
    client_gstin: Gstin = ""
    client_address: Address = ""
    client_state: StateCode = ""
    place_of_supply: StateCode = ""
    line_items: LineItems
    gst_rate: GstRate = 0
    due_date: date
    notes: Notes = ""


class ProfileUpdate(BaseModel):
    """None leaves a field alone; an empty string clears it (except the business name)."""

    business_name: Name | None = None
    upi_id: Vpa | None = None
    gstin: Gstin | None = None
    state_code: StateCode | None = None
    address: Address | None = None
    reminders_enabled: bool | None = None

    @model_validator(mode="after")
    def _state_matches_gstin(self) -> "ProfileUpdate":
        if self.gstin:
            gstin_state = self.gstin[:2]
            if self.state_code and self.state_code != gstin_state:
                raise ValueError(f"state must match the GSTIN, which is registered in state {gstin_state}")
            self.state_code = gstin_state
        if self.state_code == "96":
            raise ValueError("state must be an Indian state for your own business")
        return self


class ClientIn(BaseModel):
    """A client in the address book."""

    name: Name
    email: Email = ""
    gstin: Gstin = ""
    address: Address = ""
    state_code: StateCode = ""

    @model_validator(mode="after")
    def _state_from_gstin(self) -> "ClientIn":
        if self.gstin:
            self.state_code = self.gstin[:2]
        return self


def friendly_errors(error: ValidationError) -> str:
    """Turn a Pydantic error into one sentence per problem."""
    problems = []
    for item in error.errors():
        where = ""
        for part in item["loc"]:
            where += f"[{part}]" if isinstance(part, int) else (f".{part}" if where else str(part))
        message = item["msg"].removeprefix("Value error, ")
        shown = item.get("input")
        got = f" (got {shown!r})" if isinstance(shown, str | int | float) and len(str(shown)) <= 60 else ""
        problems.append(f"{where}: {message}{got}")
    return "; ".join(problems)
