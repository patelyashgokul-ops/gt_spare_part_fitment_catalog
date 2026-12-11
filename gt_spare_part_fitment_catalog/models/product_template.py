from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from .catalog_base import PREFIX
class ProductTemplate(models.Model):
    _inherit = 'product.template'
    fitment_profile_count = fields.Integer(compute='_compute_fitment_summary', compute_sudo=False, groups=PREFIX+'group_user')
    @api.depends_context('uid', 'company')
    @api.depends('product_variant_ids.fitment_profile_ids.active')
    def _compute_fitment_summary(self):
        counts = dict(self.env['gt.fitment.part.profile']._read_group([('product_id.product_tmpl_id', 'in', self.ids), ('company_id', '=', self.env.company.id)], ['product_id'], ['__count']))
        totals = {}
        for product, count in counts.items():
            template = product.product_tmpl_id.id
            totals[template] = totals.get(template, 0) + count
        for rec in self:
            rec.fitment_profile_count = totals.get(rec.id, 0)
    def action_fitment_profiles(self):
        self.ensure_one()
        self.env['gt.fitment.part.profile'].check_access('read')
        return {'type': 'ir.actions.act_window', 'name': _('Variant Fitment Profiles'), 'res_model': 'gt.fitment.part.profile', 'view_mode': 'list,form', 'domain': [('product_id.product_tmpl_id', '=', self.id), ('company_id', '=', self.env.company.id)], 'context': {'default_company_id': self.env.company.id}}
    def write(self, vals):
        if vals.get('company_id'):
            self.check_access('write')
            for template_id in sorted(self.ids):
                self.env.cr.execute('UPDATE product_template SET write_date=write_date WHERE id=%s', [template_id])
            self.env['gt.fitment.part.profile'].flush_model(['product_id', 'company_id'])
            self.env.cr.execute('SELECT 1 FROM gt_fitment_part_profile f JOIN product_product p ON p.id=f.product_id WHERE p.product_tmpl_id = ANY(%s) AND f.company_id != %s LIMIT 1', [self.ids, vals['company_id']])
            if self.env.cr.fetchone():
                raise ValidationError(_('Company change would invalidate fitment profiles.'))
        return super().write(vals)
