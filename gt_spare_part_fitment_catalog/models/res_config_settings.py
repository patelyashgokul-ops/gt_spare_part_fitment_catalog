from odoo import fields, models
from .catalog_base import PREFIX
class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'
    fitment_validation_enabled = fields.Boolean(related='company_id.fitment_validation_enabled', readonly=False, groups=PREFIX+'group_manager')
    fitment_unknown_policy = fields.Selection(related='company_id.fitment_unknown_policy', readonly=False, groups=PREFIX+'group_manager')
    fitment_require_evidence = fields.Boolean(related='company_id.fitment_require_evidence', readonly=False, groups=PREFIX+'group_manager')
