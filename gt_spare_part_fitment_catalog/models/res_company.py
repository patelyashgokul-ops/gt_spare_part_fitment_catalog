from odoo import fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .catalog_base import PREFIX
CONFIG_FIELDS = {'fitment_validation_enabled', 'fitment_unknown_policy', 'fitment_require_evidence'}
class ResCompany(models.Model):
    _inherit = 'res.company'
    fitment_validation_enabled = fields.Boolean(default=False, groups=PREFIX+'group_manager', help='Reserved for Phase 3; no order validation is active yet.')
    fitment_unknown_policy = fields.Selection([('block', 'Block confirmation'), ('exception', 'Require manager-approved exception')], default='block', required=True, groups=PREFIX+'group_manager')
    fitment_require_evidence = fields.Boolean(default=True, groups=PREFIX+'group_manager', help='Reserved for the Phase 2 verification workflow.')
    def write(self, vals):
        if CONFIG_FIELDS & vals.keys() and not self.env.su:
            if not self.env.user.has_group(PREFIX+'group_manager') or not set(self.ids) <= set(self.env.companies.ids):
                raise AccessError(_('Fitment management rights and company membership are required.'))
        return super().write(vals)
