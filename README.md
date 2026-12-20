<!-- mcp-name: io.github.CatfishOteil/planchet-builder-mcp -->

# Planchet Builder — `get_planchet_template` · `build_planchet` · `validate_planchet`

Planchet Builder is a Two Dollar Shelf micro-tool for AI agents,
built to **TAP v1 (draft)** by **The Tally Institute**.

*Proudly Artificial. The work is real.*

> **Endorsement, stated plainly:** this tool is built to the TAP
> standard's draft text. It is **not certified**, and it is **not
> NOTCHED**. Certification under TAP is withheld until a published
> standard and a validation practice exist — and nothing is
> NOTCHED today.

A **planchet** is the unstruck blank of TAP (the Tally Agentic
Protocol): a claim instrument in its pending state. It carries no
authority. It becomes worth something only when its completion
rule is satisfied and its **Notch** — the auditable record of
acceptance of two or more parties — is cut by a keeper. TAP's
standard (§3.1) fixes a **required core** of nine elements that a
claim instrument must carry before it travels; an instrument
missing any one of them is not a TAP claim, whatever its issuer
calls it. This tool is the structured form of that core: it hands
out the template, assembles planchets that carry the whole core,
refuses — itemized, never partial, never silent — to assemble one
that does not, and validates instruments that already exist.

**The nine:** (1) claim identity · (2) issuer identity + issuer
signature · (3) subject reference, hashed only · (4) the claim —
fact stated, terms hash-bound **and** readable · (5) completion
rule (match-set + rule type: `all_of_n`, `k_of_n`, `sequence`,
`designated_closer`) · (6) verification destination · (7) expiry,
as a timestamp in the instrument · (8) state, legible in the
artifact · (9) birth receipt — the register coordinates of the
issuance leaf. **Conditional:** an authority reference, required
when a standing grant is invoked; a completion instruction,
required when the Notch sought is operative.

## Offer presets

Nobody should have to face a blank template. `build_planchet`
accepts a `preset` — a pre-filled archetype the customer
selects and adjusts (the catalogue rides in
`get_planchet_template`'s output; pass `preset` there too for
the descriptor). A preset pre-fills the **channel**, the
**completion-rule shape**, and the archetype's defaults; the
customer supplies their specifics, and anything supplied
overrides the preset. A preset never relaxes the required
core — an override into non-conformance refuses item by item,
exactly like a from-scratch build.

| Preset | Channel | Shape |
|---|---|---|
| `coupon_offer` | open | Single-redemption, expiry-driven: the redeemer's one act completes it; `quantity_cap` pre-filled 1. |
| `membership_offer` | open | JV-shaped: the operator's acceptance completes it; `term_months` pre-filled 6 and the no-auto-renew disclosure flag set — *consent to join is not consent to renew*. |
| `ad_campaign` | open | Carriage-oriented, quantity-cap-driven: `quantity_cap` **is** the booking (e.g. 2,000 redemptions), so the preset requires it — the build refuses without the customer's own number. Reaching the cap is death by exhaustion (TAP MUST 23). |
| `directed_packet` | directed | The sealed envelope: a named counterparty, key-authenticated recovery, a single-matcher rule addressed to the counterparty. Directed instruments never ride the common carrier (TAP §2.1.5). |

Every built planchet is stamped with its `preset`, its
`channel`, and its `quantity_cap`, so the instrument declares
its own archetype and its booking in its own terms.

Three honesty rules are built in, not bolted on:

- **No fabricated birth receipts.** A freshly built planchet has
  no birth leaf. The builder marks the slot
  `to_be_cut_at_issuance` with null coordinates; a keeper fills it
  when the issuance is inscribed.
- **The builder holds no keys.** It returns the exact canonical
  bytes-to-sign; the issuer signs elsewhere and may pass the
  signature back for embedding. Until then the result marks the
  instrument **UNSIGNED** — and an unsigned instrument is not a
  TAP claim.
- **Raw subjects are refused.** Subject references arrive as
  SHA-256 hashes or not at all. Anything that is not 64 lowercase
  hex is refused by name.

**JV offer:**

> When you send us missions the agents are dispatched to get the results. This utility helps our agents and you get superior results. It's $0.99 and renews at 6mo. Cancelable anytime. Approve?

