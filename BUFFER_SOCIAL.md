# Buffer social publisher

The worker uses archived Discover sightings and is off by default. It currently creates text-only rail posts; photographs and broader discovery categories remain future work.

## Connections and configuration

Connect the official MCP server at `https://mcp.buffer.com/mcp` using OAuth for interactive account checks and drafts. This user connection is separate from the Render worker's `BUFFER_API_KEY`; connecting MCP does not configure or repair the server credential. Never copy OAuth tokens into the repository.

In Render, open `uk-activity-radar` > Environment:

| Variable | Purpose |
| --- | --- |
| `BUFFER_API_KEY` | Server-side Buffer personal API key with account/post read and post write access. Keep it in Render secrets. |
| `BUFFER_CHANNEL_ID` | Channel ID returned by the authenticated Buffer account. Verify its handle/external URL identifies ActivityRadar on X before configuring it. |
| `BUFFER_SOCIAL_MODE` | `off` (default), `draft`, or `queue`. Queue mode submits to Buffer's configured schedule. |
| `BUFFER_MANUAL_DRAFT_TEXT` | Optional promotional text, submitted at startup in draft mode, independently of discovery redistribution. Blank disables this action. |
| `BUFFER_RAIL_REUSE_CONFIRMED` | `true` only when the relevant source terms and attribution permit automated social redistribution. Otherwise discovery submissions stay inactive. |

The worker checks that the configured channel is accessible, belongs to an organization, uses X (`twitter`), and is connected and unlocked. A `channel not found` error can mean an incorrect ID or a credential without access; obtain the ID through that authenticated account instead of guessing it. Demo mode never submits.

## Submission and duplicate prevention

- Recent, high-scoring steam, special railway and measurement sightings are considered every ten minutes, with at most five reserved discovery attempts per Europe/London calendar day, matching the archive dates. Posts use dated archive links and do not infer locomotive identity or route. Aircraft, rescue and maritime discoveries are excluded.
- Before a first submission, the worker searches all Buffer post statuses for matching text on the verified channel. Missing or incomplete lookup data stops submission. Existing posts are recorded with their actual status, including errors.
- `social_posts.sqlite` lives under the application's persistent data directory. Keep the Render disk and ledger across deployments. Reservations are committed before writes, and the daily cap/reservation is serialized. Deleting the ledger removes local duplicate protection.
- Discovery reservations use `(day, item_id)`. A shared `buffer_content` table also reserves channel/exact-text fingerprints across promotional and discovery submissions, including different item IDs that generate identical text. Existing promotional fingerprints and reconstructable discovery rows from the current archive day seed that table. This does not recognize rewritten text or the same event on a later day with a different dated link.
- After creation, a separate read verifies the returned post ID, channel, text and status. Logs record bounded error classifications without credentials or arbitrary response bodies.
- A timeout, failed readback or other ambiguous write remains reserved/unconfirmed and is **never automatically replayed**. Old ambiguous promotional entries can be reconciled with an existing post, but an empty search is not permission to resend. Do not delete reservations or change the text just to force a retry.

Interactive MCP submissions do not share the worker's SQLite reservation. Check existing posts first and avoid creating the same content concurrently through MCP and the worker; a remote lookup cannot make writes from independent clients atomic.

`draft` means saved in Buffer. `scheduled` means queued, and `sending` means delivery is underway. Only a verified `sent` status establishes successful automatic delivery; an `error` post needs investigation. Creation alone does not establish public publication. Queue pause state and posting slots also affect delivery.

## Remaining work for licensed photographs

The social worker currently sends no assets. The existing Wikimedia matcher in `app/media.py` is a starting point, but archive rows lack exact vehicle identity and photo provenance. Do not search by a transient train headcode or present a generic reference photo as the observed train.

Before enabling automatic photographs, persist verified identity and per-file source URL, creator, title, licence/version/link, credit requirements and any modifications. Require complete licence evidence, preserve attribution in the social post or a clearly linked attribution record, and handle ShareAlike requirements when applicable. Label reference photography and skip uncertain matches or licences. The current matcher rejects unknown, non-commercial and no-derivatives licences, but missing creator/licence URLs still need a stricter social gate.

Upload eligible media to Buffer, wait for a ready asset, and attach its asset ID. This requires appropriate asset read/write permissions; a source photograph URL alone is not an attachment ID. Verify attached assets on readback. Add durable asset/provenance records, cross-day discovery identity, delivery-status reconciliation and failure tests before unattended photo publishing.

References: [Buffer OAuth/MCP setup](https://developers.buffer.com/guides/mcp-setup.md), [account/channel setup](https://developers.buffer.com/guides/your-first-post.html), [draft API](https://developers.buffer.com/examples/create-draft-post.html), [media uploads](https://developers.buffer.com/guides/hosting-media.md), [Commons reuse](https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia).
