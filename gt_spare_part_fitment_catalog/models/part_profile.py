from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
class PartProfile(models.Model):
    _name = 'gt.fitment.part.profile'
    _inherit = 'gt.fitment.catalog.base'
    _description = 'Company Product Variant Fitment Profile'
    _rec_name = 'product_id'
    product_id = fields.Many2one('product.product', required=True, index=True, check_company=True, ondelete='restrict')
    product_tmpl_id = fields.Many2one(related='product_id.product_tmpl_id')
    fitment_required = fields.Boolean(default=False, help='Whether vehicle validation is required. Known negative evidence always remains incompatible. Sales enforcement is deferred to Phase 3.')
    catalog_notes = fields.Text()
    mapping_ids = fields.One2many('gt.fitment.mapping', 'profile_id')
    reference_ids = fields.One2many('gt.fitment.reference', 'profile_id')
    _profile_unique = models.Constraint('UNIQUE(product_id, company_id)', 'A variant can have only one profile per company, including archived profiles.')
    @api.model_create_multi
    def create(self, vals_list):
        self.check_access('create')
        vals_list = [self._add_missing_default_values(dict(vals)) for vals in vals_list]
        products = self.env['product.product'].browse([v.get('product_id') for v in vals_list if v.get('product_id')])
        products.check_access('read')
        self._serialize([v.get('company_id') or self.env.company.id for v in vals_list])
        for template_id in sorted(products.product_tmpl_id.ids):
            self.env.cr.execute('UPDATE product_template SET write_date=write_date WHERE id=%s', [template_id])
        products.invalidate_recordset(['company_id'])
        products.product_tmpl_id.invalidate_recordset(['company_id'])
        return super().create(vals_list)
    @api.constrains('product_id', 'company_id')
    def _product_company(self):
        for rec in self:
            if rec.product_id.company_id and rec.product_id.company_id != rec.company_id:
                raise ValidationError(_('Product must be shared or owned by the profile company.'))
    def write(self, vals):
        if 'product_id' in vals and any(r.product_id.id != vals['product_id'] for r in self):
            raise ValidationError(_('Profile product identity cannot be changed.'))
        return super().write(vals)
    def _child_links(self):
        return [('gt.fitment.mapping', 'profile_id'), ('gt.fitment.reference', 'profile_id')]
