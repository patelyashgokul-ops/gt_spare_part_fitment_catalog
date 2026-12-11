Spare-Part Fitment Catalog — Phase 1
==================================

Golok Technology | Odoo 20 Community | 20.0.1.0.0 | OPL-1

This foundation stores company-specific vehicle identities, variant-level
product profiles, draft applicability evidence, and part references. It does
not yet match vehicles, approve evidence, validate sales, or expose website
interfaces. No vehicle database or genuine automotive compatibility data is
included. Contact: patelyash.gokul@gmail.com.

Installation and permissions
----------------------------

Install ``gt_spare_part_fitment_catalog`` from the configured custom addons
directory. The sole direct dependency is ``product`` (which already brings
``mail``). All inspected transitive dependencies use LGPL-3. Sales, stock,
portal and website dependencies belong to the later integration phases.

Assign an internal user one of these groups:

* Spare-Part Fitment User: reads vehicle masters and profiles; only verified
  mappings are readable. Since verification is disabled, no draft evidence is
  exposed to this role. References have no approval lifecycle in Phase 1, so
  their read permission intentionally exposes no records to this role.
* Spare-Part Fitment Editor: adds and edits master data, profiles, draft
  mappings and references. Cannot archive, delete or verify records.
* Spare-Part Fitment Manager: includes Editor; can archive and restore records
  and edit company policy through the scoped Settings dialog. It grants no
  Sales, Inventory, Accounting, product-management or administrator group.

The installed Odoo 20 source uses ``ir.access`` for both permissions and
restrictions. ``security/ir.access.csv`` replaces older versions' separate ACL
and ``ir.rule`` files. Every persistent custom business model has a global
company restriction which group permissions cannot widen. No public or portal
permissions are granted. Odoo enforces mutually exclusive internal/external
user roles when groups are assigned.

Company and product behavior
----------------------------

Every catalog record has a mandatory company. The default is the operating
company; assignment requires both actual membership and an enabled operating
company. Company identities cannot be reassigned. Parent relations must be in
the same company; active children require active parents. Archive children
before parents and restore parents before children. All catalog deletion is
disabled, including for managers: archive records to preserve history.

Profiles point to existing ``product.product`` variants, with one profile per
variant/company, including archived profiles. Shared products may have several
isolated company profiles. A company-owned product must match the profile's
company. Referenced profile product identities are immutable. Product company
changes are rejected if they would invalidate profiles, including profiles the
caller cannot read; the error does not disclose their identifiers.

Product smart buttons and counts respect the calling user's permissions and
current operating company. Counts use grouped queries and have user/company
dependent caches. Template summaries aggregate variant profiles without
assigning fitment to every variant. No product price, UoM, barcode, currency,
valuation, variant-generation or stock behavior is replaced. Standard
non-fitment products require no profiles.

Canonical identities and ranges
-------------------------------

Names and codes are stripped of surrounding whitespace. Codes are normalized
using Unicode casefold. Type/make codes are unique per company; model codes
are unique per company/make; configuration codes are unique per company.
Archived identities remain reserved.

Configuration identity consists of company, model, and normalized generation,
engine code, engine description, fuel type, body type, transmission and market.
Optional values are stripped and casefolded; missing and whitespace-only values
both become the empty string. The canonical qualifier tuple is serialized as
JSON and stored as a SHA-256 digest to keep database index keys bounded.
Name and configuration code are display/business identifiers, not mechanical
qualifiers. Manufacturing years are whole integers in the fixed documented
range 1886–2100, inclusive. Identical qualifier tuples may occupy disjoint
year ranges but cannot overlap, even at a shared endpoint or across archived
records. Different qualifier tuples can legitimately overlap.

Unknown engine or generation values identify an unknown configuration. They
never mean all engines or all generations. This phase implements identity
validation only; no matching fallback or implicit wildcard behavior exists.
Changing a referenced configuration's mechanical identity or years is blocked.
Model parent relationships cannot change once configurations reference them.

Mapping scopes and references
-----------------------------

Exact mappings require a configuration and its matching vehicle type, with
mapping years contained within the configuration's inclusive production range.
Universal mappings explicitly identify one vehicle type and an inclusive year
range, have no exact configuration, and declare compatible applicability.
Universal never means all vehicles worldwide. Exact duplicate evidence is
prevented by partial unique indexes, including archived evidence. Contradictory
or overlapping draft claims remain draft evidence; authorized conflict
resolution and verified interval conflicts belong to Phase 2.

All new mappings start in draft. Create/import/RPC state assignment to any
other state, and every explicit state write, are rejected even for a manager
or superuser. Caller-controlled context cannot enable verification. Non-draft
records are immutable through the Phase 1 ORM. Source type, source reference
and source date are available for future evidence validation, but no incomplete
approval workflow is shipped.

Creation validates effective ORM defaults before applying integrity checks.
This includes caller-supplied ``default_*`` context values and stored defaults,
so omitted fields cannot bypass draft-state, archive authorization, whole-year,
derived-field, or company validation. A profile's default product is resolved
before locking its template for company consistency.

Reference identity is profile, reference type, casefolded/trimmed reference
number and casefolded/trimmed manufacturer. Original display values are
preserved. Punctuation and internal whitespace are preserved deliberately:
``AB-12`` and ``AB12`` are different references. The same reference may identify
several legitimate variants. A reference match is never compatibility proof.
Comprehensive reference search and approval policy are Phase 2 work.

Concurrency and operating limits
--------------------------------

Database constraints and unique indexes protect exact identities. Catalog
mutations update the company's row in deterministic company order before
validating ranges and parent relationships. Under Odoo's REPEATABLE READ
transactions, a concurrent stale writer receives a serialization failure;
the normal Odoo service transaction retry obtains a fresh snapshot. Direct
integration scripts must also retry serialization failures. Advisory locks
alone would not refresh a stale snapshot and are deliberately not used.
Product-template row updates serialize profile creation against product
company reassignment. These lock updates preserve the existing write date.

This is a conservative Phase 1 locking strategy. It serializes catalog writes
within a company and needs Phase 5 throughput benchmarking and possibly finer
locking. The design targets are not measured performance claims. Constraints
validate batch operations transactionally; RPC/import transaction failures
roll back, and direct ORM callers should use transaction/savepoint boundaries.

Settings and future work
-----------------------

Company policies default to validation disabled, unknown fitment blocked, and
source evidence required. The Settings dialog explicitly identifies future
behavior. A narrowly scoped server method checks manager rights and actual
company membership, then elevates only the three fixed policy fields; it does
not grant general company-write permission. Standard res.config.settings is
also extended for administrators who have fitment management rights.

Phase 2 must implement matching, evidence checks, verification authorization,
immutable revisions, verified conflicts, references search and internal finder.
Phase 3 must implement import preview/idempotency and sales guards. Website
features are Phase 4. Reporting, performance and release verification remain
in Phases 5–6. No operational guard or publication readiness is claimed here.

Verification
------------

Reusable tests, runners, exact commands, acceptance mapping and evidence are
inside ``.test/``. Test data is fictitious and runs only in generated isolated
databases. The test addon is not a production dependency. Backend view-contract
checks are distinct from visual CSS/responsive/browser checks, which have not
been performed. No Computer Use is used. Keep ``.test/`` through development;
remove it only during the final phase after collecting release evidence.
