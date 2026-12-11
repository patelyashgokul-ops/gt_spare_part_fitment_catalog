"""Narrow website projection. All compatibility predicates belong to the engine."""
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain
from odoo.tools import SQL
from .catalog_base import normalize
from .vehicle_config import QUALIFIERS


def positive_int(value):
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).isascii() or not str(value).isdigit() or len(str(value)) > 10 or int(value) <= 0:
        raise ValidationError(_('Choose a valid vehicle option.'))
    return int(value)


class Website(models.Model):
    _inherit = 'website'

    fitment_finder_enabled = fields.Boolean(default=True)
    fitment_show_shop_selector = fields.Boolean(default=True)
    fitment_show_product_status = fields.Boolean(default=True)
    fitment_enable_my_garage = fields.Boolean(default=True)
    fitment_show_reference_search = fields.Boolean(default=True)
    fitment_default_compatible_filter = fields.Boolean(default=False)
    fitment_public_help_text = fields.Char(default='Choose your exact vehicle to discover verified compatible parts.')

    def write(self, vals):
        if any(k.startswith('fitment_') for k in vals) and not self.env.su and not self.env.user.has_group('website.group_website_designer'):
            raise AccessError(_('Website administration access is required.'))
        return super().write(vals)

    def _fitment_service(self):
        self.ensure_one()
        # Keep the visitor's standard product access context. Only the narrowly
        # elevated catalog engine switches to the trusted website company.
        return self.env['gt.fitment.website.service'].with_context(website_id=self.id)


