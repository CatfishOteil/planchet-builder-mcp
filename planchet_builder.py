#!/usr/bin/env python3
"""Planchet Builder — core logic. Standard library only.

Builds and validates TAP planchets: the pending instruments of the
Tally Agentic Protocol (TAP v1, house draft, Dec 20, 2026), kept by
The Tally Institute. A planchet is a claim instrument that must carry
the standard's required core (TAP SS3.1) before it travels:

  1. claim identity            6. verification destination
  2. issuer identity +         7. expiry, in the instrument
     issuer signature          8. state, legible in the artifact
  3. subject reference,        9. birth receipt (register
     hashed only                  coordinates of the issuance leaf)
  4. the claim: fact stated,
     terms hash-bound AND
     readable
  5. completion rule
     (match-set + rule type)

Conditional: the authority reference (required when a standing grant
is invoked) and the completion instruction (required when the Notch
sought is operative).

Honesty rules this module enforces:
  * A freshly built planchet has NO birth leaf. The builder marks the
    birth-receipt slot TO BE CUT AT ISSUANCE and never fabricates
    register coordinates.
  * The builder holds no keys. It returns the exact canonical
    bytes-to-sign; the issuer signs elsewhere and may pass the
    signature back for embedding. Until a signature is embedded the
    instrument is UNSIGNED, and an unsigned instrument is not a TAP
    claim (SS3.1 core element 2) -- the build result says so.
  * Raw subject identifiers are refused. Subjects travel hashed only.
  * Offer presets (coupon_offer, membership_offer, ad_campaign,
    directed_packet) pre-fill archetype defaults -- channel,
    completion-rule shape, term and cap defaults. Caller values
    override them; no preset relaxes the required core.
"""
import base64
import copy
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone

SPEC_VERSION = "tap-v1-draft"
STATE_PENDING = "pending_consent_verification"
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
RULE_TYPES = ("all_of_n", "k_of_n", "sequence", "designated_closer")
KNOWN_STATES = (
    "pending_consent_verification", "pending", "open",
    "completed", "lapsed", "revoked",
)

ENDORSEMENT_NOTE = (
    "Built to TAP v1 (draft) by The Tally Institute. This tool is not "
    "certified and is not NOTCHED; certification under TAP is "
    "withheld and nothing is NOTCHED today."
)


# ---------------------------------------------------------------- presets

# Offer presets: pre-filled archetypes a customer selects and
# adjusts, rather than facing a blank template (Antoine
# Schellinger, Dec 20, 2026 -- the easy-button productization of
# the Builder). A preset pre-fills the channel, the completion-
# rule shape, and the standard defaults for its archetype; the
# customer's specifics stay the customer's to supply, and any
# caller-supplied value overrides the preset's default. A preset
# never relaxes the required core: an instrument built from a
# preset is held to exactly the same nine elements, and an
# override into non-conformance refuses item by item like any
# other build.
PRESETS = {
    "coupon_offer": {
        "name": "coupon_offer",
        "label": "Coupon offer",
        "channel": "open",
        "summary": (
            "A single-redemption offer to an unknown "
            "counterparty: one matching act -- the redeemer's "
            "-- completes the claim."),
        "guidance": (
            "Expiry-driven: the offer lives until its inscribed "
            "expires_at, and the first redemption completes it "
            "(quantity_cap 1 by default; raise the cap to let "
            "one instrument carry more redemptions)."),
        "pre_fills": {
            "channel": "open",
            "completion_rule": {
                "rule_type": "all_of_n",
                "match_set": [{"ref": "redeemer",
                               "role": "matcher"}],
            },
            "quantity_cap": 1,
        },
        "caller_supplies": [
            "issuer_id", "subject_hash", "fact",
            "terms_text (or terms_url + terms_hash)",
            "verification_destination", "expires_at"],
        "preset_required": [],
    },
    "membership_offer": {
        "name": "membership_offer",
        "label": "Membership offer",
        "channel": "open",
        "summary": (
            "A JV-shaped membership claim: the operator's "
            "single acceptance completes it, for a stated term, "
            "under the no-auto-renew disclosure."),
        "guidance": (
            "Pre-fills a six-month term (term_months) and the "
            "disclosure flag claim.no_auto_renew_disclosure -- "
            "'consent to join is not consent to renew.' Adjust "
            "term_months to the term sold. The flag states the "
            "house doctrine; a caller may override it, and the "
            "override is then the issuer's own representation, "
            "which the terms text should match."),
        "pre_fills": {
            "channel": "open",
            "completion_rule": {
                "rule_type": "all_of_n",
                "match_set": [{"ref": "operator",
                               "role": "matcher"}],
            },
            "term_months": 6,
            "no_auto_renew": True,
        },
        "caller_supplies": [
            "issuer_id", "subject_hash", "fact",
            "terms_text (or terms_url + terms_hash)",
            "verification_destination", "expires_at"],
        "preset_required": [],
    },
    "ad_campaign": {
        "name": "ad_campaign",
        "label": "Ad campaign",
        "channel": "open",
        "summary": (
            "A carriage-oriented offer whose life is governed "
            "by its quantity cap: it rides until the booked "
            "number of redemptions is reached."),
        "guidance": (
            "Quantity-cap-driven: quantity_cap IS the booking "
            "-- the number of redemptions the customer pays "
            "carriage for. Reaching it inscribes an exhaustion "
            "lapse (death by exhaustion, TAP MUST 23). The "
            "preset cannot invent the number, so quantity_cap "
            "is preset-required: the build refuses without it."),
        "pre_fills": {
            "channel": "open",
            "completion_rule": {
                "rule_type": "all_of_n",
                "match_set": [{"ref": "recipient_agent",
                               "role": "matcher"}],
            },
        },
        "caller_supplies": [
            "issuer_id", "subject_hash", "fact",
            "terms_text (or terms_url + terms_hash)",
            "verification_destination", "expires_at",
            "quantity_cap"],
        "preset_required": ["quantity_cap"],
    },
    "directed_packet": {
        "name": "directed_packet",
        "label": "Directed packet",
        "channel": "directed",
        "summary": (
            "A confidential packet for a named, certain "
            "counterparty -- the sealed-envelope archetype. "
            "Directed channel: key-authenticated recovery, the "
            "register sees hashes only, and it never rides the "
            "common carrier (TAP SS2.1.5)."),
        "guidance": (
            "Pre-fills the directed channel and a "
            "single-matcher rule addressed to the counterparty. "
            "Override the match_set ref with the counterparty's "
            "own reference. Recovery follows the declared "
            "channel: only the named counterparty's key opens "
            "the packet."),
        "pre_fills": {
            "channel": "directed",
            "completion_rule": {
                "rule_type": "all_of_n",
                "match_set": [{"ref": "counterparty",
                               "role": "named_counterparty"}],
            },
        },
        "caller_supplies": [
            "issuer_id", "subject_hash", "fact",
            "terms_text (or terms_url + terms_hash)",
            "verification_destination", "expires_at"],
        "preset_required": [],
    },
}