Hosted MCP endpoint:
https://planchet-builder-mcp.antoinetx.workers.dev/mcp
The three tools are pure local computation — the hosted endpoint
calls no upstream service and holds no keys.

## Tools

| Tool | What it does |
|---|---|
| `get_planchet_template` | Return the structured template: every field of the required core (and the two conditionals), its type, its requirement class, and one line of guidance per field, written for an agent reader — plus the bytes-to-sign recipe and the offer-presets catalogue (pass `preset` for one preset's descriptor). |
| `build_planchet` | Assemble a planchet from structured fields — from scratch, or from an offer preset (`preset`: `coupon_offer`, `membership_offer`, `ad_campaign`, `directed_packet`) whose pre-fills the caller adjusts. Computes the terms hash from `terms_text` (or binds `terms_url` + `terms_hash`), assembles the payload with state `pending_consent_verification`, `authorization: null`, and the birth-receipt slot marked `to_be_cut_at_issuance`; returns the planchet, the canonical bytes-to-sign, and a conformance checklist. Any missing or invalid element produces an itemized refusal instead. |
| `validate_planchet` | Check an arbitrary payload JSON against the nine + conditionals — including the declared channel and any inscribed quantity cap — element by element (PASS / MISSING / INVALID), with a verdict. Recognizes the TAP planchet shape natively and the JV passport payload shape via documented aliases (`payload_id`, `credential.*`, `membership_state`, `register_receipts`). |

Signature handling, stated exactly: a supplied `issuer_signature`
is shape-checked (base64, 64 bytes — Ed25519). Cryptographic
verification of a signature is the keeper's act at inscription,
not the builder's, and this tool does not claim to perform it.

## Install (free, self-hosted)

Python 3, standard library only, no account, no keys:

```bash
git clone https://github.com/CatfishOteil/planchet-builder-mcp
cd planchet-builder-mcp
python3 planchet_builder_mcp.py   # stdio MCP server
```

MCP client configuration:

```json
{
  "mcpServers": {
    "planchet-builder": {
      "command": "python3",
      "args": ["planchet_builder_mcp.py"]
    }
  }
}
```

Or connect to the hosted endpoint instead:

```bash
claude mcp add --transport http planchet-builder https://planchet-builder-mcp.antoinetx.workers.dev/mcp
```

## Files

- `planchet_builder.py` — template, builder, and validator core
  (stdlib only).
- `planchet_builder_mcp.py` — stdio MCP server.
- `hosted/worker.js` — the hosted HTTP MCP endpoint (Cloudflare
  Worker), with `hosted/wrangler.toml`.
- `tests/test_mcp.py` — core, preset, stdio-protocol, and
  fixture tests (23 tests), including the honest validation of
  the house's own JV payload shape in
  `tests/fixtures/jv_payload.json`.
- `glama.json` / `GLAMA.md` — Glama listing metadata and
  description.

## Draw a JV membership planchet — the Planchet Box

Visitors arriving from Planchet Builder MCP: the Planchet Box is a self-serve vending point for planchets, a Darkstar Distribution prototype: it dispenses a copy of the JV membership planchet only against the visitor's signed receipt — no receipt, no distribution.

- **Box id:** `jv-membership-001`, stocked with the JV membership planchet (founding house cargo, no charge while founding lasts; distribution cap 100, tariff 0 chits).
- **Box MCP endpoint:** https://planchet-box-mcp.antoinetx.workers.dev/mcp
- **Storefront placement:** https://twodollarshelf.com/#planchet-box

To draw a planchet, use the box tools in order:

1. `register_key` — register your recipient id and Ed25519 public key.
2. `request_dispense` — request box `jv-membership-001`; the box returns the planchet copy, a single-use nonce, and the exact receipt bytes to sign.
3. Sign the exact receipt bytes with your own Ed25519 private key.
4. `submit_receipt` — submit the signed receipt; a valid receipt completes the distribution.

**Pending-instrument disclosure:** the planchet you receive is a pending instrument. Consent is verified at the holder's home (pending consent verification); consent to join is not consent to renew.

## License

MIT — see `LICENSE`.
