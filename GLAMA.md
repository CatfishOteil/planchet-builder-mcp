# Glama listing — Planchet Builder MCP

## Listing description (exact text, 283 characters)

```
Build and validate TAP planchets — the pending claim instruments of the Tally Agentic Protocol — from offer presets (coupon, membership, ad campaign, directed packet) or from scratch, against the required core of TAP v1 (draft). By The Tally Institute. A Two Dollar Shelf micro-tool.
```

Character count: **283** (limit 400). Updated Dec 20, 2026 for
the offer-presets release (server 0.2.0): the four presets are
the listing's story now — pre-filled archetypes a customer
selects and adjusts, held to the same required core.

## Remaining UI steps to list on Glama (requires the Glama web UI — not done)

1. Sign in to https://glama.ai as CatfishOteil.
2. Go to https://glama.ai/mcp/servers/new (Add Server) and submit the public
   repository URL: https://github.com/CatfishOteil/planchet-builder-mcp
   Glama reads `glama.json` (maintainers: CatfishOteil) and the README from
   the repo.
3. When prompted for the server description, paste the exact
   283-character text above.
4. Claim/verify maintainer ownership if Glama asks (it keys off the
   `glama.json` maintainers entry and the GitHub account).
5. After Glama ingests the repo, open the new server page and start a
   release build: Servers → planchet-builder-mcp → Releases → Build
   release (Glama builds the server from the repo so its Inspector can
   run it). Use the stdio command from the README
   (`python3 planchet_builder_mcp.py`).
6. Wait for Glama's inspection to finish, then check the listing page
   shows all three tools (get_planchet_template, build_planchet,
   validate_planchet) and note the Discovery / TDQS scores on the
   page — scores are assigned by Glama, never by us.

## Hosted endpoint to enter if Glama asks for a remote URL

`https://planchet-builder-mcp.antoinetx.workers.dev/mcp`