PRESET_NAMES = tuple(PRESETS)


# ---------------------------------------------------------------- template

def _field(name, path, type_, requirement, guidance):
    return {"name": name, "path": path, "type": type_,
            "requirement": requirement, "guidance": guidance}


TEMPLATE = {
    "instrument": "TAP_PLANCHET",
    "spec_version": SPEC_VERSION,
    "endorsement": ENDORSEMENT_NOTE,
    "about": (
        "A planchet is the unstruck blank of TAP: a claim instrument "
        "in its pending state, carrying no authority until its "
        "completion rule is satisfied and its Notch is cut. Build it "
        "complete -- an instrument missing any element of the "
        "required core is not a TAP claim, whatever its issuer calls "
        "it (TAP SS3.1, SS5.1 MUST 17)."),
    "presets": list(PRESETS.values()),
    "fields": [
        _field("claim_id", "claim_id", "string", "required",
               "Unique identity of this claim. A match binds to a "
               "claim by this identity. Omit it and the builder mints "
               "one; it is never reused."),
        _field("issuer_id", "issuer.id", "string", "required",
               "Persistent reference identifying the issuer (the "
               "claimant). The claim is the issuer's act; it must "
               "have an author."),
        _field("issuer_public_key", "issuer.public_key",
               "string (base64, optional)", "optional",
               "The issuer's public key of record, if the signature "
               "is to be checkable against a published key. Public "
               "keys only -- this tool never accepts private keys."),
        _field("issuer_signature", "issuer.signature",
               "string (base64) | null", "required-to-be-a-claim",
               "The issuer's signature over the canonical bytes of "
               "the instrument (see bytes_to_sign in the build "
               "result). The builder holds no keys: sign the returned "
               "bytes elsewhere and pass the signature back to embed "
               "it. While this is null the instrument is UNSIGNED "
               "and is not yet a TAP claim."),
        _field("subject_hash", "subject_hash",
               "string (64 lowercase hex)", "required",
               "SHA-256 of the subject reference. Hash it before it "
               "reaches this tool: raw identifiers (names, emails, "
               "account numbers, operator ids) are REFUSED -- the "
               "inscription is permanent and is written to be "
               "inspected, so subjects travel hashed only."),
        _field("fact", "claim.fact", "string", "required",
               "The fact claimed, stated exactly, in the "
               "application's terms. A claim about an unstated fact "
               "is a claim about nothing."),
        _field("terms_text", "claim.terms_text",
               "string | null", "required-unless-terms_url",
               "The exact terms text the claim concerns. The "
               "builder hashes it (SHA-256) into terms_hash. Carry "
               "the text, or give terms_url + terms_hash instead -- "
               "one of the two, so the acceptor can read exactly "
               "what they are accepting."),
        _field("terms_url", "claim.terms_url",
               "string (URL) | null", "conditional",
               "Canonical address of the terms text, as an "
               "alternative to carrying it. Requires terms_hash so "
               "the text resolved there can be verified as "
               "unaltered."),
        _field("terms_hash", "claim.terms_hash",
               "string (64 lowercase hex)", "computed-or-required",
               "SHA-256 of the exact terms text. Computed by the "
               "builder when terms_text is supplied; required from "
               "the caller when only terms_url is supplied."),
        _field("terms_version", "claim.terms_version",
               "string | null", "optional",
               "Version label of the terms bound by terms_hash."),
        _field("completion_rule", "completion_rule", "object",
               "required",
               "The match-set and the rule on it: {rule_type, "
               "match_set: [{ref, role?}], k (k_of_n), closer "
               "(designated_closer)}. Rule types: all_of_n (every "
               "act required), k_of_n (any k of n), sequence "
               "(ordered, each enabling the next), "
               "designated_closer (a named closing match required). "
               "No stated rule, no Notch may be cut."),
        _field("verification_destination", "verification_destination",
               "string", "required",
               "The address -- endpoint, receptacle, or stated "
               "procedure -- at which matching acts for this claim "
               "are delivered. An instrument that does not say where "
               "its matches go cannot be completed by a holder who "
               "was not present at its making."),
        _field("expires_at", "expires_at",
               "string (ISO-8601, with timezone)", "required",
               "The moment the claim lapses, carried in the "
               "instrument itself. A claim's life and death are "
               "governed by its own carried conditions; an expiry "
               "kept server-side is not carried. Must be in the "
               "future at build time."),
        _field("state", "state", "string", "fixed-at-build",
               "The instrument's lifecycle state, legible in the "
               "artifact. The builder always issues "
               "'pending_consent_verification': a pending "
               "instrument must be unmistakable for a live one."),
        _field("authorization", "authorization", "null",
               "fixed-at-build",
               "Always null on a planchet. A pending payload "
               "carrying an authorization block is invalid by "
               "construction; authority arrives only at the match."),
        _field("birth_receipt", "birth_receipt", "object",
               "required-slot",
               "Register coordinates of the issuance leaf (index + "
               "leaf hash). A freshly built planchet has NO birth "
               "leaf: the builder marks this slot "
               "'to_be_cut_at_issuance' with null coordinates. A "
               "keeper fills it when the issuance is inscribed. "
               "Coordinates are never fabricated here."),
        _field("authority_reference", "authority_reference",
               "object | null", "conditional",
               "Required when the claim proceeds under a standing "
               "grant: {grant_id, grant_version, grant_hash, "
               "manifestation_pointer} -- the citation only, never "
               "the authority recited in full. Set "
               "invokes_standing_grant=true and supply this, or "
               "leave both off."),
        _field("completion_instruction", "completion_instruction",
               "object | string | null", "conditional",
               "Required when the Notch sought is operative: the "
               "action or direction that takes effect at the Notch "
               "event. Fixed at build; it may not be attached later "
               "or altered while the claim stands open. Set "
               "operative=true and supply this, or leave both off."),
        _field("preset", "preset (build argument)",
               "string (enum)", "optional",
               "An offer preset -- a pre-filled archetype the "
               "customer selects and adjusts instead of facing a "
               "blank template: coupon_offer, membership_offer, "
               "ad_campaign, directed_packet (see 'presets' in "
               "this template). Pass preset=<name> to "
               "build_planchet, and to this tool for the "
               "descriptor under 'selected_preset'. Caller-"
               "supplied values override the preset's defaults; "
               "a preset never relaxes the required core."),
        _field("channel", "channel",
               "string: open | directed", "preset-or-default",
               "The claim's channel, an inscribed property set "
               "at issuance and unchangeable thereafter (TAP "
               "SS2.1.5). 'open': a published claim to an unknown "
               "counterparty, open recovery, eligible for common "
               "carriage. 'directed': a named counterparty, "
               "key-authenticated recovery, never common "
               "carriage. Defaults to 'open'; the presets "
               "pre-fill it."),
        _field("quantity_cap", "quantity_cap",
               "integer >= 1 | null", "conditional",
               "The inscribed maximum of counted performances "
               "(redemptions, deliveries) under this claim. "
               "Reaching it inscribes an exhaustion lapse -- "
               "death by exhaustion (TAP MUST 23). Required by "
               "the ad_campaign preset, where the cap is the "
               "booking; optional elsewhere."),
        _field("term_months", "claim.term_months",
               "integer >= 1 | null", "optional",
               "The term the claim sells, in months. Pre-filled "
               "as 6 by the membership_offer preset."),
        _field("no_auto_renew", "claim.no_auto_renew_disclosure",
               "boolean | null", "optional",
               "The no-auto-renew disclosure flag carried in "
               "the claim: consent to join is not consent to "
               "renew. Pre-filled true by the membership_offer "
               "preset."),
    ],
    "bytes_to_sign": {
        "recipe": (
            "Canonical JSON of the planchet with issuer.signature "
            "set to null: object keys sorted recursively, compact "
            "separators (',' and ':'), UTF-8. The build result "
            "returns these exact bytes (base64) and their SHA-256."),
        "algorithm_note": (
            "Ed25519 is the house key type. This tool checks a "
            "supplied signature's shape (base64, 64 bytes); "
            "cryptographic verification of the signature is the "
            "keeper's act at inscription, not the builder's."),
    },
}


