# Buffer social publisher (initial rollout)

The worker uses the existing discovery history, not an extra transport feed. It is off by default. No credentials belong in Git.

## Setup in Render (uk-activity-radar > Environment)

- BUFFER_API_KEY: a fresh Buffer personal API key (rotate any key exposed in chat).
- BUFFER_CHANNEL_ID: the ID of the connected ActivityRadar X channel. Obtain it via the official Buffer API Explorer or the channel query in https://developers.buffer.com/guides/your-first-post.html.
- BUFFER_RAIL_REUSE_CONFIRMED: true only after confirming the relevant data licences permit social redistribution.
- BUFFER_SOCIAL_MODE: draft for initial review. Change to queue only once drafts, licences, attribution and queue times have been checked. off disables the worker.

The worker waits ten minutes between attempts, caps attempts at five per UTC day, filters for recent high-scoring steam, special passenger/rail and measurement sightings, and stores a persistent deduplication ledger in the Render data disk. It sends text only, uses dated archive links and does not infer a train name, motive power or route. It excludes aircraft, rescue and maritime traffic entirely in this initial rollout. Review source labels before publication. An ambiguous HTTP response is recorded as unconfirmed and is never automatically retried.

Drafts must be approved/scheduled within Buffer; queue mode adds posts to the connected channel's configured schedule. The API key is never logged or passed to clients. No live account or end-to-end publishing test was performed by this change. Check your Buffer account for drafts and the Render logs for submission results.

API: https://developers.buffer.com/examples/create-draft-post.html

Next iteration: add separately verified civilian aircraft, reusable image assets and improved cross-day deduplication after testing.
