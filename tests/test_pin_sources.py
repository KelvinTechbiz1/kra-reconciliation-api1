"""KRA PINs kept outside FederalTaxID: U_PinNo on the document, AdditionalID on the partner."""
import pytest

from app.core.sap_client import SAPClient
from app.services.invoice_service import _backfill_pins_from_business_partners
from app.utils.pin_utils import find_kra_pin

# Bound at import, before conftest's autouse fixture swaps it for a fake.
_get_documents_pages = SAPClient.get_documents_pages

PIN = "P051234567X"
OTHER = "A001234567B"


class _Response:
    def __init__(self, status_code, value=()):
        self.status_code = status_code
        self.text = ""
        self._value = list(value)

    def json(self):
        return {"value": self._value}


class _Partners:
    def __init__(self, pins):
        self.pins = pins

    def get_business_partner_pins(self, codes, session_id="N/A"):
        return {c: self.pins[c] for c in codes if c in self.pins}


@pytest.fixture(autouse=True)
def _clear_field_cache():
    SAPClient._no_document_pin_field.clear()
    yield
    SAPClient._no_document_pin_field.clear()


def _client(responder):
    client = SAPClient(base_url="http://sap.invalid", company_db="DB")
    client._ensure_session = lambda: None
    client.selects = []

    def request(method, url, params=None, cookies=None, headers=None):
        select = (params or {}).get("$select")
        client.selects.append(select)
        client.headers = headers
        return responder(select)

    client._execute_request_with_retry = request
    return client


@pytest.mark.parametrize("value, expected", [
    (PIN, PIN), (f" {PIN.lower()} ", PIN), ("P051 234 567X", PIN), (f"PIN: {PIN}", PIN),
    ("N/A", ""), (None, ""), ("P05123456X", ""), ("XP051234567X1", ""),
])
def test_find_kra_pin(value, expected):
    assert find_kra_pin(value) == expected


@pytest.mark.parametrize("doc, partner, expected", [
    ({"FederalTaxID": PIN, "U_PinNo": OTHER}, OTHER, PIN),       # the document's own PIN wins
    ({"FederalTaxID": "N/A", "U_PinNo": OTHER}, PIN, OTHER),     # then U_PinNo
    ({"FederalTaxID": "N/A"}, PIN, PIN),                         # then the partner
    ({"FederalTaxID": "0123456K"}, PIN, PIN),                    # an old VAT number is not a PIN
    ({"FederalTaxID": "N/A"}, None, ""),                         # filler never counts as a PIN
    ({"FederalTaxID": "P05123456X"}, PIN, "P05123456X"),         # a typo stays visible
])
def test_pin_source_order(doc, partner, expected):
    doc["CardCode"] = "C1"
    _backfill_pins_from_business_partners(_Partners({"C1": partner} if partner else {}), [doc], {}, "s")
    assert doc["FederalTaxID"] == expected


def test_partner_pin_falls_back_to_additional_id():
    client = _client(lambda select: _Response(200, [
        {"CardCode": "C1", "FederalTaxID": "N/A", "AdditionalID": PIN},
        {"CardCode": "C2", "FederalTaxID": OTHER, "AdditionalID": PIN},
        {"CardCode": "C3", "FederalTaxID": "N/A", "AdditionalID": "REG 12345"},
    ]))
    assert client.get_business_partner_pins(["C1", "C2", "C3"]) == {"C1": PIN, "C2": OTHER}
    assert client.headers == {"Prefer": "odata.maxpagesize=50"}


@pytest.mark.parametrize("status", [400, 404, 500])
def test_partner_lookup_survives_missing_additional_id(status):
    client = _client(lambda select: _Response(status) if "AdditionalID" in select
                     else _Response(200, [{"CardCode": "C1", "FederalTaxID": PIN}]))
    assert client.get_business_partner_pins(["C1"]) == {"C1": PIN}


def _load(client):
    return [d for page in _get_documents_pages(client, "2026-12-01", "2026-12-02", "Invoices", page_size=50) for d in page]


def test_document_pin_field_is_requested():
    client = _client(lambda select: _Response(200, [{"DocNum": 1}]))
    assert _load(client) == [{"DocNum": 1}]
    assert [s.endswith(",U_PinNo") for s in client.selects] == [True]


def test_company_without_pin_field_keeps_select_and_is_asked_once():
    client = _client(lambda select: _Response(400) if "U_PinNo" in select else _Response(200, [{"DocNum": 1}]))
    assert _load(client) == [{"DocNum": 1}]
    assert _load(client) == [{"DocNum": 1}]
    assert ["U_PinNo" in s for s in client.selects] == [True, False, False]


def test_unsupported_select_still_falls_back_to_full_documents():
    client = _client(lambda select: _Response(400) if select else _Response(200, [{"DocNum": 1}]))
    assert _load(client) == [{"DocNum": 1}]
    assert client.selects[-1] is None


@pytest.mark.parametrize("status", [403, 404, 500])
def test_pin_field_never_fails_a_load_whatever_the_error(status):
    client = _client(lambda select: _Response(status) if "U_PinNo" in select else _Response(200, [{"DocNum": 1}]))
    assert _load(client) == [{"DocNum": 1}]
    assert not SAPClient._no_document_pin_field  # may be a passing fault, so not remembered
