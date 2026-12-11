from odoo import api, models, _
from odoo.exceptions import AccessError
from .catalog_base import PREFIX


class FitmentActivity(models.Model):
    _inherit = 'mail.activity'

    @api.constrains('res_model_id', 'res_id', 'user_id')
    def _fitment_recipient(self):
        for rec in self.filtered(lambda r:r.res_model == 'gt.fitment.mapping'):
            mapping = self.env['gt.fitment.mapping'].browse(rec.res_id).exists()
            mapping.check_access('read')
            correction = mapping.verification_state == 'rejected' and rec.user_id.has_group(PREFIX+'group_editor')
            if not mapping or not rec.user_id.active or not (rec.user_id.has_group(PREFIX+'group_manager') or correction) or mapping.company_id not in rec.user_id.company_ids:
                raise AccessError(_('Fitment activities can only be assigned to managers authorized for the mapping company.'))
