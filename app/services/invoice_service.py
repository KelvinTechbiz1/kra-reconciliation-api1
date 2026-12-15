from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
import logging
import time

from app.core.config import get_settings
from app.schemas.invoice import Invoice, InvoiceSource, ReconciliationType
from app.core.sap_client import DOCUMENT_PIN_FIELD, SAPClient
from app.services.sap_mapper import PurchaseFieldMapping, map_sap_document_to_canonical_rows
from app.services.normalization import normalize_invoice_data
from app.utils.pin_utils import find_kra_pin, is_pin_attempt, is_placeholder_pin

logger = logging.getLogger(__name__)


def _backfill_pins_from_business_partners(
    sap_client_clone: SAPClient,
    raw_page: list[dict],
    pin_cache: dict[str, str],
    reconciliation_session_id: str,
) -> int:
    """Puts the best available KRA PIN in each document's FederalTaxID.

    SAP copies FederalTaxID onto a marketing document when it is posted, so a PIN added
    to the business partner later never appears on earlier invoices — and the row then
    reconciles as a PIN Mismatch against a KRA record that does have the PIN. Some
    companies also keep the PIN elsewhere and type "N/A" into FederalTaxID.

    Order: a PIN in the document's FederalTaxID, then its U_PinNo, then the business
    partner. A mistyped PIN on the document is left alone so it is still reported; filler
    such as "N/A" is cleared when no PIN is found.

    `pin_cache` is shared across pages so each CardCode is looked up at most once per
    load; codes with no PIN are cached as "" so misses are not retried either.
    Returns the number of documents actually filled in.
    """
    def card_code(doc: dict) -> str:
        return str(doc.get("CardCode") or "").strip()

    filled = 0
    unresolved = []
    for doc in raw_page:
        current = doc.get("FederalTaxID")
        if find_kra_pin(current):
            continue
        document_pin = find_kra_pin(doc.get(DOCUMENT_PIN_FIELD))
        if document_pin:
            doc["FederalTaxID"] = document_pin
            filled += 1
        elif not is_pin_attempt(current):
            unresolved.append(doc)

    needed = {card_code(doc) for doc in unresolved if card_code(doc)}
    unknown = sorted(needed - pin_cache.keys())
    if unknown:
        try:
            pin_cache.update(
                sap_client_clone.get_business_partner_pins(unknown, reconciliation_session_id)
            )
        except Exception as exc:
            # A supplementary lookup must never fail the reconciliation; the affected
            # rows simply keep the empty PIN they already had.
            logger.warning(
                f"[ReconciliationSession: {reconciliation_session_id}] Business Partner PIN lookup "
                f"failed for {len(unknown)} partner(s): {exc}; those PINs stay empty."
            )
        for code in unknown:
            pin_cache.setdefault(code, "")

    for doc in unresolved:
        resolved = pin_cache.get(card_code(doc), "")
        if resolved:
            doc["FederalTaxID"] = resolved
            filled += 1
        elif is_placeholder_pin(doc.get("FederalTaxID")):
            doc["FederalTaxID"] = ""
    return filled


def _fetch_endpoint_invoices(
    sap_client_clone: SAPClient,
    endpoint_name: str,
    source_doc_type: str,
    from_date: date,
    to_date: date,
    reconciliation_type: ReconciliationType,
    reconciliation_session_id: str,
    cu_field: str,
    page_size: int,
    base_amount_policy: str | None = None,
    vat_normalizer_override=None,
    unmapped_vat_policy: str | None = None,
    field_mapping: PurchaseFieldMapping | None = None,
) -> tuple[list[Invoice], int, int, int, float]:
    try:
        return _fetch_endpoint_invoices_with_client(
            sap_client_clone, endpoint_name, source_doc_type, from_date, to_date, reconciliation_type,
            reconciliation_session_id, cu_field, page_size, base_amount_policy, vat_normalizer_override,
            unmapped_vat_policy, field_mapping,
        )
    finally:
        sap_client_clone.logout()


