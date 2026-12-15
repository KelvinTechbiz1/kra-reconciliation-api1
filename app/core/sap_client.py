import datetime
import threading
import time
import logging
import urllib.parse
from typing import Any, Dict, Generator, List
import httpx

from app.core.config import get_settings
from app.core.exceptions import SAPConnectionError, SAPQueryError
from app.core.sap_tls import build_verify, is_untrusted_certificate_error
from app.schemas.invoice import ReconciliationType
from app.utils.pin_utils import find_kra_pin, is_pin_attempt

logger = logging.getLogger(__name__)

# Some Service Layer installs (SLD/SAML authentication) reject one of two logins made by the
# same user at the same instant with HTTP 500 "SAML Login Failed" (code 299). Logins for the
# same server, database and user are therefore made one at a time within this process.
_login_locks: Dict[tuple, threading.Lock] = {}
_login_locks_guard = threading.Lock()

LOGIN_ATTEMPTS = 3
LOGIN_RETRY_DELAY_SECONDS = 1.0


def _login_lock(base_url: str, company_db: str, username: str) -> threading.Lock:
    key = (base_url, company_db, username)
    with _login_locks_guard:
        return _login_locks.setdefault(key, threading.Lock())


# UDF some companies use for the KRA PIN on the document itself.
DOCUMENT_PIN_FIELD = "U_PinNo"


