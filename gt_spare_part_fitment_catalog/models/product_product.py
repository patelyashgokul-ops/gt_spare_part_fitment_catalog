from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from .catalog_base import PREFIX
class ProductProduct(models.Model):
    _inherit = 'product.product'
    fitment_profile_ids = fields.One2many('gt.fitment.part.profile', 'product_id', groups=PREFIX+'group_user')
    fitment_profile_count = fields.Integer(compute='_compute_fitment_counts', compute_sudo=False, groups=PREFIX+'group_user')
    fitment_mapping_count = fields.Integer(compute='_compute_fitment_counts', compute_sudo=False, groups=PREFIX+'group_user')
    fitment_reference_count = fields.Integer(compute='_compute_fitment_counts', compute_sudo=False, groups=PREFIX+'group_user')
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
