from odoo import api, models, _
from odoo.exceptions import AccessError
from .catalog_base import PREFIX


class FitmentAttachment(models.Model):
    _inherit = 'ir.attachment'

    def _check_fitment_evidence(self, vals=None):
        vals = vals or {}
        for rec in self:
            model = vals.get('res_model', rec.res_model)
            if rec.res_model == 'gt.fitment.mapping' or model == 'gt.fitment.mapping':
                if not self.env.su and not self.env.user.has_group(PREFIX+'group_editor'):
                    raise AccessError(_('Fitment evidence is restricted to catalog reviewers.'))
                if vals.get('public', rec.public) or vals.get('access_token', rec.access_token):
                    raise AccessError(_('Private fitment evidence cannot have public access or tokens.'))
                mapping = self.env['gt.fitment.mapping'].browse(vals.get('res_id', rec.res_id)).exists()
                mapping.check_access('read')
                if not mapping or mapping.company_id.id != vals.get('company_id', rec.company_id.id):
                    raise AccessError(_('Evidence must belong to its mapping company.'))

    def check_access(self, operation):
        result = super().check_access(operation)
        self._check_fitment_evidence()
        return result

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._check_fitment_evidence()
        return records

    def write(self, vals):
        self._check_fitment_evidence(vals)
        if any(r.res_model == 'gt.fitment.mapping' and self.env['gt.fitment.mapping'].browse(r.res_id).verification_state != 'draft' for r in self):
            raise AccessError(_('Historical fitment evidence cannot be altered or reassigned.'))
        return super().write(vals)

    def unlink(self):
        if any(r.res_model == 'gt.fitment.mapping' for r in self):
            raise AccessError(_('Fitment evidence is retained for audit.'))
        return super().unlink()
