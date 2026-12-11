from odoo import fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .catalog_base import PREFIX
CONFIG_FIELDS = {'fitment_validation_enabled', 'fitment_unknown_policy', 'fitment_require_evidence'}
class ResCompany(models.Model):
    _inherit = 'res.company'
    fitment_validation_enabled = fields.Boolean(default=True, groups=PREFIX+'group_manager', help='Enforce required fitment checks on sales. Verified incompatibility always blocks, even when general enforcement is disabled.')
    fitment_unknown_policy = fields.Selection([('block', 'Block confirmation'), ('exception', 'Require manager-approved exception')], default='block', required=True, groups=PREFIX+'group_manager')
    fitment_require_evidence = fields.Boolean(default=True, groups=PREFIX+'group_manager', help='Require a documented source reference or private attachment for mapping verification. If disabled, an explicit manager attestation is still required. This applies to future reviews and does not rewrite historical verification.')
    def write(self, vals):
        if CONFIG_FIELDS & vals.keys() and not self.env.su:
            if not self.env.user.has_group(PREFIX+'group_manager') or not set(self.ids) <= set(self.env.companies.ids):
                raise AccessError(_('Fitment management rights and company membership are required.'))
        if CONFIG_FIELDS & vals.keys():
            self.env['gt.fitment.part.profile']._serialize(self.ids)
        result = super().write(vals)
        if CONFIG_FIELDS & vals.keys():
            self.env['gt.fitment.part.profile']._invalidate_sales_context(self.ids, 'Company fitment policy changed.')
        return result
