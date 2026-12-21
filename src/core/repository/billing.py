import datetime
import random
import time
from typing import List
from uuid import UUID

import requests
from requests import HTTPError, JSONDecodeError, RequestException

from src.config.envvar import EnvVars
from src.config.logger import console
from src.core.entity.billing import BillingUser, Charge, Invoice, InvoiceItem
from src.core.helpers import is_valid_uuid
from src.core.usecase.driven.billing.billing_fetch_user import BillingFetchUser
from src.core.usecase.driven.billing.billing_fetching_invoice import (
    BillingFetchingInvoice,
    NoDraftInvoiceFound,
)
from src.core.usecase.driven.billing.billing_updating_invoice import (
    BillingUpdatingInvoice,
)


def _request_with_retry(
    method: str, url: str, max_retries: int = 3, **kwargs
) -> requests.Response:
    """Make an HTTP request with exponential backoff and jitter retry logic.

    Retries on RequestException (timeout/connection errors), HTTP 5xx responses,
    and HTTP 429 (Too Many Requests). Between attempts, sleeps for
    ``2^attempt + random(0, 1)`` seconds, where attempt is zero-indexed.

    Args:
        method: HTTP method string (e.g. ``"GET"``, ``"POST"``).
        url: Target URL for the request
        max_retries: Max number of total attempts (default 3: 1 original + 2 retries)
        **kwargs: Additional keyword arguments forwarded to ``requests.request``.

    Returns:
        The successful :class:`requests.Response` object.

    Raises:
        RequestException: Re-raised from the last attempt if all retries are exhausted.
    """
    last_exc: Exception | None = None

    for attempt in range(max_retries):
        try:
            console.info(
                f"[billing_retry] {method.upper()} {url} — "
                f"attempt {attempt + 1}/{max_retries}"
            )
            resp = requests.request(method, url, **kwargs)

            # Retry on 5xx or 429
            if resp.status_code == 429 or resp.status_code >= 500:
                raise RequestException(
                    f"Retryable HTTP status {resp.status_code} for {url}"
                )

            return resp

        except RequestException as exc:
            last_exc = exc
            if attempt < max_retries - 1:
                delay = 2**attempt + random.uniform(0, 1)
                console.warning(
                    f"[billing_retry] Attempt {attempt + 1} failed: {exc}. "
                    f"Retrying in {delay:.2f}s…"
                )
                time.sleep(delay)
            else:
                console.error(
                    f"[billing_retry] All {max_retries} attempts failed for "
                    f"{method.upper()} {url}: {exc}"
                )

    if last_exc is None:
        raise ValueError("max_retries must be greater than zero")
    raise last_exc


class BillingService(BillingFetchUser, BillingFetchingInvoice, BillingUpdatingInvoice):
    def fetch_by_account_id(self, external_id: UUID) -> BillingUser:
        resp = _request_with_retry("GET", f"{EnvVars.BILLING_HOST}/user/{external_id}")
        json = resp.json()
        return BillingUser(
            json["id"],
            json["external_id"],
        )

    def get_current(self, external_id: UUID) -> Invoice:
        resp = _request_with_retry(
            "GET", f"{EnvVars.BILLING_HOST}/invoice/current?user_id={external_id}"
        )
        json = resp.json()
        if json["status"] != "Draft":
            raise NoDraftInvoiceFound("No invoice on status draft was fetched")
        return Invoice(
            json["id"],
            external_id,
            json["status"],
            json["created_at"],
        )

    def add_item(self, external_id: UUID, item_list: List[InvoiceItem]) -> Invoice:
        try:
            resp = _request_with_retry(
                "POST",
                f"{EnvVars.BILLING_HOST}/invoice",
                data={"external_user_id": external_id, "itens": item_list},
            )
            json = resp.json()
            invoice = Invoice(
                is_valid_uuid(json["id"]),
                is_valid_uuid(json["user_id"]),
                json["status"],
                datetime.datetime.strptime(json["created_at"], "%Y-%m-%d"),
            )
            return invoice
        except HTTPError as exc:
            console.error(exc)
            raise exc
        except JSONDecodeError as exc:
            console.error(exc)
            raise exc
        except RequestException as exc:
            console.error(exc)
            raise exc

    def charge(self, invoice_id: UUID) -> Charge:
        try:
            resp = _request_with_retry(
                "POST",
                f"{EnvVars.BILLING_HOST}/charge",
                data={"invoice_id": invoice_id},
            )
            json = resp.json()
            invoice = Charge(
                is_valid_uuid(json["id"]),
                is_valid_uuid(json["invoice_id"]),
                json["status"],
                json["payment_method_id"],
            )
            return invoice
        except HTTPError as exc:
            console.error(exc)
            raise exc
        except JSONDecodeError as exc:
            console.error(exc)
            raise exc
        except RequestException as exc:
            console.error(exc)
            raise exc
