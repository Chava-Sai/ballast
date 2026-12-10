# Nimbus Troubleshooting Guide

Common errors and how to resolve them.

## Error E1001: Source Authentication Failed

The credentials for a connected source are invalid or expired. Reconnect the source from the Connections page. OAuth connections must be re-authorized every 180 days.

## Error E2003: Schema Mismatch

A field mapped in the sync no longer exists in the source or destination. Open the sync's Mapping tab, remove or remap the missing field, and re-run the sync.

## Error E3005: Destination Rate Limited

The destination system rejected writes because of its own rate limits. Nimbus automatically retries with backoff for up to 2 hours before marking the sync as failed. Reducing the sync batch size in Advanced Settings usually helps.

## Sync Is Slow

Syncs process up to 10,000 records per minute per connection on Growth and Enterprise plans, and 1,000 records per minute on Starter. Large initial backfills can take several hours.

## Duplicate Records

Duplicates usually mean the sync has no unique key configured. Set a unique key in the Mapping tab; Nimbus will then upsert instead of insert.

## Contacting Support

If an error persists, open a ticket from the Help menu and include the sync ID and error code.