class SAPClient:
    """
    HTTP Client for connecting to the SAP Business One Service Layer.
    Handles Login authentication, dynamic session cookie caching, proactive session renewal,
    transient failure retries with exponential backoff, and OData pagination.
    """

    ENDPOINT_MAP = {
        ReconciliationType.SALES: "Invoices",
        ReconciliationType.PURCHASES: "PurchaseInvoices"
    }

    # (base_url, company_db, endpoint) whose documents have no DOCUMENT_PIN_FIELD, so it is
    # only asked for once per process rather than on every load.
    _no_document_pin_field: set = set()

    def __init__(
        self,
        base_url: str = "",
        username: str = "",
        password: str = "",
        company_db: str = "",
        verify_ssl: bool = True,
        ca_certificate: str | None = None,
    ):
        self.base_url = str(base_url).rstrip("/") if base_url else ""
        self.username = username
        self.password = password
        self.company_db = company_db
        self.verify_ssl = verify_ssl
        self.ca_certificate = ca_certificate

        # Initialize httpx Client
        self.client = httpx.Client(
            verify=build_verify(self.verify_ssl, self.ca_certificate),
            timeout=get_settings().sap_request_timeout,
        )
        self.session_id = None
        self.cookies = {}
        self.session_expiry = None

    @classmethod
    def from_connection(cls, connection) -> "SAPClient":
        """Build a client from a per-company SAP connection record."""
        return cls(
            base_url=connection.base_url,
            username=connection.username,
            password=connection.password,
            company_db=connection.company_db,
            verify_ssl=connection.verify_ssl,
            ca_certificate=connection.ca_certificate,
        )

    def clone(self) -> "SAPClient":
        """
        Creates a new independent SAPClient instance with matching connection parameters.
        State (session_id, cookies, session_expiry, httpx.Client) is NOT copied.
        """
        return SAPClient(
            base_url=self.base_url,
            username=self.username,
            password=self.password,
            company_db=self.company_db,
            verify_ssl=self.verify_ssl,
            ca_certificate=self.ca_certificate,
        )

    def login(self) -> None:
        """
        Logs in to the SAP Service Layer and caches session cookies and timeout.
        Raises SAPConnectionError on failure.
        """
        if not self.base_url:
            raise SAPConnectionError("SAP_BASE_URL is not configured.")

        login_url = f"{self.base_url}/Login"
        payload = {
            "CompanyDB": self.company_db,
            "UserName": self.username,
            "Password": self.password
        }

        logger.info("SAP Service Layer: Initiating Login request...")
        start_time = time.perf_counter()
        with _login_lock(self.base_url, self.company_db, self.username):
            for attempt in range(1, LOGIN_ATTEMPTS + 1):
                try:
                    response = self.client.post(login_url, json=payload)
                except httpx.RequestError as exc:
                    logger.error(f"SAP Service Layer Login failed due to connection error: {exc}")
                    if is_untrusted_certificate_error(exc):
                        raise SAPConnectionError(
                            "SAP Service Layer SSL certificate is not trusted. "
                            "Trust the server's certificate in Settings > SAP Connection."
                        )
                    raise SAPConnectionError(f"Connection to SAP Service Layer failed: {exc}")
                # 5xx on Login (e.g. "SAML Login Failed") is transient; wrong credentials are 401.
                if response.status_code < 500 or attempt == LOGIN_ATTEMPTS:
                    break
                logger.warning(
                    f"SAP Service Layer Login returned {response.status_code} "
                    f"(attempt {attempt} of {LOGIN_ATTEMPTS}); retrying..."
                )
                time.sleep(LOGIN_RETRY_DELAY_SECONDS * attempt)

        if response.status_code != 200:
            logger.error(f"SAP Service Layer Login returned status {response.status_code}: {response.text}")
            raise SAPConnectionError(f"SAP Login failed (HTTP {response.status_code}): {response.text}")

        try:
            data = response.json()
        except ValueError:
            logger.error("SAP Service Layer Login returned invalid JSON.")
            raise SAPConnectionError("SAP Login failed: Service Layer did not return valid JSON.")

        self.session_id = data.get("SessionId")
        if not self.session_id:
            logger.error("SAP Service Layer Login response missing SessionId.")
            raise SAPConnectionError("SAP Login failed: Response missing SessionId.")

        self.cookies = dict(response.cookies)

        # Dynamic timeout renewal (B1 session timeout is in minutes)
        timeout_mins = int(data.get("SessionTimeout", 30))
        # Proactively refresh 2 minutes before expiry
        self.session_expiry = datetime.datetime.now() + datetime.timedelta(minutes=max(timeout_mins - 2, 1))
        elapsed_ms = (time.perf_counter() - start_time) * 1000.0
        logger.info(f"SAP Service Layer: Login successful (took {elapsed_ms:.1f}ms).")

    def logout(self) -> None:
        """Ends the Service Layer session (best effort) and closes the HTTP client.

        Without this every fetch leaves its sessions open on the SAP server until they time out.
        """
        try:
            if self.session_id:
                self.client.post(f"{self.base_url}/Logout", cookies=self.cookies)
        except Exception as exc:  # never let cleanup hide the real result
            logger.warning(f"SAP Service Layer Logout failed: {exc}")
        finally:
            self.session_id = None
            self.cookies = {}
            self.session_expiry = None
            self.client.close()

    def _ensure_session(self) -> None:
        """
        Ensures a valid session is active. Re-authenticates if expired.
        """
        if not self.session_id or not self.session_expiry or datetime.datetime.now() >= self.session_expiry:
            self.login()

    def _execute_request_with_retry(
        self, method: str, url: str, params: Dict[str, Any] = None, cookies: Dict[str, str] = None,
        headers: Dict[str, str] = None,
    ) -> httpx.Response:
        """
        Executes an HTTP request with transient retry logic (exponential backoff) for idempotent GETs.
        """
        attempts = 3
        backoff = 1.0

        for i in range(attempts):
            try:
                response = self.client.request(method, url, params=params, cookies=cookies, headers=headers)
                # Check for session expiration
                if response.status_code == 401:
                    logger.warning("SAP Service Layer session expired/invalid. Re-authenticating...")
                    self.login()
                    # Use new cookies
                    cookies = self.cookies
                    # Retry immediate request after re-login
                    response = self.client.request(method, url, params=params, cookies=cookies, headers=headers)

                if response.status_code == 200 or method != "GET":
                    return response

                # Retry for server errors (502, 503, 504)
                if response.status_code in (502, 503, 504) and method == "GET":
                    logger.warning(
                        f"SAP GET request returned {response.status_code}. Retry attempt {i+1} of {attempts}..."
                    )
                else:
                    return response
            except (httpx.ConnectError, httpx.TimeoutException) as exc:
                if method != "GET":
                    raise SAPConnectionError(f"SAP Request failed: {exc}")
                logger.warning(
                    f"SAP GET request failed due to connection/timeout error: {exc}. Retry attempt {i+1} of {attempts}..."
                )
                if i == attempts - 1:
                    raise SAPConnectionError(f"SAP Service Layer connection failed after {attempts} attempts: {exc}")

            time.sleep(backoff)
            backoff *= 2.0

        raise SAPConnectionError(f"SAP Service Layer returned transient error after {attempts} attempts.")

    # Roughly 25 characters per CardCode clause, so a chunk of this size keeps the query
    # string well inside typical Service Layer and reverse-proxy URL limits.
    BP_LOOKUP_CHUNK_SIZE = 50

    def get_business_partner_pins(
        self,
        card_codes: List[str],
        reconciliation_session_id: str = "N/A",
    ) -> Dict[str, str]:
        """Reads the KRA PIN from the BusinessPartners master for the given CardCodes.

        Uses FederalTaxID, or AdditionalID when that is where the PIN was entered.

        A marketing document's FederalTaxID is a snapshot copied from the business partner
        when the document was posted. A KRA PIN added to the BP master afterwards never
        reaches documents that already exist, so the invoice reports no PIN even though
        SAP has one. This lookup lets the caller fill that gap.

        Returns {CardCode: PIN} for partners that have one; codes with no PIN are omitted.

        Never raises. A failed lookup leaves the PIN empty — exactly the behaviour before
        this fallback existed. Reconciliation must not fail because a supplementary
        lookup did.
        """
        wanted = sorted({str(code).strip() for code in card_codes if code and str(code).strip()})
        if not wanted:
            return {}

        self._ensure_session()
        url = f"{self.base_url}/BusinessPartners"
        pins: Dict[str, str] = {}

        for start in range(0, len(wanted), self.BP_LOOKUP_CHUNK_SIZE):
            chunk = wanted[start:start + self.BP_LOOKUP_CHUNK_SIZE]
            # A quote in a CardCode would break out of the OData literal. B1 does not
            # permit one, so skipping such a code is safer than escaping it.
            clauses = " or ".join(f"CardCode eq '{code}'" for code in chunk if "'" not in code)
            if not clauses:
                continue
            # Without maxpagesize SAP returns its default page (20) and drops the rest.
            headers = {"Prefer": f"odata.maxpagesize={self.BP_LOOKUP_CHUNK_SIZE}"}
            try:
                for fields in ("CardCode,FederalTaxID,AdditionalID", "CardCode,FederalTaxID"):
                    response = self._execute_request_with_retry(
                        "GET", url, params={"$select": fields, "$filter": clauses},
                        cookies=self.cookies, headers=headers,
                    )
                    if response.status_code == 200:
                        break
                if response.status_code != 200:
                    logger.warning(
                        f"[ReconciliationSession: {reconciliation_session_id}] BusinessPartners PIN lookup "
                        f"returned HTTP {response.status_code} for {len(chunk)} partner(s); "
                        f"those PINs stay empty."
                    )
                    continue
                for partner in response.json().get("value", []) or []:
                    code = str(partner.get("CardCode") or "").strip()
                    tax_id = str(partner.get("FederalTaxID") or "").strip()
                    pin = find_kra_pin(tax_id) or find_kra_pin(partner.get("AdditionalID"))
                    if not pin and is_pin_attempt(tax_id):
                        pin = tax_id
                    if code and pin:
                        pins[code] = pin
            except Exception as exc:
                logger.warning(
                    f"[ReconciliationSession: {reconciliation_session_id}] BusinessPartners PIN lookup "
                    f"failed for {len(chunk)} partner(s): {exc}; those PINs stay empty."
                )
                continue

        return pins

    def get_documents_pages(
        self,
        from_date: str,
        to_date: str,
        endpoint_name: str,
        page_size: int | None = None,
        reconciliation_session_id: str = "N/A",
        cu_field: str = "U_CUINV",
        extra_select_fields: List[str] | None = None,
    ) -> Generator[List[Dict[str, Any]], None, None]:
        """
        Fetches SAP documents (Invoices or Credit Notes) page-by-page from Service Layer filtered by date range.
        Traverses @odata.nextLink exactly as returned by SAP.
        Yields raw document lists (pages) to keep memory footprint low.
        """
        if page_size is None:
            raise ValueError("page_size must be explicitly provided by caller (Settings/Service layer).")

        self._ensure_session()

        # OData filter query — Population Filter (exclude cancelled invoices based on default ingestion policy)
        # TODO: Move to configurable ingestion policy in settings if needed
        filter_str = f"DocDate ge '{from_date}' and DocDate le '{to_date}'  and Cancelled eq 'tNO'"
        params = {"$filter": filter_str}
        if page_size and page_size > 0:
            params["$top"] = str(page_size)

        # Try optimizing with $select if supported. Falling back if query returns HTTP 400.
        # cu_field is the configured SAP field holding the CU number (U_CUINV for sales,
        # configurable for purchases) so we only fetch what we need.
        # CardCode is needed to fall back to the Business Partner master when the document
        # itself carries no FederalTaxID — see get_business_partner_pins().
        # extra_select_fields carries configured header-level fields (e.g. a purchase VAT code
        # UDF); line-level fields need nothing extra since DocumentLines arrive whole.
        select_fields = ["CardCode", "FederalTaxID", "CardName", "DocNum", "DocDate", cu_field, "DocumentLines", "DocumentSubType"]
        for field in extra_select_fields or []:
            if field not in select_fields:
                select_fields.append(field)
        pin_field_key = (self.base_url, self.company_db, endpoint_name)
        use_pin_field = pin_field_key not in self._no_document_pin_field and DOCUMENT_PIN_FIELD not in select_fields
        select_str = ",".join(select_fields)
        params_with_select = {**params, "$select": select_str}

        url = f"{self.base_url}/{endpoint_name}"
        next_url = url
        use_select = True
        pin_field_rejected = False

        logger.info(
            f"[ReconciliationSession: {reconciliation_session_id}] Fetching {endpoint_name} from SAP for range {from_date} to {to_date}"
        )

        page_number = 0
        total_rows = 0
        total_start = time.perf_counter()
        page_latencies = []
        total_json_parse = 0.0
        use_prefer = page_size and page_size > 0
        request_headers = {"Prefer": f"odata.maxpagesize={page_size}"} if use_prefer else None

        # When using Prefer: odata.maxpagesize, omit $top — SAP treats $top as a total limit
        # and would cap the result set. Prefer alone controls the page size.
        if use_prefer:
            params.pop("$top", None)
            params_with_select.pop("$top", None)

        while next_url:
            page_number += 1
            page_start = time.perf_counter()
            current_params = None
            if next_url == url:
                current_params = params_with_select if use_select else params
                if use_select and use_pin_field:
                    current_params = {**current_params, "$select": f"{select_str},{DOCUMENT_PIN_FIELD}"}
            else:
                # SAP treats $top as a total result limit, decrementing it per page.
                # Reset $top to the original page_size so pagination doesn't stop early.
                if page_size:
                    parsed = urllib.parse.urlparse(next_url)
                    query_params = dict(urllib.parse.parse_qsl(parsed.query))
                    if "$top" in query_params:
                        query_params["$top"] = str(page_size)
                        next_url = urllib.parse.urlunparse(
                            parsed._replace(query=urllib.parse.urlencode(query_params))
                        )

            # Build the effective request URL for logging
            req_url = next_url
            if current_params:
                parsed = urllib.parse.urlparse(next_url)
                existing_params = dict(urllib.parse.parse_qsl(parsed.query))
                merged = {**existing_params, **{k: v for k, v in current_params.items() if v is not None}}
                req_url = urllib.parse.urlunparse(parsed._replace(query=urllib.parse.urlencode(merged)))

            logger.info(
                f"[ReconciliationSession: {reconciliation_session_id}] Pagination page {page_number}: "
                f"GET {req_url}"
            )

            try:
                response = self._execute_request_with_retry(
                    "GET", next_url, params=current_params, cookies=self.cookies,
                    headers=request_headers,
                )
            except SAPConnectionError as exc:
                logger.error(
                    f"[ReconciliationSession: {reconciliation_session_id}] Connection error fetching SAP documents: {exc}"
                )
                raise

            # Most companies have no PIN field on the document: ask again without it. Any
            # error counts, so this optional field can never be what fails a load.
            if response.status_code != 200 and next_url == url and use_select and use_pin_field:
                use_pin_field = False
                pin_field_rejected = response.status_code == 400
                continue

            # Fallback if $select is not supported (OData version mismatch / projection unsupported)
            if response.status_code == 400 and next_url == url and use_select:
                logger.warning(
                    f"[ReconciliationSession: {reconciliation_session_id}] SAP returned HTTP 400 with select projection. Retrying without $select projection..."
                )
                use_select = False
                continue

            if response.status_code != 200:
                logger.error(
                    f"[ReconciliationSession: {reconciliation_session_id}] SAP Query failed with status {response.status_code}: {response.text}"
                )
                raise SAPQueryError(f"SAP documents query failed (HTTP {response.status_code}): {response.text}")

            if pin_field_rejected and use_select:
                # Same query worked without the field, so the field was the problem.
                self._no_document_pin_field.add(pin_field_key)

            json_start = time.perf_counter()
            try:
                data = response.json()
            except ValueError:
                logger.error(
                    f"[ReconciliationSession: {reconciliation_session_id}] SAP returned non-JSON data: {response.text}"
                )
                raise SAPQueryError("SAP documents query returned invalid JSON.")
            json_elapsed = time.perf_counter() - json_start
            total_json_parse += json_elapsed

            documents_page = data.get("value", [])
            page_elapsed = time.perf_counter() - page_start
            page_latencies.append(page_elapsed)

            yield documents_page
            total_rows += len(documents_page)

            # Traverse @odata.nextLink exactly as returned by SAP
            next_link = data.get("odata.nextLink") or data.get("@odata.nextLink")

            logger.info(
                f"[ReconciliationSession: {reconciliation_session_id}] Pagination page {page_number} result: "
                f"returned {len(documents_page)} rows, "
                f"raw nextLink={next_link!r}, "
                f"page_time={page_elapsed*1000:.1f}ms, "
                f"json_parse={json_elapsed*1000:.1f}ms"
            )

            if next_link:
                if next_link.startswith("http"):
                    next_url = next_link
                else:
                    # If relative, construct using base URL
                    next_url = f"{self.base_url}/{next_link}"
            else:
                next_url = None

        total_elapsed = time.perf_counter() - total_start
        avg_page = (sum(page_latencies) / len(page_latencies) * 1000) if page_latencies else 0

        logger.info(
            f"[ReconciliationSession: {reconciliation_session_id}] Pagination complete: "
            f"{endpoint_name} fetched {total_rows} rows across {page_number} page(s) "
            f"in {total_elapsed*1000:.0f}ms total. "
            f"Avg page: {avg_page:.0f}ms, "
            f"JSON parse total: {total_json_parse*1000:.0f}ms "
            f"({((total_json_parse / total_elapsed)*100) if total_elapsed else 0:.0f}% of total)"
        )
