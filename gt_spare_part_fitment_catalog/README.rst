Spare-Part Fitment Catalog
==========================

Phase 3 internal operations
---------------------------

Catalog Editors use Imports / Import Data to download a template, choose a company
and upload UTF-8 CSV. Comma delimiter, UTF-8 BOM, quoted delimiters and embedded
newlines are supported. Limits are 1 MiB, 1,000 nonblank data rows and 4,096
characters per field. Split larger files. Headers are exact and case-sensitive;
unknown, duplicate or missing required headers reject the file. All examples are
fictitious and establish no automotive compatibility.

Vehicle CSV requires vehicle_type_code, vehicle_type_name, make_code, make_name,
model_code, model_name, configuration_code, configuration_name, year_from,
year_to. Optional: generation, engine_code, engine_description, fuel_type,
body_type, transmission, market_code, notes. Codes resolve within the operating
company (model codes also within make). Years are whole inclusive years,
1886–2100. Identical parents/configurations are reused; conflicting names,
mechanical identities and overlapping identical ranges are rejected. No master
overwrite is supported.

Mapping CSV requires product_sku, scope_type, year_from, year_to, applicability,
source_type, source_reference. Optional columns: vehicle_configuration_code,
vehicle_type_code, source_date, notes. Exact scope requires a known active
configuration; universal requires an explicit type and an empty configuration.
Applicability is compatible or incompatible. Source types are manufacturer,
supplier, technical, database, inspection, other. Source references need at least
12 meaningful characters; source_date uses YYYY-MM-DD. This validates supplied
metadata, not its truth. Imported mappings always remain draft. Managers review
evidence and use the existing verification/revision actions afterwards.

Reference CSV requires product_sku, reference_type, reference_number. Optional:
manufacturer_name, source_reference, notes. Types: oem, mpn, aftermarket, cross.
Original reference values are preserved; identity trims/casefolds without removing
punctuation. Shared references across distinct variants are legitimate and never
imply compatibility or interchangeability.

SKU lookup is normalized exact lookup among accessible shared/company products;
missing, archived or ambiguous variants are errors. Imports never create products.
Missing profiles are explicitly proposed in preview, with fitment_required enabled.
Existing profile requirements are preserved. Existing identical mappings/references
are skipped; conflicting sources/notes are rejected instead of overwritten.

Preview creates import records and one private original-file attachment only.
The row view preserves original values, physical starting CSV line numbers,
normalized operations, proposed profiles, warnings, duplicates and errors. Any
blocking row rejects the whole batch. Correct the CSV and upload a new batch.
Changing a wizard's upload/company/type cancels its earlier unapplied preview.
Completed batches remain immutable. Error reports quote user data safely and
neutralize spreadsheet formulas; they contain no traceback or server configuration.

Fitment Managers apply reviewed batches. Apply checks file/payload hashes, locks
the company, and resolves current records again. Newly required operations must
have been reviewed; changed proposals need new validation. All catalog writes use
normal model create and constraints inside one savepoint. A failure rolls back
all production records and records a sanitized execution failure. Serialization
failures propagate for whole-request retry. Repeated application is idempotent.
Business identities, not checksums, govern repeated-file idempotency.

Sales users select one exact configuration and manufacturing year per quotation.
The central engine validates the hierarchy, company, activity and year range.
Parent/year changes clear dependent selections, invalidate approvals and refresh
informational line results. Parts Finder opens with the quotation selection and
adds only a freshly verified compatible variant through standard sale-line create.
Odoo retains pricing, descriptions, taxes, fiscal position and UoM behavior.

Confirmation re-evaluates current verified evidence under the catalog company
lock before Odoo writes the confirmed state or launches stock/procurement. Known
incompatibility and catalog conflicts always block, including when requirements
or general enforcement are disabled. Required unknown fitment follows company
policy: block or independent manager exception. Missing/ambiguous/inactive/invalid
vehicles and technical failures cannot receive exceptions. Unmanaged products
and optional profiles without applicable negative evidence retain ordinary sales
behavior. Not Required does not mean verified compatibility.

Fresh-company enforcement defaults to enabled and unknown policy to block.
An upgrade preserves existing company settings; review the former Phase 2 reserved
enable setting before operational use. Disabling general enforcement permits
missing evidence under company policy but never overrides verified incompatibility.
Only Fitment Managers can change requirements/archive profiles or change policy
through the dedicated settings interface. Product requirement changes are tracked.
Documentary source evidence is required by default for future mapping reviews.
If a manager disables that requirement, verification still requires a source type
and explicit manager review; without a source reference/file, the attestation must
contain at least 12 characters. This policy choice is saved in immutable mapping
history. Re-enabling it affects future reviews and does not rewrite earlier
verification. Existing files always retain private access and review integrity.
CSV imports retain their required source metadata under either policy.

Eligible exceptions are restricted to NO_VERIFIED_MAPPING (the engine also
reserves NO_FITMENT_PROFILE; an unmanaged product has no sales requirement).
Request from a quotation line with a meaningful business justification. An
independent Fitment Manager with actual order/company access must approve with a
meaningful reason. No manager is granted additional sales-order rights by this
addon. If no authorized independent reviewer exists, the request stays pending.
Evidence remains private, token-free, linked to its exception, and immutable after
review. Approval never creates a mapping and never changes Unknown to Compatible.

