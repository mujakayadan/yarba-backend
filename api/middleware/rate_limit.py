"""Rate limiting middleware for FastAPI."""

import time
from collections import defaultdict
from collections.abc import Callable

from fastapi import FastAPI, Request, Response, status
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.types import ASGIApp

from config.logging_config import get_logger

logger = get_logger(__name__)

# In-memory store for rate limiting
# Format: {ip_address: [(timestamp_sec, count), ...]}
RATE_LIMIT_STORE: dict[str, list[tuple[int, int]]] = defaultdict(list)
MAX_RATE_LIMIT_KEYS = 10_000

# Default rate limits
DEFAULT_RATE_LIMIT = 60  # requests per minute
DEFAULT_RATE_LIMIT_WINDOW = 60  # seconds

# PDF generation specific rate limits
PDF_RATE_LIMIT = 3  # requests per minute for PDF generation
PDF_RATE_LIMIT_WINDOW = 60  # seconds

# Route-specific rate limits
ROUTE_SPECIFIC_LIMITS = {
    # Pattern to match: (rate_limit, window)
    # More specific patterns should come before general ones
    "/api/v1/public/portfolio/reports": (5, 3600),
    "/api/v1/public/portfolio/chat": (10, 60),
    "/api/v1/public/portfolio/analytics/popular": (60, 60),
    "/api/v1/public/portfolio/events": (120, 60),
    "/api/v1/resumes/.*/pdf": (
        15,
        120,
    ),  # PDF generation endpoints - allows live template switching & previewing
    "/api/v1/resumes/": (30, 60),  # General resume endpoints
    "/api/v1/portfolio-websites/deployment-status": (
        60,
        60,
    ),  # Deployment status endpoint - allow more frequent polling but with limit
    "/api/v1/portfolio-websites/$": (
        60,
        60,
    ),  # Main portfolio website endpoint - allow more frequent polling but with limit
    "/api/v1/portfolio-websites/.*": (
        30,
        60,
    ),  # Other portfolio website endpoints
}


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Rate limiting middleware for FastAPI."""

    def __init__(
        self,
        app: ASGIApp,
        rate_limit: int = DEFAULT_RATE_LIMIT,
        window: int = DEFAULT_RATE_LIMIT_WINDOW,
        exclude_paths: list | None = None,
        get_key: Callable | None = None,
        route_specific_limits: dict[str, tuple[int, int]] | None = None,
    ):
        """Initialize rate limiting middleware.

        Args:
            app: FastAPI application
            rate_limit: Maximum number of requests per window
            window: Time window in seconds
            exclude_paths: List of paths to exclude from rate limiting
            get_key: Function to get the rate limit key (defaults to client IP)
            route_specific_limits: Dictionary of route patterns to (rate_limit, window) tuples
        """
        super().__init__(app)
        self.rate_limit = rate_limit
        self.window = window
        self.exclude_paths = exclude_paths or ["/docs", "/redoc", "/openapi.json", "/"]
        self.get_key = get_key or self._get_client_ip
        if route_specific_limits is None:
            self.route_specific_limits = ROUTE_SPECIFIC_LIMITS
        else:
            self.route_specific_limits = route_specific_limits

        logger.info(
            f"Rate limiting middleware initialized: {rate_limit} requests per {window} seconds"
        )
        logger.info(f"Route-specific rate limits: {self.route_specific_limits}")

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        """Process the request with rate limiting.

        Args:
            request: FastAPI request
            call_next: Next middleware in the chain

        Returns:
            Response: FastAPI response
        """
        # Skip rate limiting for excluded paths
        if self._is_excluded_path(request.url.path):
            return await call_next(request)

        # Get the appropriate rate limit and window for this path
        current_rate_limit = self.rate_limit
        current_window = self.window

        # Check for route-specific limits using regex patterns
        import re

        for pattern, (limit, window) in self.route_specific_limits.items():
            if re.search(pattern, request.url.path):
                current_rate_limit = limit
                current_window = window
                logger.debug(
                    f"Using route-specific limit for {request.url.path}: {limit} requests per {window} seconds"
                )
                break

        # Get rate limit key (usually client IP)
        key = f"{self.get_key(request)}:{request.url.path}"

        # Check rate limit
        is_rate_limited, headers = self._check_rate_limit(
            key, current_rate_limit, current_window
        )

        if is_rate_limited:
            logger.warning(f"Rate limit exceeded for {key} on {request.url.path}")
            return Response(
                content="Rate limit exceeded. Please try again later.",
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                headers=headers,
            )

        # Process the request
        response = await call_next(request)

        # Add rate limit headers to the response
        for header_name, header_value in headers.items():
            response.headers[header_name] = str(header_value)

        return response

    def _is_excluded_path(self, path: str) -> bool:
        for excluded in self.exclude_paths:
            if excluded == "/":
                if path == "/":
                    return True
            elif path.startswith(excluded):
                return True
        return False

    def _get_client_ip(self, request: Request) -> str:
        """Get the client IP address from the rightmost proxy hop or direct peer."""
        forwarded_for = request.headers.get("X-Forwarded-For")
        if forwarded_for:
            hops = [hop.strip() for hop in forwarded_for.split(",") if hop.strip()]
            if hops:
                return hops[-1]

        return request.client.host if request.client else "unknown"

    def _evict_stale_keys(self, now_sec: int, max_window: int) -> None:
        """Remove expired keys and enforce a bounded store size."""
        cutoff = now_sec - max_window
        stale_keys = [
            existing_key
            for existing_key, entries in RATE_LIMIT_STORE.items()
            if not any(ts > cutoff for ts, _ in entries)
        ]
        for stale_key in stale_keys:
            RATE_LIMIT_STORE.pop(stale_key, None)

        while len(RATE_LIMIT_STORE) >= MAX_RATE_LIMIT_KEYS:
            oldest_key = next(iter(RATE_LIMIT_STORE), None)
            if oldest_key is None:
                break
            RATE_LIMIT_STORE.pop(oldest_key, None)

    def _check_rate_limit(
        self, key: str, rate_limit: int, window: int
    ) -> tuple[bool, dict[str, str]]:
        """Check if the rate limit has been exceeded."""
        current_sec = int(time.time())
        time_window_start = current_sec - window

        entries = [
            (int(timestamp), count)
            for timestamp, count in RATE_LIMIT_STORE.get(key, [])
            if int(timestamp) > time_window_start
        ]
        if entries:
            RATE_LIMIT_STORE[key] = entries
        else:
            RATE_LIMIT_STORE.pop(key, None)

        request_count = sum(count for _, count in entries)
        is_rate_limited = request_count >= rate_limit

        if not is_rate_limited:
            if (
                key not in RATE_LIMIT_STORE
                and len(RATE_LIMIT_STORE) >= MAX_RATE_LIMIT_KEYS
            ):
                self._evict_stale_keys(current_sec, window)
            if entries and entries[-1][0] == current_sec:
                entries[-1] = (current_sec, entries[-1][1] + 1)
            else:
                entries.append((current_sec, 1))
            RATE_LIMIT_STORE[key] = entries
            recorded_count = request_count + 1
        else:
            recorded_count = request_count

        remaining = max(0, rate_limit - recorded_count)
        if entries:
            oldest_timestamp = min(timestamp for timestamp, _ in entries)
            reset_time = max(0, int(oldest_timestamp + window - current_sec))
        else:
            reset_time = window

        headers = {
            "X-RateLimit-Limit": str(rate_limit),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(reset_time),
        }

        return is_rate_limited, headers


def add_rate_limit_middleware(
    app: FastAPI,
    rate_limit: int = DEFAULT_RATE_LIMIT,
    window: int = DEFAULT_RATE_LIMIT_WINDOW,
    exclude_paths: list | None = None,
    route_specific_limits: dict[str, tuple[int, int]] | None = None,
):
    """Add rate limiting middleware to a FastAPI application.

    Args:
        app: FastAPI application
        rate_limit: Maximum number of requests per window
        window: Time window in seconds
        exclude_paths: List of paths to exclude from rate limiting
        route_specific_limits: Dictionary of route patterns to (rate_limit, window) tuples
    """
    app.add_middleware(
        RateLimitMiddleware,
        rate_limit=rate_limit,
        window=window,
        exclude_paths=exclude_paths,
        route_specific_limits=route_specific_limits,
    )
