# Acme Guide

## Timeouts and retries

By default a request times out after 30 seconds (`ClientConfig.timeout`) and a
failed request is retried 3 times (`ClientConfig.retries`).

## Formatting prices

Use `format_price(cents, currency="USD")` to turn an integer number of cents into a
human readable price such as `12.50 USD`.

## Parsing responses

`parse_response(payload, strict=True)` extracts the `data` key of a response. In strict
mode it raises `AcmeError` when the `data` key is missing. Pass `strict=False` to skip
that validation.
