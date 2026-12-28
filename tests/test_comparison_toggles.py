"""Per-company choice of which checks decide a paired invoice's status.

Some companies only want the CU number and the total compared; the PIN and the VAT
breakdown then must not flag a row. The CU number always pairs the invoices.
"""
from datetime import date
from decimal import Decimal

from app.domain.reconciliation_status import ReconciliationStatus
from app.schemas.invoice import Invoice, InvoiceSource
from app.services.reconciliation_service import reconcile_invoices


def _inv(source, cu, amount, vat="16", pin="", name="ACME LTD", day=3):
    return Invoice(
        pin=pin,
        partner_name=name,
        invoice_number="INV-1",
        invoice_date=date(2026, 11, day),
        cu_number=cu,
        vat_group=vat,
        base_amount=Decimal(amount),
        source=source,
    )


def _status(sap, kra, **flags):
    _, results = reconcile_invoices(sap, kra, amount_tolerance=Decimal("1.00"), **flags)
    assert len(results) == 1
    return results[0]


def test_pin_difference_ignored_when_pin_not_compared():
    sap = [_inv(InvoiceSource.SAP, "100", "500.00", pin="P051111111A")]
    kra = [_inv(InvoiceSource.KRA, "100", "500.00", pin="P052222222B")]

    assert _status(sap, kra).status == ReconciliationStatus.PIN_MISMATCH
    result = _status(sap, kra, compare_pin=False)
    assert result.status == ReconciliationStatus.MATCH
    assert result.pin_matches is True
    assert result.differences == []


def test_vat_difference_ignored_when_vat_not_compared():
    # Same total, booked under a different VAT rate.
    sap = [_inv(InvoiceSource.SAP, "100", "500.00", vat="0")]
    kra = [_inv(InvoiceSource.KRA, "100", "500.00", vat="16")]

    assert _status(sap, kra).status == ReconciliationStatus.VAT_MISMATCH
    result = _status(sap, kra, compare_vat=False)
    assert result.status == ReconciliationStatus.MATCH
    assert result.vat_match is True


def test_cu_and_total_only_still_flags_a_wrong_total():
    sap = [_inv(InvoiceSource.SAP, "100", "500.00", vat="0", pin="P051111111A")]
    kra = [_inv(InvoiceSource.KRA, "100", "450.00", vat="16")]

    result = _status(sap, kra, compare_vat=False, compare_pin=False)
    assert result.status == ReconciliationStatus.AMOUNT_MISMATCH
    assert [d.field.value for d in result.differences] == ["base_amount"]


def test_amount_not_compared_still_pairs_and_reports_missing():
    sap = [_inv(InvoiceSource.SAP, "100", "500.00"), _inv(InvoiceSource.SAP, "200", "10.00")]
    kra = [_inv(InvoiceSource.KRA, "100", "900.00")]

    summary, results = reconcile_invoices(
        sap, kra, amount_tolerance=Decimal("1.00"),
        compare_amount=False, compare_vat=False, compare_pin=False,
    )
    by_cu = {r.cu_number: r.status for r in results}
    assert by_cu == {"100": ReconciliationStatus.MATCH, "200": ReconciliationStatus.MISSING_IN_KRA}
    assert summary.matches == 1


def test_name_and_date_are_not_compared_by_default():
    sap = [_inv(InvoiceSource.SAP, "100", "500.00", name="ACME LTD", day=1)]
    kra = [_inv(InvoiceSource.KRA, "100", "500.00", name="ZEBRA TRADERS", day=20)]

    assert _status(sap, kra).status == ReconciliationStatus.MATCH


def test_name_difference_flagged_when_name_compared():
    sap = [_inv(InvoiceSource.SAP, "100", "500.00", name="ACME LTD")]
    kra = [_inv(InvoiceSource.KRA, "100", "500.00", name="ZEBRA TRADERS")]

    result = _status(sap, kra, compare_partner_name=True)
    assert result.status == ReconciliationStatus.NAME_MISMATCH
    assert [d.field.value for d in result.differences] == ["partner_name"]

    # Near-identical spellings and legal suffixes still match.
    kra_close = [_inv(InvoiceSource.KRA, "100", "500.00", name="Acme Limited")]
    assert _status(sap, kra_close, compare_partner_name=True).status == ReconciliationStatus.MATCH


def test_blank_name_on_one_side_is_not_flagged():
    # eTIMS sales exports often have no customer name.
    sap = [_inv(InvoiceSource.SAP, "100", "500.00", name="ACME LTD")]
    kra = [_inv(InvoiceSource.KRA, "100", "500.00", name="")]

    result = _status(sap, kra, compare_partner_name=True)
    assert result.status == ReconciliationStatus.MATCH
    assert result.partner_name_matches is True


def test_date_compared_within_tolerance():
    sap = [_inv(InvoiceSource.SAP, "100", "500.00", day=3)]
    kra_near = [_inv(InvoiceSource.KRA, "100", "500.00", day=5)]
    kra_far = [_inv(InvoiceSource.KRA, "100", "500.00", day=9)]

    assert _status(sap, kra_near, compare_date=True, date_tolerance_days=3).status == ReconciliationStatus.MATCH
    result = _status(sap, kra_far, compare_date=True, date_tolerance_days=3)
    assert result.status == ReconciliationStatus.DATE_MISMATCH
    assert result.date_match is False
    assert [(d.sap_value, d.kra_value) for d in result.differences] == [("2026-11-03", "2026-11-09")]


def test_name_and_date_together_are_multiple_mismatches():
    sap = [_inv(InvoiceSource.SAP, "100", "500.00", name="ACME LTD", day=1)]
    kra = [_inv(InvoiceSource.KRA, "100", "500.00", name="ZEBRA TRADERS", day=20)]

    result = _status(sap, kra, compare_partner_name=True, compare_date=True, date_tolerance_days=0)
    assert result.status == ReconciliationStatus.MULTIPLE_MISMATCHES


def test_summary_counts_invoices_and_lines_separately():
    # One SAP invoice with 16% and 0% lines, plus one SAP line without a CU number.
    sap = [
        _inv(InvoiceSource.SAP, "100", "300.00", vat="16"),
        _inv(InvoiceSource.SAP, "100", "200.00", vat="0"),
        _inv(InvoiceSource.SAP, "", "50.00"),
    ]
    # KRA has the same invoice split across two section files.
    kra = [
        _inv(InvoiceSource.KRA, "100", "300.00", vat="16"),
        _inv(InvoiceSource.KRA, "100", "200.00", vat="0"),
    ]

    summary, _ = reconcile_invoices(sap, kra, amount_tolerance=Decimal("1.00"))
    assert (summary.total_sap, summary.total_kra) == (3, 2)
    assert (summary.sap_invoices, summary.kra_invoices) == (2, 1)
    assert summary.matches == 1
    assert summary.completion_percentage == 50.0
