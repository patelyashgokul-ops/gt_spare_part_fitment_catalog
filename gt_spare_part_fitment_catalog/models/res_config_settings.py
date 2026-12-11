from odoo import api, fields, models, _
from odoo.exceptions import AccessError
from .catalog_base import PREFIX
class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'
    fitment_validation_enabled = fields.Boolean(related='company_id.fitment_validation_enabled', readonly=False, groups=PREFIX+'group_manager')
    fitment_unknown_policy = fields.Selection(related='company_id.fitment_unknown_policy', readonly=False, groups=PREFIX+'group_manager')
    fitment_require_evidence = fields.Boolean(related='company_id.fitment_require_evidence', readonly=False, groups=PREFIX+'group_manager')


class FitmentSettings(models.TransientModel):
    _name = 'gt.fitment.settings'
    _description = 'Company Fitment Policy Settings'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, readonly=True)
    fitment_validation_enabled = fields.Boolean()
    fitment_unknown_policy = fields.Selection([('block', 'Block confirmation'), ('exception', 'Require manager-approved exception')], required=True, default='block')
    fitment_require_evidence = fields.Boolean(default=True)

    @api.model
    def default_get(self, names):
        values = super().default_get(names)
        company = self.env.company
        if not self.env.user.has_group(PREFIX+'group_manager'):
            raise AccessError(_('Fitment management rights are required.'))
        for name in ('fitment_validation_enabled', 'fitment_unknown_policy', 'fitment_require_evidence'):
            if name in names:
                values[name] = company[name]
        return values

    def action_save(self):
        self.ensure_one()
        self.check_access('write')
        if not self.env.user.has_group(PREFIX+'group_manager') or self.company_id not in self.env.companies or self.company_id not in self.env.user.company_ids:
            raise AccessError(_('Fitment management rights and company membership are required.'))
        # Narrow elevation: no generic company write access is granted to managers.
        self.company_id.sudo().write({name: self[name] for name in ('fitment_validation_enabled', 'fitment_unknown_policy', 'fitment_require_evidence')})
        return {'type': 'ir.actions.act_window_close'}
