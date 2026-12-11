Spare-Part Fitment Catalog
==========================

Golok Technology | Odoo 20 Community | OPL-1 | Version 20.0.1.0.0

Phase 2 implements internal vehicle compatibility discovery and evidence review.
Sales enforcement, import preview, website and customer garages are later phases.
No customer release package or Apps Store description is produced in this phase.

Matching service
----------------

``gt.fitment.engine`` is an AbstractModel. Its private methods are intended for
trusted addon consumers; they are not unrestricted RPC endpoints::

    selection = {
        'company_id': env.company.id,
        'vehicle_config_id': configuration.id,
        'manufacturing_year': 2020,
    }
    decision = env['gt.fitment.engine']._evaluate(product_variant, selection)
    decisions = env['gt.fitment.engine']._evaluate_batch(product_variants, selection)

``_resolve_selection`` derives and checks vehicle type, make, model and mechanical
qualifiers against the exact configuration. Contradictory identities raise a
validation error. Unauthorized companies/products raise an access error. Missing
configuration/year, inactive configurations/parents and out-of-range years cannot
produce a positive result. No configuration is automatically selected.

Every decision includes the exact product variant, company, vehicle, year,
``state``, ``reason_code``, message, authorized mapping IDs/revisions, timestamp,
and ``blocking_integrity_issue``. Generic decisions contain no source documents
or private review notes. Callers must preserve the following distinctions:

* ``compatible``: active verified positive evidence applies.
* ``incompatible``: active verified negative evidence applies.
* ``unknown``: missing evidence, incomplete selection, or conflicting data.
* ``not_required``: an active profile explicitly does not require fitment.

``NO_VERIFIED_MAPPING`` is different from ``ENGINE_SELECTION_REQUIRED`` or
``AMBIGUOUS_VEHICLE``. ``CONFLICTING_VERIFIED_DATA`` is a blocking catalog integrity
issue, never a normal missing-fitment exception. Known negative evidence takes
precedence over a disabled fitment-required setting. ``not_required`` is never
included by ``_find_compatible`` as verified compatibility.

Exact and universal evidence
----------------------------

Exact mappings apply only to the exact variant, company, configuration and
inclusive manufacturing years. Engine/generation/market identities are not
inferred from model names or missing qualifiers. Sibling variants do not inherit
one another's compatibility.

Universal mappings explicitly declare vehicle type and inclusive years, with no
exact configuration. They require evidence supporting the entire declared scope.
This deliberately coarse scope cannot express make, engine or regional
exceptions. Evidence limited to particular makes, models, engines or markets must
use exact mappings. Universal car evidence never applies to motorcycles.

Overlapping opposite verified mappings are rejected, including universal/exact
contradictions. Same-sign overlapping evidence is retained separately. Exact
identity duplicates are rejected. The company-row UPDATE serialization inherited
from Phase 1 protects both conflict checks and replacement approvals under Odoo's
REPEATABLE READ isolation. A serialization failure must retry the entire request
in a new transaction; it is never interpreted as a compatibility result.

Review and history
------------------

Editors create drafts and submit managerial reviews. Managers verify/reject,
retire with a reason, and restore after revalidation. Rejection requires a reason.
Rejected records can return to draft; verified records require a new draft
revision. Direct state/verification-metadata writes, imports, context defaults and
manual history mutation are guarded on the server.

A revision leaves the original effective until the new draft is verified. Approval
validates evidence/conflicts and atomically retires its original. Failed approval
leaves the original unchanged. Only one replacement can supersede an original.
Append-only history snapshots preserve textual product/vehicle identities and
source metadata. Database administrators are outside this application guarantee.

Verification records the responsible manager and actual time. It means the
manager approved the supplied evidence, not manufacturer certification or an
independent safety guarantee. Review notes are mandatory. Source-only references
must describe a document/catalogue location or recorded test (at least 12
characters); a short part number is not sufficient. Evidence attachments must be
private, token-free and attached to the same mapping/company. Historical files
cannot be modified, reassigned or deleted through the application.

References and Parts Finder
---------------------------

Reference normalization trims outer whitespace and uses Unicode casefolding,
while preserving meaningful punctuation. Indexed normalized references and
normalized product SKU/barcode keys support literal exact searches. Partial
searches require at least three characters and never imply equivalent parts.
Reference discovery returns distinct authorized variants, bounded to 100 per
page with deterministic ordering. A shared reference proves no fitment.

The internal Parts Finder supports reference-only discovery and sequential exact
vehicle selection. Positive discovery defaults to verified compatible results;
negative/unknown results remain clearly labelled. Searches/results are private to
their creator and company. Inputs invalidate old results. Product/evidence actions
recheck access; future order workflows must always evaluate current decisions.

Security and validation
-----------------------

Fitment User: authorized vehicles, verified mappings, references and finder.
Catalog Editor: drafts, revision proposals and private evidence/history.
Fitment Manager: verification, rejection, retirement/restoration and review.
Public/portal users receive no direct internal-model permissions. No product
search uses sudo. History append is narrowly scoped to private workflow logic.
Odoo 20 uses ``ir.access`` for both permissions and company/ownership restrictions.

Product summaries are computed in the caller's permissions and current company.
Standard inventory, pricing, monetary fields and accounting behavior are retained.

Actual runtime commands, logs, tests, benchmarks and acceptance status are in
``.test/``. Backend UI-contract checks do not verify visual CSS/browser rendering.
See ``.test/development_state.md`` for the authoritative current phase decision.