def _fetch_endpoint_invoices_with_client(
    sap_client_clone: SAPClient,
    endpoint_name: str,
    source_doc_type: str,
    from_date: date,
    to_date: date,
    reconciliation_type: ReconciliationType,
    reconciliation_session_id: str,
    cu_field: str,
    page_size: int,
    base_amount_policy: str | None,
    vat_normalizer_override,
    unmapped_vat_policy: str | None,
    field_mapping: PurchaseFieldMapping | None,
) -> tuple[list[Invoice], int, int, int, float]:
    start_time = time.perf_counter()
    endpoint_invoices = []
    raw_doc_count = 0
    flattened_line_count = 0
    page_count = 0

    raw_pages = sap_client_clone.get_documents_pages(
        from_date.isoformat(),
        to_date.isoformat(),
        endpoint_name=endpoint_name,
        page_size=page_size,
        reconciliation_session_id=reconciliation_session_id,
        cu_field=cu_field,
        extra_select_fields=field_mapping.header_fields if field_mapping else None,
    )
    field_stats: dict[str, int] = {}

    bp_pin_cache: dict[str, str] = {}
    pins_backfilled = 0

    for raw_page in raw_pages:
        page_count += 1
        raw_doc_count += len(raw_page)
        pins_backfilled += _backfill_pins_from_business_partners(
            sap_client_clone, raw_page, bp_pin_cache, reconciliation_session_id
        )
        for raw_doc in raw_page:
            try:
                canonical_rows = map_sap_document_to_canonical_rows(
                    raw_doc,
                    source_document_type=source_doc_type,
                    endpoint_name=endpoint_name,
                    reconciliation_type=reconciliation_type.value,
                    reconciliation_session_id=reconciliation_session_id,
                    purchase_cu_source=cu_field,
                    base_amount_policy=base_amount_policy,
                    vat_normalizer_override=vat_normalizer_override,
                    unmapped_vat_policy=unmapped_vat_policy,
                    field_mapping=field_mapping,
                    stats=field_stats,
                )
                for row in canonical_rows:
                    normalized = normalize_invoice_data(
                        pin=row.pin,
                        partner_name=row.partner_name,
                        invoice_number=row.invoice_number,
                        invoice_date=row.invoice_date,
                        cu_number=row.cu_number,
                        vat_group=row.vat_group,
                        base_amount=row.base_amount,
                        allow_negative=True,
                    )
                    invoice = Invoice(**normalized, source=InvoiceSource.SAP)
                    if from_date <= invoice.invoice_date <= to_date:
                        endpoint_invoices.append(invoice)
                        flattened_line_count += 1
            except ValueError as ve:
                logger.error(
                    f"[ReconciliationSession: {reconciliation_session_id}] Normalization failed for SAP record from document {raw_doc.get('DocNum')}: {ve}"
                )
                raise
            except Exception as e:
                logger.error(
                    f"[ReconciliationSession: {reconciliation_session_id}] Error processing SAP document from {endpoint_name}: {e}"
                )
                raise

    elapsed = time.perf_counter() - start_time
    avg_page_time = (elapsed / page_count) if page_count > 0 else 0.0
    if field_mapping and field_mapping.is_custom:
        configured = ", ".join(f for f in (field_mapping.vat_field, field_mapping.amount_field) if f)
        if raw_doc_count and not field_stats.get("custom"):
            logger.warning(
                f"[ReconciliationSession: {reconciliation_session_id}] {endpoint_name}: the configured purchase "
                f"field(s) {configured} were empty on every document, so the standard SAP fields were used. "
                f"Check the field names under Settings."
            )
        elif field_stats.get("fallback"):
            logger.info(
                f"[ReconciliationSession: {reconciliation_session_id}] {endpoint_name}: {field_stats['fallback']} "
                f"document(s) had empty {configured} and used the standard SAP fields."
            )
    if pins_backfilled:
        logger.info(
            f"[ReconciliationSession: {reconciliation_session_id}] {endpoint_name}: recovered PINs for "
            f"{pins_backfilled} document(s) whose FederalTaxID held none."
        )
    logger.info(
        f"[ReconciliationSession: {reconciliation_session_id}] {endpoint_name} ({source_doc_type}) metrics: "
        f"Pages: {page_count}, Documents: {raw_doc_count}, Reconciliation Rows: {len(endpoint_invoices)}, "
        f"Total Time: {elapsed:.2f}s, Avg Page Time: {avg_page_time:.2f}s"
    )
    return endpoint_invoices, raw_doc_count, flattened_line_count, page_count, elapsed