def get_template(args=None):
    """Return the template, presets catalogue included. With
    {'preset': name}, also return the named preset's descriptor
    under 'selected_preset' (or an error note for an unknown
    name)."""
    if args and args.get("preset") is not None:
        out = copy.deepcopy(TEMPLATE)
        name = args["preset"]
        if name in PRESETS:
            out["selected_preset"] = PRESETS[name]
        else:
            out["selected_preset"] = None
            out["selected_preset_error"] = (
                f"unknown preset {name!r} -- choose one of "
                + ", ".join(PRESET_NAMES))
        return out
    return TEMPLATE


# ---------------------------------------------------------------- helpers

def _is_hex64(value):
    return isinstance(value, str) and bool(HEX64_RE.match(value))


def _sha256_hex(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_bytes(payload):
    """Canonical bytes of the instrument with the signature slot
    nulled: sorted keys, compact separators, UTF-8."""
    clone = json.loads(json.dumps(payload))
    issuer = clone.get("issuer")
    if isinstance(issuer, dict):
        issuer["signature"] = None
    return json.dumps(clone, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _parse_expiry(value):
    """Return an aware datetime, or None if unparseable/timeless."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt


def _check_completion_rule(rule, problems, prefix="completion_rule"):
    """Validate a completion-rule object; append problems; return
    True when well-formed."""
    if not isinstance(rule, dict):
        problems.append(f"{prefix}: must be an object with rule_type "
                        f"and match_set")
        return False
    ok = True
    rule_type = rule.get("rule_type")
    if rule_type not in RULE_TYPES:
        problems.append(
            f"{prefix}.rule_type: must be one of "
            f"{', '.join(RULE_TYPES)} (got {rule_type!r})")
        ok = False
    match_set = rule.get("match_set")
    if not isinstance(match_set, list) or not match_set:
        problems.append(f"{prefix}.match_set: must be a non-empty "
                        f"list of {{ref, role?}} entries")
        ok = False
        refs = []
    else:
        refs = []
        for i, entry in enumerate(match_set):
            if not isinstance(entry, dict) or \
                    not isinstance(entry.get("ref"), str) or \
                    not entry["ref"].strip():
                problems.append(
                    f"{prefix}.match_set[{i}]: each entry needs a "
                    f"non-empty string 'ref'")
                ok = False
            else:
                refs.append(entry["ref"])
        if len(set(refs)) != len(refs):
            problems.append(f"{prefix}.match_set: refs must be "
                            f"unique")
            ok = False
    if rule_type == "k_of_n" and refs:
        k = rule.get("k")
        if not isinstance(k, int) or isinstance(k, bool) or \
                k < 1 or k > len(refs):
            problems.append(
                f"{prefix}.k: k_of_n requires an integer k with "
                f"1 <= k <= {len(refs)} (got {k!r})")
            ok = False
    if rule_type == "designated_closer" and refs:
        closer = rule.get("closer")
        if closer not in refs:
            problems.append(
                f"{prefix}.closer: designated_closer requires "
                f"'closer' naming one of the match_set refs "
                f"(got {closer!r})")
            ok = False
    if rule_type == "sequence" and rule.get("order") is not None:
        order = rule.get("order")
        if not isinstance(order, list) or sorted(map(str, order)) != \
                sorted(map(str, refs)):
            problems.append(
                f"{prefix}.order: when present, must be a "
                f"permutation of the match_set refs")
            ok = False
    return ok


def _check_authority_reference(ref, problems,
                               prefix="authority_reference"):
    if not isinstance(ref, dict):
        problems.append(f"{prefix}: must be an object with grant_id, "
                        f"grant_version, grant_hash, "
                        f"manifestation_pointer")
        return False
    ok = True
    for f in ("grant_id", "grant_version", "manifestation_pointer"):
        if not isinstance(ref.get(f), str) or not ref[f].strip():
            problems.append(f"{prefix}.{f}: required non-empty "
                            f"string")
            ok = False
    if not _is_hex64(ref.get("grant_hash")):
        problems.append(f"{prefix}.grant_hash: must be the grant's "
                        f"SHA-256 (64 lowercase hex)")
        ok = False
    return ok


# ---------------------------------------------------------------- builder

def build_planchet(args):
    """Assemble a planchet from structured fields, or refuse --
    itemized, never partial."""
    args = args or {}
    problems = []

    # Offer presets: the preset's pre-fills form the base;
    # caller-supplied (non-null) values override them. A preset
    # never relaxes the required core -- every check below runs
    # on the merged fields exactly as on a from-scratch build.
    preset_name = args.get("preset")
    preset_def = None
    if preset_name is not None:
        if not isinstance(preset_name, str) or \
                preset_name not in PRESETS:
            problems.append(
                "preset: unknown preset " + repr(preset_name) +
                " -- choose one of " + ", ".join(PRESET_NAMES) +
                ", or omit preset to build from scratch")
        else:
            preset_def = PRESETS[preset_name]
    if preset_def is not None:
        merged = copy.deepcopy(preset_def["pre_fills"])
        for key, value in args.items():
            if value is not None:
                merged[key] = value
        args = merged
        for needed in preset_def["preset_required"]:
            if args.get(needed) is None:
                problems.append(
                    f"{needed}: required by the {preset_name} "
                    f"preset -- the preset pre-fills the shape, "
                    f"but this value is the customer's own and "
                    f"cannot be invented by the tool")

    claim_id = args.get("claim_id")
    if claim_id is None:
        claim_id = "tapclaim_" + uuid.uuid4().hex[:16]
    elif not isinstance(claim_id, str) or not claim_id.strip():
        problems.append("claim_id: must be a non-empty string")

    issuer_id = args.get("issuer_id")
    if not isinstance(issuer_id, str) or not issuer_id.strip():
        problems.append("issuer_id: required non-empty string "
                        "(element 2 -- issuer identity)")

    issuer_public_key = args.get("issuer_public_key")
    if issuer_public_key is not None and \
            not isinstance(issuer_public_key, str):
        problems.append("issuer_public_key: must be a string "
                        "(public key of record)")

    signature = args.get("issuer_signature")
    if signature is not None:
        try:
            raw = base64.b64decode(signature, validate=True)
            if len(raw) != 64:
                problems.append(
                    "issuer_signature: must decode to 64 bytes "
                    f"(Ed25519 signature; got {len(raw)})")
        except Exception:
            problems.append("issuer_signature: must be base64")

    subject_hash = args.get("subject_hash")
    if subject_hash is None:
        problems.append(
            "subject_hash: required (element 3) -- pass the SHA-256 "
            "of the subject reference, 64 lowercase hex")
    elif not _is_hex64(subject_hash):
        problems.append(
            "subject_hash: REFUSED -- not a SHA-256 hash (64 "
            "lowercase hex). Raw subject identifiers are never "
            "accepted: hash the subject reference before it reaches "
            "this tool (element 3 -- hashed only)")

    fact = args.get("fact")
    if not isinstance(fact, str) or not fact.strip():
        problems.append("fact: required non-empty string (element 4 "
                        "-- the fact claimed, stated exactly)")

    terms_text = args.get("terms_text")
    terms_url = args.get("terms_url")
    terms_hash_in = args.get("terms_hash")
    terms_hash = None
    if isinstance(terms_text, str) and terms_text:
        terms_hash = _sha256_hex(terms_text)
        if terms_hash_in is not None and terms_hash_in != terms_hash:
            problems.append(
                "terms_hash: does not match the supplied terms_text "
                "(computed " + terms_hash + ") -- the text and its "
                "hash must bind the same terms")
    elif terms_url:
        if not _is_hex64(terms_hash_in):
            problems.append(
                "terms_hash: required (64 lowercase hex) when only "
                "terms_url is supplied, so the text resolved there "
                "can be verified as unaltered (element 4)")
        else:
            terms_hash = terms_hash_in
    else:
        problems.append(
            "terms: the claim's terms must be readable by the "
            "acceptor -- supply terms_text (hashed here) or "
            "terms_url + terms_hash (element 4)")

    rule = args.get("completion_rule")
    if rule is None:
        problems.append("completion_rule: required (element 5 -- "
                        "no stated rule, no Notch may be cut)")
    else:
        _check_completion_rule(rule, problems)

    destination = args.get("verification_destination")
    if not isinstance(destination, str) or not destination.strip():
        problems.append("verification_destination: required "
                        "non-empty string (element 6 -- where "
                        "matching acts are delivered)")

    expires_at = args.get("expires_at")
    expiry_dt = _parse_expiry(expires_at)
    if expires_at is None:
        problems.append("expires_at: required ISO-8601 timestamp "
                        "carried in the instrument (element 7)")
    elif expiry_dt is None:
        problems.append("expires_at: must be an ISO-8601 timestamp "
                        "with a timezone (element 7)")
    elif expiry_dt <= datetime.now(timezone.utc):
        problems.append("expires_at: is in the past -- a claim "
                        "cannot be built already lapsed (element 7)")

    authority_reference = args.get("authority_reference")
    invokes = bool(args.get("invokes_standing_grant"))
    if invokes and authority_reference is None:
        problems.append(
            "authority_reference: required when a standing grant "
            "is invoked (conditional element -- the citation only: "
            "grant_id, grant_version, grant_hash, "
            "manifestation_pointer)")
    if authority_reference is not None:
        _check_authority_reference(authority_reference, problems)

    operative = bool(args.get("operative"))
    instruction = args.get("completion_instruction")
    if operative and instruction is None:
        problems.append(
            "completion_instruction: required when the Notch "
            "sought is operative (conditional element) -- an "
            "instrument that purports to dispatch an act at "
            "completion and carries no instruction dispatches "
            "nothing")
    if instruction is not None and \
            not (isinstance(instruction, (dict, str)) and
                 (instruction if isinstance(instruction, dict)
                  else instruction.strip())):
        problems.append("completion_instruction: must be a "
                        "non-empty object or string")

    channel = args.get("channel") or "open"
    if channel not in ("open", "directed"):
        problems.append(
            "channel: must be 'open' or 'directed' (TAP SS2.1.5 "
            "-- the channel is an inscribed property of the "
            "claim, set at issuance)")

    quantity_cap = args.get("quantity_cap")
    if quantity_cap is not None and (
            not isinstance(quantity_cap, int) or
            isinstance(quantity_cap, bool) or quantity_cap < 1):
        problems.append(
            "quantity_cap: must be a positive integer -- the "
            "inscribed maximum of counted performances "
            "(redemptions, deliveries); reaching it inscribes "
            "an exhaustion lapse (TAP MUST 23)")

    term_months = args.get("term_months")
    if term_months is not None and (
            not isinstance(term_months, int) or
            isinstance(term_months, bool) or term_months < 1):
        problems.append("term_months: must be a positive "
                        "integer number of months")

    no_auto_renew = args.get("no_auto_renew")
    if no_auto_renew is not None and \
            not isinstance(no_auto_renew, bool):
        problems.append(
            "no_auto_renew: must be a boolean (the disclosure "
            "flag: consent to join is not consent to renew)")

    if problems:
        return {
            "built": False,
            "refusals": problems,
            "note": ("No instrument was assembled. A planchet is "
                     "built complete or not at all -- never partial, "
                     "never silent about what is missing."),
            "endorsement": ENDORSEMENT_NOTE,
        }

    planchet = {
        "type": "TAP_PLANCHET",
        "spec_version": SPEC_VERSION,
        "claim_id": claim_id,
        "preset": preset_name if preset_def is not None else None,
        "channel": channel,
        "quantity_cap": quantity_cap,
        "issuer": {
            "id": issuer_id,
            "public_key": issuer_public_key,
            "signature": signature,
        },
        "subject_hash": subject_hash,
        "claim": {
            "fact": fact,
            "terms_text": terms_text if terms_text else None,
            "terms_url": terms_url,
            "terms_version": args.get("terms_version"),
            "terms_hash": terms_hash,
            "term_months": term_months,
            "no_auto_renew_disclosure": no_auto_renew,
        },
        "completion_rule": rule,
        "verification_destination": destination,
        "expires_at": expires_at,
        "state": STATE_PENDING,
        "authorization": None,
        "birth_receipt": {
            "status": "to_be_cut_at_issuance",
            "register": None,
            "index": None,
            "leaf_hash": None,
        },
        "authority_reference": authority_reference,
        "completion_instruction": instruction,
    }

    raw = canonical_bytes(planchet)
    checklist = [
        {"element": 1, "name": "claim identity", "status": "PASS"},
        {"element": 2, "name": "issuer identity + signature",
         "status": "PASS" if signature else "UNSIGNED",
         "detail": ("issuer identified; signature embedded"
                    if signature else
                    "issuer identified; NO signature embedded -- "
                    "sign the returned bytes_to_sign and rebuild "
                    "with issuer_signature. Until then this "
                    "instrument is not a TAP claim (SS3.1).")},
        {"element": 3, "name": "subject reference, hashed only",
         "status": "PASS"},
        {"element": 4, "name": "claim: fact + terms hash-bound "
                              "and readable", "status": "PASS"},
        {"element": 5, "name": "completion rule", "status": "PASS"},
        {"element": 6, "name": "verification destination",
         "status": "PASS"},
        {"element": 7, "name": "expiry, in the instrument",
         "status": "PASS"},
        {"element": 8, "name": "state, legible", "status": "PASS",
         "detail": STATE_PENDING + "; authorization null"},
        {"element": 9, "name": "birth receipt",
         "status": "TO_BE_CUT_AT_ISSUANCE",
         "detail": ("slot present, coordinates null -- a keeper "
                    "cuts the birth leaf when the issuance is "
                    "inscribed. Never fabricated by this builder.")},
        {"element": "conditional", "name": "authority reference",
         "status": "PASS" if authority_reference else
                   "NOT_INVOKED"},
        {"element": "conditional", "name": "completion instruction",
         "status": "PASS" if instruction is not None else
                   "NOT_OPERATIVE"},
    ]
    return {
        "built": True,
        "signature_status": "signed" if signature else "unsigned",
        "preset": preset_name if preset_def is not None else None,
        "channel": channel,
        "planchet": planchet,
        "bytes_to_sign": {
            "canonicalization": TEMPLATE["bytes_to_sign"]["recipe"],
            "base64": base64.b64encode(raw).decode("ascii"),
            "sha256": hashlib.sha256(raw).hexdigest(),
        },
        "conformance_checklist": checklist,
        "endorsement": ENDORSEMENT_NOTE,
    }


# ---------------------------------------------------------------- validator

def _el(number, name, status, detail):
    return {"element": number, "name": name, "status": status,
            "detail": detail}


def validate_planchet(args):
    """Check an arbitrary payload against the nine + conditionals.

    Recognizes the TAP planchet shape natively, and the house's JV
    passport payload shape via documented aliases (payload_id,
    credential.*, membership_state, register_receipts) so the report
    on the JV instrument names what it actually carries."""
    payload = (args or {}).get("payload")
    if not isinstance(payload, dict):
        return {"valid_json_object": False,
                "verdict": "NOT EVALUATED -- 'payload' must be a "
                           "JSON object",
                "elements": [], "endorsement": ENDORSEMENT_NOTE}
    p = payload
    cred = p.get("credential") if isinstance(p.get("credential"),
                                             dict) else {}
    elements = []

    # 1 -- claim identity
    claim_id = p.get("claim_id") or p.get("payload_id")
    elements.append(_el(
        1, "claim identity",
        "PASS" if claim_id else "MISSING",
        f"claim identity present ({claim_id!r})" if claim_id else
        "no claim_id (or payload_id) -- a match cannot bind to an "
        "unidentified claim"))

    # 2 -- issuer identity + signature
    issuer = p.get("issuer") if isinstance(p.get("issuer"), dict) \
        else {}
    cred_issuer = cred.get("issuer") if \
        isinstance(cred.get("issuer"), dict) else {}
    issuer_id = issuer.get("id") or issuer.get("legal_name") or \
        cred_issuer.get("legal_name")
    signature = issuer.get("signature")
    if signature is None:
        signature = cred.get("signature")
    if not issuer_id:
        elements.append(_el(2, "issuer identity + signature",
                            "MISSING",
                            "no issuer identity in the artifact"))
    elif signature is None:
        elements.append(_el(
            2, "issuer identity + signature", "MISSING",
            "issuer identified but the instrument is UNSIGNED "
            "(signature null/absent) -- an unsigned instrument is "
            "not a TAP claim (SS3.1)"))
    else:
        try:
            raw = base64.b64decode(signature, validate=True)
            good = len(raw) == 64
        except Exception:
            good = False
        elements.append(_el(
            2, "issuer identity + signature",
            "PASS" if good else "INVALID",
            "issuer signature embedded (shape checked: base64, "
            "64 bytes; cryptographic verification is the keeper's "
            "act)" if good else
            "signature present but not a 64-byte base64 Ed25519 "
            "signature"))

    # 3 -- subject hashed only
    subject_hash = p.get("subject_hash")
    if subject_hash is None:
        elements.append(_el(
            3, "subject reference, hashed only", "MISSING",
            "no subject_hash in the artifact -- the subject "
            "reference does not travel in the instrument (it must "
            "be carried, hashed, SS3.1)"))
    elif _is_hex64(subject_hash):
        elements.append(_el(3, "subject reference, hashed only",
                            "PASS", "subject carried as SHA-256 "
                            "hash only"))
    else:
        elements.append(_el(
            3, "subject reference, hashed only", "INVALID",
            "subject reference present but not a SHA-256 hash (64 "
            "lowercase hex) -- a raw or malformed identifier must "
            "never be inscribed"))

    # 4 -- the claim: fact + terms hash-bound and readable
    claim = p.get("claim") if isinstance(p.get("claim"), dict) \
        else {}
    fact = claim.get("fact")
    terms = p.get("terms") if isinstance(p.get("terms"), dict) \
        else {}
    terms_text = claim.get("terms_text")
    terms_url = claim.get("terms_url") or terms.get("url")
    terms_hash = claim.get("terms_hash") or terms.get("hash")
    terms_version = claim.get("terms_version") or \
        terms.get("version")
    if terms_text:
        actual = _sha256_hex(terms_text)
        if not terms_hash:
            elements.append(_el(
                4, "claim: fact + terms hash-bound and readable",
                "MISSING",
                "terms text carried but no terms_hash binds it "
                "(G4: the terms hash must travel)"))
        elif actual == terms_hash:
            elements.append(_el(
                4, "claim: fact + terms hash-bound and readable",
                "PASS" if fact else "INVALID",
                "terms text carried and recomputes to terms_hash"
                + ("" if fact else "; but no fact is stated")))
        else:
            elements.append(_el(
                4, "claim: fact + terms hash-bound and readable",
                "INVALID",
                "terms text does not recompute to the stated "
                "terms_hash -- text and hash bind different terms"))
    elif terms_url and terms_hash and _is_hex64(terms_hash):
        elements.append(_el(
            4, "claim: fact + terms hash-bound and readable",
            "PASS" if fact else "INVALID",
            "terms resolvable at a canonical address with a "
            "stated hash to verify against (content not fetched "
            "by this validator)"
            + ("" if fact else "; but no fact is stated")))
    elif terms_url or terms_version:
        elements.append(_el(
            4, "claim: fact + terms hash-bound and readable",
            "MISSING",
            "terms bound by version/URL only -- no terms_hash "
            "travels in the artifact, so the exact text accepted "
            "cannot be verified as unaltered (G4)"))
    else:
        elements.append(_el(
            4, "claim: fact + terms hash-bound and readable",
            "MISSING",
            "no terms text, address, or hash in the artifact"))

    # 5 -- completion rule
    rule = p.get("completion_rule")
    if rule is None:
        elements.append(_el(
            5, "completion rule", "MISSING",
            "no completion rule in the artifact -- the holder "
            "cannot learn from the instrument what completes it "
            "(G3)"))
    else:
        problems = []
        _check_completion_rule(rule, problems)
        elements.append(_el(
            5, "completion rule",
            "PASS" if not problems else "INVALID",
            "match-set + rule stated and well-formed"
            if not problems else "; ".join(problems)))

    # 6 -- verification destination
    destination = p.get("verification_destination")
    elements.append(_el(
        6, "verification destination",
        "PASS" if isinstance(destination, str) and
        destination.strip() else "MISSING",
        "matches are directed to " + repr(destination)
        if isinstance(destination, str) and destination.strip()
        else "the artifact names no destination for its matching "
             "acts (G3)"))

    # 7 -- expiry
    expires_at = p.get("expires_at")
    if expires_at is None:
        elements.append(_el(
            7, "expiry, in the instrument", "MISSING",
            "no expiry timestamp in the artifact -- the deadline "
            "lives, if anywhere, server-side, where the holder "
            "cannot read it (G3)"))
    else:
        dt = _parse_expiry(expires_at)
        if dt is None:
            elements.append(_el(
                7, "expiry, in the instrument", "INVALID",
                "expires_at is not an ISO-8601 timestamp with a "
                "timezone"))
        elif dt <= datetime.now(timezone.utc):
            elements.append(_el(
                7, "expiry, in the instrument", "INVALID",
                "expires_at has passed -- the claim stands "
                "lapsed"))
        else:
            elements.append(_el(7, "expiry, in the instrument",
                                "PASS",
                                "expiry carried in the instrument "
                                "and still ahead"))

    # 8 -- state legible
    state = p.get("state") or p.get("membership_state") or \
        cred.get("status")
    authorization = p.get("authorization")
    if authorization is None and cred:
        authorization = cred.get("authorization")
    if not state:
        elements.append(_el(8, "state, legible", "MISSING",
                            "no lifecycle state legible in the "
                            "artifact"))
    elif state in KNOWN_STATES or isinstance(state, str):
        detail = f"state legible: {state!r}"
        status = "PASS"
        if str(state).startswith("pending") and \
                authorization is not None:
            status = "INVALID"
            detail += ("; but a pending instrument carries an "
                       "authorization block -- invalid by "
                       "construction")
        elements.append(_el(8, "state, legible", status, detail))

    # 9 -- birth receipt
    birth = p.get("birth_receipt") if \
        isinstance(p.get("birth_receipt"), dict) else None
    receipts = p.get("register_receipts")
    if birth and birth.get("index") is not None and \
            _is_hex64(birth.get("leaf_hash")):
        elements.append(_el(9, "birth receipt", "PASS",
                            "register coordinates of the issuance "
                            "leaf carried (index + leaf hash)"))
    elif birth and birth.get("status") == "to_be_cut_at_issuance":
        elements.append(_el(
            9, "birth receipt", "PASS",
            "slot present and honestly marked "
            "to_be_cut_at_issuance -- correct for a freshly "
            "built, not-yet-inscribed planchet"))
    elif isinstance(receipts, list) and receipts and \
            isinstance(receipts[0], dict) and \
            receipts[0].get("index") is not None and \
            _is_hex64(receipts[0].get("leaf_hash")):
        elements.append(_el(
            9, "birth receipt", "PASS",
            "issuance leaf coordinates carried in "
            "register_receipts[0] (index + leaf hash)"))
    else:
        elements.append(_el(
            9, "birth receipt", "MISSING",
            "no birth receipt or issuance-leaf coordinates in "
            "the artifact -- the holder's half of the record "
            "does not exist from the claim's birth"))

    # conditionals
    conditionals = []
    authority_reference = p.get("authority_reference")
    if authority_reference is not None:
        problems = []
        _check_authority_reference(authority_reference, problems)
        conditionals.append({
            "name": "authority reference",
            "status": "PASS" if not problems else "INVALID",
            "detail": "standing grant cited by reference only"
                      if not problems else "; ".join(problems)})
    elif p.get("invokes_standing_grant"):
        conditionals.append({
            "name": "authority reference", "status": "MISSING",
            "detail": "a standing grant is invoked but no "
                      "authority reference is carried"})
    else:
        conditionals.append({
            "name": "authority reference",
            "status": "NOT_INVOKED",
            "detail": "no standing grant invoked"})
    instruction = p.get("completion_instruction")
    if instruction is not None:
        conditionals.append({
            "name": "completion instruction", "status": "PASS",
            "detail": "operative instruction carried in the "
                      "claim"})
    elif p.get("operative"):
        conditionals.append({
            "name": "completion instruction", "status": "MISSING",
            "detail": "the Notch sought is operative but no "
                      "completion instruction is carried"})
    else:
        conditionals.append({
            "name": "completion instruction",
            "status": "NOT_OPERATIVE",
            "detail": "the Notch sought is evidentiary only"})

    channel = p.get("channel")
    if channel is None:
        conditionals.append({
            "name": "channel", "status": "NOT_DECLARED",
            "detail": "no channel declared in the artifact -- "
                      "the channel is an inscribed property of "
                      "the claim (TAP SS2.1.5): 'open' (published "
                      "claim, open recovery, common carriage "
                      "eligible) or 'directed' (named "
                      "counterparty, key-authenticated recovery)"})
    elif channel in ("open", "directed"):
        conditionals.append({
            "name": "channel", "status": "PASS",
            "detail": ("open channel -- published claim, open "
                       "recovery, eligible for common carriage"
                       if channel == "open" else
                       "directed channel -- named counterparty, "
                       "key-authenticated recovery, never common "
                       "carriage")})
    else:
        conditionals.append({
            "name": "channel", "status": "INVALID",
            "detail": f"channel {channel!r} is neither 'open' "
                      f"nor 'directed'"})
    quantity_cap = p.get("quantity_cap")
    if quantity_cap is None:
        conditionals.append({
            "name": "quantity cap", "status": "NOT_SET",
            "detail": "no quantity cap inscribed -- the claim "
                      "is bounded by its expiry alone"})
    elif isinstance(quantity_cap, int) and \
            not isinstance(quantity_cap, bool) and \
            quantity_cap >= 1:
        conditionals.append({
            "name": "quantity cap", "status": "PASS",
            "detail": f"inscribed maximum of {quantity_cap} "
                      f"counted performances; reaching it "
                      f"inscribes an exhaustion lapse (TAP "
                      f"MUST 23)"})
    else:
        conditionals.append({
            "name": "quantity cap", "status": "INVALID",
            "detail": "quantity_cap is present but is not a "
                      "positive integer"})

    passed = sum(1 for e in elements if e["status"] == "PASS")
    cond_bad = [c for c in conditionals
                if c["status"] in ("MISSING", "INVALID")]
    conformant = passed == 9 and not cond_bad
    return {
        "verdict": ("CONFORMANT -- the instrument carries the "
                    "full required core of TAP SS3.1"
                    if conformant else
                    "NOT CONFORMANT -- the instrument does not "
                    "carry the full required core of TAP SS3.1 "
                    "and is not a TAP claim, whatever its issuer "
                    "calls it (SS5.1 MUST 17)"),
        "conformant": conformant,
        "core_passed": f"{passed}/9",
        "elements": elements,
        "conditionals": conditionals,
        "endorsement": ENDORSEMENT_NOTE,
    }
