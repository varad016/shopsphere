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

NOTIFICATION_MESSAGES_PROCESSED_TOTAL = Counter(
    "notification_messages_processed_total",
    "Total number of unique SQS notification messages processed and deleted",
    labelnames=("event_type",),
    registry=REGISTRY,
)

NOTIFICATION_MESSAGES_FAILED_TOTAL = Counter(
    "notification_messages_failed_total",
    "Total number of SQS notification messages that failed processing",
    labelnames=("reason",),
    registry=REGISTRY,
)

NOTIFICATION_MESSAGES_DUPLICATE_TOTAL = Counter(
    "notification_messages_duplicate_total",
    "Total number of duplicate SQS notification messages deduplicated",
    labelnames=("event_type",),
    registry=REGISTRY,
)

NOTIFICATION_PROCESSING_DURATION_SECONDS = Histogram(
    "notification_processing_duration_seconds",
    "Duration in seconds to process a single SQS notification message",
    labelnames=("outcome",),
    registry=REGISTRY,
)


def render_metrics() -> bytes:
    """Serialize Prometheus metrics in exposition text format."""
    return generate_latest(REGISTRY)
