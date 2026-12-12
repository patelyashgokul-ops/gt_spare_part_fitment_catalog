from collections import defaultdict
from odoo import fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain
from .catalog_base import PREFIX, normalize
from .vehicle_config import QUALIFIERS


class FitmentEngine(models.AbstractModel):
    _name = 'gt.fitment.engine'
    _description = 'Central Fitment Decision Service'

    def _authorize(self, company_id):
        if not self.env.su and not self.env.user.has_group(PREFIX+'group_user'):
            raise AccessError(_('Internal fitment access is required.'))
        if not isinstance(company_id, int) or isinstance(company_id, bool):
            raise ValidationError(_('An explicit company is required.'))
        self.env['gt.fitment.part.profile']._authorize_company([company_id])
        company = self.env['res.company'].browse(company_id).exists()
        company.check_access('read')
        if not company:
            raise ValidationError(_('Invalid company.'))

    def _resolve_selection(self, selection):
        s = dict(selection)
        self._authorize(s.get('company_id'))
        company = s['company_id']
        records = {}
        for key, model in [('vehicle_type_id', 'type'), ('make_id', 'make'), ('model_id', 'model'), ('vehicle_config_id', 'config')]:
            if s.get(key):
                if type(s[key]) is not int:
                    raise ValidationError(_('Vehicle identities must be integer record IDs.'))
                rec = self.env['gt.fitment.vehicle.'+model].browse(s[key]).exists()
                rec.check_access('read')
                if not rec or rec.company_id.id != company:
                    raise ValidationError(_('Invalid vehicle company or identity.'))
                records[key] = rec
        c = records.get('vehicle_config_id')
        model = c.model_id if c else records.get('model_id')
        make = model.make_id if model else records.get('make_id')
        kind = model.vehicle_type_id if model else records.get('vehicle_type_id')
        for key, rec in [('model_id', model), ('make_id', make), ('vehicle_type_id', kind)]:
            if rec:
                rec.check_access('read')
                if s.get(key) and s[key] != rec.id:
                    raise ValidationError(_('Contradictory vehicle identity.'))
                s[key] = rec.id
        for rec in [c, model, make, kind]:
            if rec and (not rec.active or rec.company_id.id != company):
                return s, 'INACTIVE_CONFIGURATION'
        year = s.get('manufacturing_year')
        if year and (type(year) is not int or not 1886 <= year <= 2100):
            raise ValidationError(_('Manufacturing year must be a whole year between 1886 and 2100.'))
        if c:
            for key in QUALIFIERS:
                if s.get(key) and normalize(s[key]) != normalize(c[key]):
                    raise ValidationError(_('Contradictory mechanical qualifier: %s', key))
                s[key] = c[key]
            if year and not c.year_from <= year <= c.year_to:
                return s, 'YEAR_OUTSIDE_RANGE'
        if not c or not year:
            return s, 'ENGINE_SELECTION_REQUIRED' if model and not c else 'AMBIGUOUS_VEHICLE'
        return s, None

    def _validate_mapping_vehicle(self, mapping):
        if not mapping.profile_id.active or not mapping.product_id.active or not mapping.vehicle_type_id.active:
            raise ValidationError(_('Mapping parents must be active.'))
        if mapping.scope_type == 'exact':
            resolved_selection, reason = self._resolve_selection({'company_id': mapping.company_id.id,
                                                'vehicle_config_id': mapping.vehicle_config_id.id,
                                                'manufacturing_year': mapping.year_from})
            if reason:
                raise ValidationError(_('Mapping configuration is not eligible: %s', reason))

    def _check_conflicts(self, mapping, exclude):
        # All mutation paths acquire the catalog company row update first.
        # SQL intentionally checks invisible draft/evidence rows without exposing
        # their IDs. No privileged record payload is returned to the caller.
        self.env['gt.fitment.mapping'].flush_model()
        self.env.cr.execute('''SELECT id FROM gt_fitment_mapping
            WHERE company_id=%s AND profile_id=%s AND active AND verification_state='verified'
            AND id != ALL(%s) AND year_from <= %s AND year_to >= %s
            AND vehicle_type_id=%s
            AND (scope_type='universal' OR %s='universal' OR vehicle_config_id=%s)
            AND (applicability != %s OR
                 (scope_type=%s AND vehicle_config_id IS NOT DISTINCT FROM %s
                  AND year_from=%s AND year_to=%s)) LIMIT 1''',
            [mapping.company_id.id, mapping.profile_id.id, [mapping.id]+list(exclude),
             mapping.year_to, mapping.year_from, mapping.vehicle_type_id.id,
             mapping.scope_type, mapping.vehicle_config_id.id or None, mapping.applicability,
             mapping.scope_type, mapping.vehicle_config_id.id or None, mapping.year_from, mapping.year_to])
        if self.env.cr.fetchone():
            raise ValidationError(_('Contradictory verified overlap or duplicate verified applicability. Retire or revise the existing mapping.'))

    def _mapping_domain(self, selection):
        """One applicability predicate, shared by decisions and discovery."""
        s = selection
        return (Domain('company_id', '=', s['company_id']) & Domain('active', '=', True)
                & Domain('verification_state', '=', 'verified')
                & Domain('year_from', '<=', s['manufacturing_year'])
                & Domain('year_to', '>=', s['manufacturing_year'])
                & Domain('vehicle_type_id', '=', s['vehicle_type_id'])
                & ((Domain('scope_type', '=', 'exact') & Domain('vehicle_config_id', '=', s['vehicle_config_id']))
                   | (Domain('scope_type', '=', 'universal') & Domain('vehicle_config_id', '=', False))))

    def _profile_state_domain(self, selection, state):
        domain = (Domain('company_id', '=', selection['company_id']) & Domain('active', '=', True)
                  & Domain('product_id.active', '=', True))
        if state == 'all':
            return domain
        applicable = self._mapping_domain(selection)
        positive = Domain('mapping_ids', 'any', applicable & Domain('applicability', '=', 'compatible'))
        negative = Domain('mapping_ids', 'any', applicable & Domain('applicability', '=', 'incompatible'))
        if state == 'compatible':
            return domain & positive & ~negative
        if state == 'incompatible':
            return domain & negative & ~positive
        if state == 'unknown':
            return domain & ((positive & negative) | (Domain('fitment_required', '=', True) & ~positive & ~negative))
        raise ValidationError(_('Unsupported compatibility discovery filter.'))

    def _reference_state_domain(self, selection, state):
        s, invalid = self._resolve_selection(selection)
        if state == 'all':
            return Domain.TRUE
        if invalid:
            return Domain.TRUE if state == 'unknown' else Domain.FALSE
        profiles = self._profile_state_domain(s, state)
        domain = Domain('fitment_profile_ids', 'any', profiles)
        if state == 'unknown':
            active_profile = Domain('company_id', '=', s['company_id']) & Domain('active', '=', True)
            domain |= Domain('fitment_profile_ids', 'not any', active_profile)
        return domain

    def _find_by_state(self, selection, state='compatible', limit=50, offset=0, category_id=None):
        s, invalid = self._resolve_selection(selection)
        if invalid:
            return []
        domain = self._profile_state_domain(s, state)
        if category_id:
            domain &= Domain('product_id.categ_id', 'child_of', category_id)
        profiles = self.env['gt.fitment.part.profile'].search(
            domain, limit=max(1, min(int(limit), 100)), offset=max(0, int(offset)), order='product_id, id')
        decisions = self._evaluate_resolved(profiles.product_id, s, invalid)
        return [r for r in decisions if state == 'all' or r['state'] == state]

    def _evaluate_batch(self, products, selection):
        s, invalid = self._resolve_selection(selection)
        return self._evaluate_resolved(products, s, invalid)

    def _evaluate_resolved(self, products, s, invalid):
        # Service authorization belongs to the service caller, even if an
        # internal consumer passed recordsets originating in another environment.
        products = self.env['product.product'].browse(products.ids)
        products.check_access('read')
        if len(products.exists()) != len(products):
            raise ValidationError(_('Choose existing product variants.'))
        if any(p.company_id and p.company_id.id != s['company_id'] for p in products):
            raise AccessError(_('Product is outside the selected company.'))
        profiles = self.env['gt.fitment.part.profile'].search([
            ('company_id', '=', s['company_id']), ('product_id', 'in', products.ids), ('active', '=', True)])
        by_product = {p.product_id.id: p for p in profiles}
        mappings = self.env['gt.fitment.mapping']
        if not invalid:
            mappings = mappings.search(Domain('profile_id', 'in', profiles.ids) & self._mapping_domain(s))
        grouped = defaultdict(list)
        for m in mappings:
            grouped[m.product_id.id].append(m)
        results = []
        for p in products:
            profile = by_product.get(p.id)
            matches = grouped[p.id] if p.active else []
            signs = {m.applicability for m in matches}
            state, reason = 'unknown', invalid or 'NO_VERIFIED_MAPPING'
            if not invalid:
                if len(signs) > 1:
                    reason = 'CONFLICTING_VERIFIED_DATA'
                elif signs == {'incompatible'}:
                    state, reason = 'incompatible', 'EXPLICIT_INCOMPATIBILITY'
                elif signs == {'compatible'}:
                    state = 'compatible'
                    reason = 'EXACT_VERIFIED_MATCH' if any(m.scope_type == 'exact' for m in matches) else 'UNIVERSAL_VERIFIED_MATCH'
                elif not profile:
                    reason = 'NO_FITMENT_PROFILE'
                elif not profile.fitment_required:
                    state, reason = 'not_required', 'FITMENT_NOT_REQUIRED'
            results.append(dict(product_id=p.id, company_id=s['company_id'],
                vehicle_config_id=s.get('vehicle_config_id'), manufacturing_year=s.get('manufacturing_year'),
                state=state, reason_code=reason, message=reason.replace('_', ' ').capitalize(),
                mapping_ids=[m.id for m in matches], revisions=[{'id':m.id, 'revision':m.revision_number} for m in matches],
                evaluated_at=fields.Datetime.to_string(fields.Datetime.now()),
                blocking_integrity_issue=reason == 'CONFLICTING_VERIFIED_DATA'))
        return results

    def _evaluate(self, product, selection):
        product.ensure_one()
        return self._evaluate_batch(product, selection)[0]

    def _find_compatible(self, selection, limit=50, offset=0, category_id=None):
        return self._find_by_state(selection, 'compatible', limit, offset, category_id)

    def _search_references(self, term, company_id, partial=False, limit=50, offset=0, category_id=None, selection=None, state='all'):
        self._authorize(company_id)
        term = normalize(term)
        if not term:
            return []
        if len(term) > 128 or (partial and len(term) < 3):
            raise ValidationError(_('Use 3–128 characters for partial search; exact search allows 1–128.'))
        limit, offset = max(1, min(int(limit), 100)), max(0, int(offset))
        op = 'ilike' if partial else '=ilike'
        # Escape LIKE metacharacters so exact search remains literal.
        pattern = term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        refs = Domain('company_id', '=', company_id) & Domain('active', '=', True) & Domain('profile_id.active', '=', True) & Domain('normalized_reference', 'ilike' if partial else '=', pattern if partial else term)
        domain = Domain('active', '=', True) & Domain('company_id', 'in', [False, company_id]) & (
            Domain('fitment_search_sku', 'ilike' if partial else '=', pattern if partial else term) | Domain('fitment_search_barcode', 'ilike' if partial else '=', pattern if partial else term) |
            Domain('fitment_profile_ids.reference_ids', 'any', refs) | Domain('name', op, pattern))
        if category_id:
            domain &= Domain('categ_id', 'child_of', category_id)
        if selection:
            if selection.get('company_id') != company_id:
                raise ValidationError(_('Reference and vehicle selection companies must agree.'))
            domain &= self._reference_state_domain(selection, state)
        products = self.env['product.product'].search(domain, limit=limit, offset=offset, order='default_code, id')
        return [{'product_id':p.id, 'match_mode':'partial' if partial else 'exact',
                 'state':'unknown', 'reason_code':'REFERENCE_ONLY',
                 'message':'Reference discovery does not establish vehicle compatibility.'} for p in products]

    def _evidence(self, mapping):
        mapping = self.env['gt.fitment.mapping'].browse(mapping.ids)
        mapping.check_access('read')
        if not self.env.su and not self.env.user.has_group(PREFIX+'group_editor'):
            raise AccessError(_('Evidence is restricted to catalog reviewers.'))
        mapping.evidence_attachment_ids.check_access('read')
        return mapping.read(['source_type', 'source_reference', 'source_date', 'evidence_attachment_ids', 'verification_notes'])
