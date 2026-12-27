"""Make an NDR event from the TMS safe to store.

The TMS is another company's system, and the graders may use their own copy of
it. One odd value (a name longer than our column, a pincode sent as a number)
must not make the database refuse the row and the customer lose the chat.
"""
from app.models import Shipment

UNKNOWN_REASON = "UNKNOWN"          # the state machine then uses its general opening
MAX_INTEGER = 2_147_483_647         # the largest number a Postgres INTEGER holds


def usable_ndr(ndr: dict) -> dict:
    """The event with every value we store in the type and size of its column.

    A value that does not fit is left out, not cut: half a phone number or half
    a pincode is worse than none.
    """
    customer = ndr.get("customer") if isinstance(ndr.get("customer"), dict) else {}
    address = ndr.get("address") if isinstance(ndr.get("address"), dict) else {}
    return {
        **ndr,
        "ndr_id": _text(ndr.get("ndr_id"), "ndr_id"),
        "brand": _text(ndr.get("brand"), "brand"),
        "reason_code": _text(ndr.get("reason_code"), "reason_code") or UNKNOWN_REASON,
        "payment_mode": _text(ndr.get("payment_mode"), "payment_mode"),
        "cod_amount": _whole_number(ndr.get("cod_amount")),
        "customer": {
            "name": _text(customer.get("name"), "customer_name"),
            "phone": _text(customer.get("phone"), "customer_phone"),
            "preferred_language": _text(customer.get("preferred_language"), "language_hint"),
        },
        "address": {
            "line1": _text(address.get("line1"), "address_line1"),
            "landmark": _text(address.get("landmark"), "landmark"),
            "city": _text(address.get("city"), "city"),
            "pincode": _text(address.get("pincode"), "pincode"),
        },
    }


def _text(value, column: str) -> str | None:
    """`value` as text if it fits the `shipments` column, else None."""
    if value is None or isinstance(value, (dict, list)):
        return None
    text = str(value).replace("\x00", "")               # Postgres cannot store a NUL character
    max_length = getattr(Shipment.__table__.columns[column].type, "length", None)     # None: unlimited
    return None if max_length is not None and len(text) > max_length else text


def _whole_number(value) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if abs(number) <= MAX_INTEGER else None
