from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from .catalog_base import PREFIX, normalize
class ProductProduct(models.Model):
    _inherit = 'product.product'
    fitment_search_sku = fields.Char(compute='_compute_fitment_search_keys', store=True, index='trigram')
    fitment_search_barcode = fields.Char(compute='_compute_fitment_search_keys', store=True, index='trigram')
    _fitment_sku_exact = models.Index('(fitment_search_sku) WHERE active')
    _fitment_barcode_exact = models.Index('(fitment_search_barcode) WHERE active')

    @api.depends('default_code', 'barcode')
    def _compute_fitment_search_keys(self):
        for rec in self:
            rec.fitment_search_sku = normalize(rec.default_code)
            rec.fitment_search_barcode = normalize(rec.barcode)

    @api.model_create_multi
    def create(self, vals_list):
        keys = {'fitment_search_sku', 'fitment_search_barcode'}
        if any(keys & vals.keys() for vals in vals_list) or any('default_'+key in self.env.context for key in keys):
            raise ValidationError(_('Normalized search keys are derived from the standard SKU and barcode.'))
        return super().create(vals_list)
    fitment_profile_ids = fields.One2many('gt.fitment.part.profile', 'product_id', groups=PREFIX+'group_user')
    fitment_profile_count = fields.Integer(compute='_compute_fitment_counts', compute_sudo=False, groups=PREFIX+'group_user')
    fitment_mapping_count = fields.Integer(compute='_compute_fitment_counts', compute_sudo=False, groups=PREFIX+'group_user')
    fitment_reference_count = fields.Integer(compute='_compute_fitment_counts', compute_sudo=False, groups=PREFIX+'group_user')
    fitment_verified_count = fields.Integer(compute='_compute_fitment_states', compute_sudo=False, groups=PREFIX+'group_user')
    fitment_pending_count = fields.Integer(compute='_compute_fitment_states', compute_sudo=False, groups=PREFIX+'group_user')
    fitment_universal_count = fields.Integer(compute='_compute_fitment_states', compute_sudo=False, groups=PREFIX+'group_user')
    fitment_incompatible_count = fields.Integer(compute='_compute_fitment_states', compute_sudo=False, groups=PREFIX+'group_user')

    @api.depends_context('uid', 'company')
    @api.depends('fitment_profile_ids.mapping_ids.active', 'fitment_profile_ids.mapping_ids.verification_state', 'fitment_profile_ids.active')
    def _compute_fitment_states(self):
        groups = self.env['gt.fitment.mapping']._read_group([
            ('product_id', 'in', self.ids), ('company_id', '=', self.env.company.id),
            ('profile_id.active', '=', True), ('active', '=', True)],
            ['profile_id', 'verification_state', 'scope_type', 'applicability'], ['__count'])
        totals = {}
        for profile, state, scope, applicability, count in groups:
            values = totals.setdefault(profile.product_id.id, [0, 0, 0, 0])
            values[0] += count if state == 'verified' else 0
            values[1] += count if state == 'draft' else 0
            values[2] += count if state == 'verified' and scope == 'universal' else 0
            values[3] += count if state == 'verified' and applicability == 'incompatible' else 0
        for rec in self:
            rec.fitment_verified_count, rec.fitment_pending_count, rec.fitment_universal_count, rec.fitment_incompatible_count = totals.get(rec.id, [0, 0, 0, 0])

    def action_fitment_finder(self):
        self.ensure_one()
        self.check_access('read')
        self.env['gt.fitment.finder.wizard'].check_access('create')
        return {'type':'ir.actions.act_window', 'res_model':'gt.fitment.finder.wizard', 'view_mode':'form',
                'context':{'default_search_term':self.default_code or self.name, 'default_company_id':self.env.company.id}}
    @api.depends_context('uid', 'company')
    @api.depends('fitment_profile_ids.active', 'fitment_profile_ids.mapping_ids.active', 'fitment_profile_ids.mapping_ids.verification_state', 'fitment_profile_ids.reference_ids.active')
    def _compute_fitment_counts(self):
        for model, field in [('gt.fitment.part.profile', 'fitment_profile_count'), ('gt.fitment.mapping', 'fitment_mapping_count'), ('gt.fitment.reference', 'fitment_reference_count')]:
            counts = dict(self.env[model]._read_group([('product_id', 'in', self.ids), ('company_id', '=', self.env.company.id)], ['product_id'], ['__count']))
            for rec in self:
                rec[field] = counts.get(rec, 0)
    def action_fitment_profiles(self):
        self.ensure_one()
        self.env['gt.fitment.part.profile'].check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Company Fitment Profiles'), 'res_model': 'gt.fitment.part.profile', 'view_mode': 'list,form', 'domain': [('product_id', '=', self.id), ('company_id', '=', self.env.company.id)], 'context': {'default_product_id': self.id, 'default_company_id': self.env.company.id}}
    def write(self, vals):
        if {'fitment_search_sku', 'fitment_search_barcode'} & vals.keys():
            raise ValidationError(_('Normalized search keys cannot be assigned directly.'))
        if 'company_id' in vals and vals['company_id']:
            self.check_access('write')
            for template_id in sorted(self.product_tmpl_id.ids):
                self.env.cr.execute('UPDATE product_template SET write_date=write_date WHERE id=%s', [template_id])
            # Never sudo for summaries. For invariant enforcement, SQL checks all
            # company profiles without revealing private record identifiers.
            self.env['gt.fitment.part.profile'].flush_model(['product_id', 'company_id'])
            self.env.cr.execute('SELECT 1 FROM gt_fitment_part_profile WHERE product_id = ANY(%s) AND company_id != %s LIMIT 1', [self.ids, vals['company_id']])
            if self.env.cr.fetchone():
                raise ValidationError(_('Company change would invalidate existing fitment profiles.'))
        return super().write(vals)
