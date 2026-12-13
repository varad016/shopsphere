from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest

REGISTRY = CollectorRegistry()

HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Total number of HTTP requests",
    labelnames=("service", "method", "path", "status_code"),
    registry=REGISTRY,
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    labelnames=("service", "method", "path"),
    registry=REGISTRY,
)

HTTP_REQUEST_ERRORS_TOTAL = Counter(
    "http_request_errors_total",
    "Total number of HTTP 5xx error responses",
    labelnames=("service", "method", "path", "status_code"),
    registry=REGISTRY,
)

ORDER_PAYMENT_FAILURES_TOTAL = Counter(
    "order_payment_failures_total",
    "Total number of simulated payment failures",
    registry=REGISTRY,
)

ORDER_CHECKOUT_DURATION_SECONDS = Histogram(
    "order_checkout_duration_seconds",
    "End-to-end checkout duration in seconds",
    labelnames=("outcome",),
    registry=REGISTRY,
)

ORDER_CREATED_TOTAL = Counter(
    "order_created_total",
    "Total number of orders created by final status",
    labelnames=("status",),
    registry=REGISTRY,
)


def render_metrics() -> bytes:
    """Serialize Prometheus metrics in exposition text format."""
    return generate_latest(REGISTRY)
