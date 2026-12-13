"""Acme API client."""

from dataclasses import dataclass

DEFAULT_TIMEOUT = 30
MAX_RETRIES = 3


class AcmeError(Exception):
    """Raised when the Acme API returns an error."""


@dataclass
class ClientConfig:
    """Connection settings."""

    base_url: str = "https://api.acme.test"
    timeout: int = 30
    retries: int = 3


class Client:
    """Synchronous client for the Acme API."""

    def __init__(self, api_key, config=None):
        self.api_key = api_key
        self.config = config or ClientConfig()

    def get_user(self, user_id, include_profile=False):
        """Fetch a user by id. Returns None if the user does not exist."""
        data = self._request("GET", f"/users/{user_id}", {"profile": include_profile})
        if data is None:
            return None
        return data

    def list_orders(self, status="open", limit=50):
        """List orders, newest first."""
        orders = self._request("GET", "/orders", {"status": status, "limit": limit}) or []
        result = []
        for order in orders:
            if order.get("status") == status or status == "all":
                result.append(order)
        return result[:limit]

    def create_order(self, items, currency="USD"):
        """Create an order from a list of items."""
        if not items:
            raise AcmeError("an order needs at least one item")
        return self._request("POST", "/orders", {"items": items, "currency": currency})

    def cancel_order(self, order_id, reason=None):
        """Cancel an order."""
        return self._request("DELETE", f"/orders/{order_id}", {"reason": reason})

    def _build_headers(self):
        return {"Authorization": f"Bearer {self.api_key}"}

    def _request(self, method, path, params=None):
        headers = self._build_headers()
        return None


def parse_response(payload, strict=True):
    """Extract the data section of an API response."""
    if strict and "data" not in payload:
        raise AcmeError("malformed response")
    return payload.get("data", payload)


def format_price(cents, currency="USD"):
    """Format an integer number of cents as a price string."""
    return f"{cents / 100:.2f} {currency}"