def get_invoices(
    from_date: date,
    to_date: date,
    reconciliation_type: ReconciliationType = ReconciliationType.SALES,
    sap_client: SAPClient = None,
    reconciliation_session_id: str = "N/A",
    sales_cu_source: str = "U_CUINV",
    purchase_cu_source: str = "U_CUINV",
    page_size: int | None = None,
    base_amount_policy: str | None = None,
    vat_normalizer_override=None,
    unmapped_vat_policy: str | None = None,
    purchase_field_mapping: PurchaseFieldMapping | None = None,
) -> list[Invoice]:
    """
    Fetches Invoices and Credit Notes (Sales or Purchases) in parallel page-by-page from SAP Service Layer,
    maps them to CanonicalReconciliationRows, and returns a flattened list of Invoice objects.
    """
    if sap_client is None:
        sap_client = SAPClient()

    if page_size is None:
        page_size = get_settings().sap_page_size

    total_start_time = time.perf_counter()
    logger.info(
        f"[ReconciliationSession: {reconciliation_session_id}] Starting parallel SAP fetch for {reconciliation_type.value} (page_size={page_size})..."
    )

    endpoints = []
    if reconciliation_type == ReconciliationType.SALES:
        endpoints = [("Invoices", "Invoice"), ("CreditNotes", "CreditNote")]
    else:
        endpoints = [("PurchaseInvoices", "Invoice"), ("PurchaseCreditNotes", "CreditNote")]

    cu_field = sales_cu_source if reconciliation_type == ReconciliationType.SALES else purchase_cu_source
    field_mapping = purchase_field_mapping if reconciliation_type == ReconciliationType.PURCHASES else None

    all_invoices = []
    total_raw_documents = 0
    total_flattened_lines = 0
    total_pages = 0

    with ThreadPoolExecutor(max_workers=len(endpoints)) as executor:
        futures = [
            executor.submit(
                _fetch_endpoint_invoices,
                sap_client_clone=sap_client.clone(),
                endpoint_name=endpoint_name,
                source_doc_type=source_doc_type,
                from_date=from_date,
                to_date=to_date,
                reconciliation_type=reconciliation_type,
                reconciliation_session_id=reconciliation_session_id,
                cu_field=cu_field,
                page_size=page_size,
                base_amount_policy=base_amount_policy,
                vat_normalizer_override=vat_normalizer_override,
                unmapped_vat_policy=unmapped_vat_policy,
                field_mapping=field_mapping,
            )
            for endpoint_name, source_doc_type in endpoints
        ]

        for future in as_completed(futures):
            ep_invoices, raw_cnt, line_cnt, pages_cnt, _ = future.result()
            all_invoices.extend(ep_invoices)
            total_raw_documents += raw_cnt
            total_flattened_lines += line_cnt
            total_pages += pages_cnt

    total_elapsed = time.perf_counter() - total_start_time
    logger.info(
        f"[ReconciliationSession: {reconciliation_session_id}] Parallel SAP fetch complete: "
        f"Total Pages: {total_pages}, Total Documents: {total_raw_documents}, "
        f"Total Flattened Rows: {total_flattened_lines}, Total Time: {total_elapsed:.2f}s"
    )
    logger.info(f"[ReconciliationSession: {reconciliation_session_id}] Returned {len(all_invoices)} normalized records to caller")

    return all_invoices