The canonical SHA-256 fingerprint includes company, order/line, customer, exact
variant, quantity/UoM, exact vehicle/year/mechanical identity, profile requirements,
applicable verified mapping revisions, decision/reason and company policy.
Targeted catalog/transaction changes invalidate active requests/approvals. Final
confirmation rechecks the fingerprint and reviewer authority regardless of stored
state. Cancellation invalidates active approvals; duplication copies neither
exceptions nor snapshots. Successful confirmation consumes approval once. Failure
rolls back state, stock operations, snapshots and consumption together.

Each relevant line receives an immutable confirmation-event snapshot containing
textual product/customer/vehicle identities, quantity/UoM, qualifiers, original
decision/revision data and exception approval context. Managers cannot edit or
delete snapshots. Cancellation/reconfirmation produces a new event. Consumed
exceptions cannot authorize reconfirmation. Confirmed fitment-relevant amendments
are blocked; use Odoo's standard cancellation/correction process, then fresh
validation. Deliveries, invoices, cancellations and refunds retain standard flows.

Direct creation/writing of confirmed state is rejected: integrations must call
action_confirm. The trusted state write uses a cursor/order-scoped Python
capability, not a client-supplied context flag. Import, exception and snapshot
models have company rules; sales history additionally uses the real order access
domain. Public/portal users have no private model or file access.

All mutating catalog/sales decisions use the existing ascending company-row UPDATE
lock, followed by order locks. Under REPEATABLE READ a concurrent stale operation
must retry the entire request. Coarse company serialization favors correctness;
production contention and large-catalog capacity require later load testing.
Test fixtures, receipts, logs, backend UI contracts and measurements live in .test.
Visual browser/CSS/responsive rendering is not verified. Phase 4 website selection,
public error handling, My Garage and the final dashboard remain outside this phase.

Golok Technology | Odoo 20 Community | OPL-1 | Version 20.0.1.0.0

Phase 2 implements internal vehicle compatibility discovery and evidence review.
Website selection and customer garages remain later phases.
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
independent safety guarantee. Review notes are mandatory. Under the default
documentary-evidence policy, source-only references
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

Website vehicle finder and My Garage (Phase 4)
---------------------------------------------

Install the standard Community eCommerce application with this addon. Configure
each website under its standard website form, in the Spare-Part Fitment group.
Website administrators control display switches and public assistance text;
company sales policy remains protected by the existing Fitment Manager workflow.
Disabling the finder does not disable cart, payment or confirmation validation.

The shop and product pages offer dependent vehicle type, make, model, bounded
manufacturing year and exact configuration choices. Choose the exact engine and
other qualifiers, then select Use this vehicle. The server validates every final
choice. Multiple configurations are never resolved by picking the first record.
Guest selections remain in the standard server-managed session, separately for
each website. An existing nonempty cart's persisted vehicle is authoritative.

Use Verified compatible parts only to restrict the standard shop before counts
and pagination. Categories, attributes, prices, sorting, publication and standard
pricelists remain Odoo's responsibility. A listed template has at least one
compatible variant; its other variants may require different vehicles. The
product panel checks the exact selected variant and uses neutral guidance if
verification fails. No manager exception is labelled as verified fitment.

Public reference discovery is opt-in per reference using Website Visible.
Existing reference records remain private by default. Names and SKUs retain
standard website search behavior; approved OEM, MPN, aftermarket and alternative
references extend it. Matching punctuation is retained. A reference match never
proves fitment or technical interchangeability. Private notes are never returned.

Authenticated customers use My Account / My Garage to save their selected
vehicle, rename it, replace its vehicle details with the current validated
selection, set a default, archive, restore or select it for shopping. Garages
belong to the individual login and website, not all contacts of a commercial
partner. Duplicate active vehicles are prohibited. There is at most one active
default per login/website; archiving the default leaves no default. Invalidated
configurations remain visible as unavailable and must be corrected before reuse.
Login never saves a guest vehicle automatically. Empty carts prefer the current
valid session selection, then the eligible saved default. Nonempty carts retain
their persisted vehicle. Logout relies on standard Odoo session cleanup; no
private garage payload is stored in the vehicle session.

Changing a nonempty cart's vehicle opens a review page. Cancel leaves it intact;
Apply retains all products, invalidates approvals through the existing sales
workflow and blocks checkout for unresolved required fitments. Stale cart
revisions require a reload. Conflicting recovery carts require an explicit choice
between the current and saved cart; their products are never silently merged.

Public additions require current verified compatibility for required products.
Unknown, incompatible and invalid selections are blocked without public overrides.
Ordinary products remain purchasable. Standard cart controls allow reductions and
removal of problematic lines. Checkout readiness, transaction creation and final
confirmation each evaluate current catalog data. Staff-assisted exceptions still
require the existing independent approval and current fingerprint.

If fitment becomes invalid after payment, the provider's actual result is retained,
the order remains unconfirmed, an internal note and manager review activities are
recorded, and fulfillment cannot begin through confirmation. Customers see that
payment is received or authorized while the order remains unconfirmed. Standard
refund and reconciliation tools remain available to authorized staff. No gateway,
automatic refunds, external catalogs, VIN data or dashboard is introduced.
