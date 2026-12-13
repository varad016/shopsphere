import asyncio
import logging
import random
from dataclasses import dataclass
from uuid import UUID

import httpx

from app.config import Settings
from app.logging_config import request_id_ctx
from app.schemas import OrderItemIn

logger = logging.getLogger(__name__)


class ProductUnavailableError(Exception):
    """Raised when a requested product is missing or inactive in catalog."""

    def __init__(self, product_id: UUID, detail: str) -> None:
        self.product_id = product_id
        self.detail = detail
        super().__init__(detail)


class UpstreamUnavailableError(Exception):
    """Raised when catalog or inventory fails after retries or deadline."""

    def __init__(self, service: str, detail: str) -> None:
        self.service = service
        self.detail = detail
        super().__init__(detail)


@dataclass(frozen=True)
class CatalogProduct:
    """Authoritative product details fetched from catalog."""

    id: UUID
    name: str
    price_cents: int
    currency: str
    active: bool


@dataclass(frozen=True)
class ReserveResult:
    """Outcome of calling POST /internal/inventory/reserve."""

    reserved: bool
    insufficient_stock: bool
    failure_reason: str | None = None
    uncertain: bool = False


class ServiceHttpClient:
    """Resilient async HTTP client with timeouts, retries, backoff, and request-id propagation."""

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=settings.http_timeout_seconds)

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _base_headers(self, include_internal_token: bool = False) -> dict[str, str]:
        headers = {"X-Request-ID": request_id_ctx.get()}
        if include_internal_token and self.settings.internal_api_token:
            headers["X-Internal-Token"] = self.settings.internal_api_token
        return headers

    async def _request_with_retry(
        self,
        service: str,
        method: str,
        url: str,
        *,
        json: dict | None = None,
        include_internal_token: bool = False,
    ) -> httpx.Response:
        last_exc: Exception | None = None
        max_attempts = self.settings.http_max_retries + 1

        for attempt in range(max_attempts):
            try:
                response = await self._client.request(
                    method=method,
                    url=url,
                    json=json,
                    headers=self._base_headers(include_internal_token=include_internal_token),
                    timeout=self.settings.http_timeout_seconds,
                )
                if response.status_code < 500:
                    return response

                logger.warning(
                    "Upstream 5xx response",
                    extra={
                        "upstream": service,
                        "url": url,
                        "status_code": response.status_code,
                        "attempt": attempt + 1,
                    },
                )
                if attempt == max_attempts - 1:
                    raise UpstreamUnavailableError(
                        service,
                        f"{service} returned HTTP {response.status_code}",
                    )
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                last_exc = exc
                logger.warning(
                    "Upstream request error",
                    extra={
                        "upstream": service,
                        "url": url,
                        "attempt": attempt + 1,
                        "error": str(exc),
                    },
                )
                if attempt == max_attempts - 1:
                    raise UpstreamUnavailableError(
                        service,
                        f"{service} request failed: {exc}",
                    ) from exc

            delay = self.settings.http_backoff_base_seconds * (2**attempt)
            if delay > 0:
                jitter = random.uniform(0.0, min(0.05, delay * 0.2))
                await asyncio.sleep(delay + jitter)

        raise UpstreamUnavailableError(service, f"{service} unavailable: {last_exc}")

    async def fetch_product(self, product_id: UUID) -> CatalogProduct:
        """Fetch a single product from catalog."""
        url = f"{self.settings.catalog_base_url}/api/products/{product_id}"
        resp = await self._request_with_retry("catalog", "GET", url)
        if resp.status_code == 404:
            raise ProductUnavailableError(product_id, f"Product {product_id} not found")
        if resp.status_code >= 400:
            raise UpstreamUnavailableError("catalog", f"Catalog returned {resp.status_code}")

        data = resp.json()
        if not data.get("active", True):
            raise ProductUnavailableError(product_id, f"Product {product_id} is inactive")

        return CatalogProduct(
            id=UUID(str(data["id"])),
            name=str(data["name"]),
            price_cents=int(data["price_cents"]),
            currency=str(data.get("currency", "USD")),
            active=bool(data.get("active", True)),
        )

    async def fetch_products_concurrently(
        self,
        product_ids: list[UUID],
    ) -> dict[UUID, CatalogProduct]:
        """Fetch distinct products concurrently bounded by CATALOG_FETCH_DEADLINE_SECONDS."""
        semaphore = asyncio.Semaphore(10)

        async def _bounded_fetch(pid: UUID) -> CatalogProduct:
            async with semaphore:
                return await self.fetch_product(pid)

        try:
            products = await asyncio.wait_for(
                asyncio.gather(*(_bounded_fetch(pid) for pid in product_ids)),
                timeout=self.settings.catalog_fetch_deadline_seconds,
            )
        except TimeoutError as exc:
            raise UpstreamUnavailableError(
                "catalog",
                "Catalog lookup exceeded overall deadline",
            ) from exc

        return {product.id: product for product in products}

    async def reserve_stock(
        self,
        order_id: UUID,
        items: list[OrderItemIn],
    ) -> ReserveResult:
        """Call inventory reserve endpoint with retries; distinguishes 409 vs uncertain failure."""
        url = f"{self.settings.inventory_base_url}/internal/inventory/reserve"
        payload = {
            "order_id": str(order_id),
            "items": [
                {"product_id": str(item.product_id), "quantity": item.quantity}
                for item in items
            ],
        }
        try:
            resp = await self._request_with_retry(
                "inventory",
                "POST",
                url,
                json=payload,
                include_internal_token=True,
            )
        except UpstreamUnavailableError as exc:
            return ReserveResult(
                reserved=False,
                insufficient_stock=False,
                failure_reason=f"inventory_unavailable: {exc.detail}",
                uncertain=True,
            )

        if resp.status_code == 200:
            return ReserveResult(reserved=True, insufficient_stock=False)

        if resp.status_code in (404, 409):
            body = resp.json() if resp.content else {}
            detail = body.get("detail", "Insufficient stock")
            if isinstance(detail, str) and "product_id" in body:
                reason = (
                    f"insufficient_stock: {detail} for {body['product_id']} "
                    f"(requested {body.get('requested')}, available {body.get('available')})"
                )
            else:
                reason = f"insufficient_stock: {detail}"
            return ReserveResult(
                reserved=False,
                insufficient_stock=True,
                failure_reason=reason,
                uncertain=False,
            )

        return ReserveResult(
            reserved=False,
            insufficient_stock=False,
            failure_reason=f"inventory_error: HTTP {resp.status_code}",
            uncertain=True,
        )

    async def commit_stock(self, order_id: UUID) -> bool:
        """Call idempotent POST /internal/inventory/commit. Returns True on 200."""
        url = f"{self.settings.inventory_base_url}/internal/inventory/commit"
        try:
            resp = await self._request_with_retry(
                "inventory",
                "POST",
                url,
                json={"order_id": str(order_id)},
                include_internal_token=True,
            )
            if resp.status_code == 200:
                return True
            logger.error(
                "Inventory commit unexpected status",
                extra={"order_id": str(order_id), "status_code": resp.status_code},
            )
            return False
        except UpstreamUnavailableError as exc:
            logger.error(
                "Inventory commit failed",
                extra={"order_id": str(order_id), "error": exc.detail},
            )
            return False

    async def release_stock(self, order_id: UUID) -> bool:
        """Call idempotent POST /internal/inventory/release. Returns True on 200."""
        url = f"{self.settings.inventory_base_url}/internal/inventory/release"
        try:
            resp = await self._request_with_retry(
                "inventory",
                "POST",
                url,
                json={"order_id": str(order_id)},
                include_internal_token=True,
            )
            if resp.status_code == 200:
                return True
            logger.error(
                "Inventory release unexpected status",
                extra={"order_id": str(order_id), "status_code": resp.status_code},
            )
            return False
        except UpstreamUnavailableError as exc:
            logger.error(
                "Inventory release failed",
                extra={"order_id": str(order_id), "error": exc.detail},
            )
            return False
