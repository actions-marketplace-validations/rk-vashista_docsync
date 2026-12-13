# Acme Client

A tiny Python client for the Acme API.

## Installation

```bash
pip install acme-client
```

## Quickstart

```python
from acme.client import Client

client = Client(api_key="sk-test")
user = client.get_user(user_id=42)
orders = client.list_orders()
```

## Configuration

`ClientConfig` controls how the client talks to the API:

| Option | Default | Description |
|---|---|---|
| `base_url` | `https://api.acme.test` | API endpoint |
| `timeout` | `30` | Request timeout in seconds |
| `retries` | `3` | How many times a failed request is retried |

The module-level `DEFAULT_TIMEOUT` constant is 30 seconds.

## Users

Use `get_user(user_id, include_profile=False)` to fetch a user. It returns `None`
when the user does not exist.

## Orders

### Listing orders

`list_orders(status="open", limit=50)` returns up to 50 open orders, newest first.
Pass `status="all"` to include closed orders.

### Creating orders

`create_order(items, currency="USD")` creates an order. `items` must not be empty.
Prices are in USD unless you pass another `currency`.

### Cancelling orders

`cancel_order(order_id, reason=None)` cancels an order and optionally records a reason.

## Error handling

All API failures raise `AcmeError`:

```python
try:
    client.create_order([])
except AcmeError as err:
    print(err)
```

## Command line

```bash
acme sync --workers 4
acme sync --dry-run
```

The `--workers` flag sets the number of parallel workers (4 by default).
Use `--dry-run` to preview what would change.

## Server

The bundled server exposes `GET /health` for liveness probes.