class PublicService(models.AbstractModel):
    _name = 'gt.fitment.website.service'
    _description = 'Private service for public-safe website fitment projections'

    def _website(self):
        website = self.env['website'].browse(self.env.context.get('website_id')).exists()
        website.ensure_one()
        return website

    def _engine(self):
        return self.env['gt.fitment.engine'].sudo().with_context(allowed_company_ids=[self._website().company_id.id])

    def _selection(self, config_id, year):
        selection = dict(company_id=self._website().company_id.id,
                         vehicle_config_id=positive_int(config_id), manufacturing_year=positive_int(year))
        resolved, invalid = self._engine()._resolve_selection(selection)
        if invalid:
            raise ValidationError(_('This vehicle is unavailable. Choose an exact active configuration and valid year.'))
        return resolved

    def _summary(self, selection):
        config = self.env['gt.fitment.vehicle.config'].sudo().browse(selection['vehicle_config_id'])
        labels = [config.make_id.name, config.model_id.name, str(selection['manufacturing_year'])]
        labels += [config[k] for k in QUALIFIERS if config[k]]
        return ' / '.join(labels)

    def _options(self, stage, **values):
        company = self._website().company_id.id
        Config = self.env['gt.fitment.vehicle.config'].sudo()
        domain = [('company_id', '=', company), ('active', '=', True), ('model_id.active', '=', True),
                  ('make_id.active', '=', True), ('vehicle_type_id.active', '=', True)]
        if stage not in ('types', 'makes', 'models', 'years', 'configs'):
            raise ValidationError(_('Invalid vehicle option.'))
        if stage != 'types':
            domain.append(('vehicle_type_id', '=', positive_int(values.get('type_id'))))
        if stage in ('models', 'years', 'configs'):
            domain.append(('make_id', '=', positive_int(values.get('make_id'))))
        if stage in ('years', 'configs'):
            domain.append(('model_id', '=', positive_int(values.get('model_id'))))
        if stage == 'configs':
            year = positive_int(values.get('year'))
            domain += [('year_from', '<=', year), ('year_to', '>=', year)]
        configs = Config.search(domain, order='id', limit=1001)
        if len(configs) > 1000:
            raise ValidationError(_('Too many configurations. Please contact the seller.'))
        if stage == 'years':
            return [{'id': y, 'name': str(y)} for y in sorted({y for c in configs for y in range(c.year_from, c.year_to + 1)}, reverse=True)]
        if stage == 'configs':
            return [{'id': c.id, 'name': ' / '.join([c.name] + [c[k] for k in QUALIFIERS if c[k]])} for c in configs]
        field = {'types': 'vehicle_type_id', 'makes': 'make_id', 'models': 'model_id'}[stage]
        return [{'id': r.id, 'name': r.name} for r in configs.mapped(field).sorted(lambda r: (r.name, r.id))]

    def _visible_product(self, product_id):
        website = self._website()
        if not website.has_ecommerce_access():
            raise AccessError(_('Product unavailable.'))
        product = self.env['product.product'].sudo(False).search(
            Domain('id', '=', positive_int(product_id)) & Domain('active', '=', True)
            & Domain('product_tmpl_id', 'any', website.sale_product_domain()), limit=1)
        if not product or not product._is_add_to_cart_allowed():
            raise AccessError(_('Product unavailable.'))
        return product

    def _decision(self, product, selection=None):
        company = self._website().company_id.id
        profile = self.env['gt.fitment.part.profile'].sudo().with_context(active_test=False).search([
            ('company_id', '=', company), ('product_id', '=', product.id)], limit=1)
        result = self._engine()._evaluate(product, selection or {'company_id': company})
        required = bool(profile and profile.fitment_required)
        if not required and (not profile or not selection) and result['state'] != 'incompatible' and not result['blocking_integrity_issue']:
            result['state'] = 'not_required'
        if profile and not profile.active and required:
            result['state'] = 'unknown'
        return dict(state=result['state'], required=required, conflict=result['blocking_integrity_issue'])

    def _message(self, state):
        return {'compatible': _('Verified fitment available for your selected vehicle.'),
                'incompatible': _('This part is not compatible with your selected vehicle.'),
                'unknown': _('Compatibility has not been verified. Contact the seller for assistance.'),
                'not_required': _('Vehicle compatibility validation is not required.'),
                'missing': _('Select your vehicle to check compatibility.')}[state]

    def _compatible_domain(self, selection):
        if not selection:
            return Domain.FALSE
        resolved = self._selection(selection['vehicle_config_id'], selection['manufacturing_year'])
        profiles = self._engine()._profile_state_domain(resolved, 'compatible')
        # SQL subquery: no materialized all-product list and no filtering after pagination.
        query = self.env['gt.fitment.part.profile'].sudo()._search(profiles)
        return self._product_domain_from_profiles(query)

    def _product_domain_from_profiles(self, query):
        # Without this boundary PostgreSQL can inline the private profile query
        # into a correlated variant search and reevaluate it for every template.
        # Resolve the set once, then retain normal visitor variant access rules.
        product_ids = SQL('WITH gt_fitment_public_products(product_id) AS MATERIALIZED (%s) '
                         'SELECT product_id FROM gt_fitment_public_products', query.select(query.table.product_id))
        return Domain('product_variant_ids', 'any', Domain('id', 'in', product_ids))

    def _reference_domain(self, term, partial=True):
        term = normalize(term)
        if not term or len(term) > 128 or (partial and len(term) < 3):
            return Domain.FALSE
        pattern = term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        refs = Domain.AND([[('company_id', '=', self._website().company_id.id), ('active', '=', True),
                            ('profile_id.active', '=', True), ('website_visible', '=', True)],
                          Domain('normalized_reference', 'ilike' if partial else '=', pattern if partial else term)])
        query = self.env['gt.fitment.reference'].sudo()._search(refs)
        profiles = self.env['gt.fitment.part.profile'].sudo()._search(Domain('reference_ids', 'in', query))
        return self._product_domain_from_profiles(profiles)


class Reference(models.Model):
    _inherit = 'gt.fitment.reference'
    website_visible = fields.Boolean(default=False, help='Explicitly approve this reference for public discovery. Notes and evidence stay private.')


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def _search_get_detail(self, website, order, options):
        detail = super()._search_get_detail(website, order, options)
        from odoo.http import request
        if request and request.env.website == website:
            from ..controllers.website_fitment import current_selection
            selected = current_selection()
            compatible = request.httprequest.args.get('compatible', '1' if website.fitment_default_compatible_filter else '0') == '1'
            if compatible:
                detail['base_domain'].append(website._fitment_service()._compatible_domain(selected))
            if website.fitment_show_reference_search:
                detail['search_extra'] = lambda env, term: website._fitment_service()._reference_domain(term)
        return detail
