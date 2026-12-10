# Nimbus API Reference

The Nimbus REST API lets customers manage connections and trigger syncs programmatically. The base URL is https://api.nimbus.example/v2.

## Authentication

All requests require an API token in the Authorization header using the Bearer scheme. Tokens are created in Settings > API Tokens and expire after 90 days. Tokens can be scoped to read-only or read-write access.

## Rate Limits

API rate limits depend on the plan:

- Starter: 60 requests per minute.
- Growth: 600 requests per minute.
- Enterprise: 3,000 requests per minute, with higher limits available on request.

Requests over the limit receive HTTP 429 with a Retry-After header. Clients should back off exponentially.

## Pagination

List endpoints return at most 100 items per page. Use the cursor value from the next_cursor field to fetch the next page.

## Webhooks

Nimbus can send webhooks when a sync completes or fails. Webhook payloads are signed with HMAC-SHA256 using your webhook secret, sent in the X-Nimbus-Signature header. Failed webhook deliveries are retried up to 8 times over 24 hours.

## Versioning

The current API version is v2. API v1 was deprecated in January 2026 and will be shut down on June 30, 2027.
