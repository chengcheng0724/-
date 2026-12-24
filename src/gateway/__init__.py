"""FastAPI gateway package for DingTalk SSO, two-tier KB isolation, SSE proxy, and feedback loop."""

from .config import GatewaySettings

__all__ = ["GatewaySettings", "create_app"]


def create_app(settings: GatewaySettings | None = None):
    """Lazily import and construct the FastAPI application."""
    from .app import create_app as _create_app

    return _create_app(settings=settings)
