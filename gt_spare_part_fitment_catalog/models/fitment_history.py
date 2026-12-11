from odoo import api, fields, models, _
from odoo.exceptions import AccessError


class FitmentHistory(models.Model):
    _name = 'gt.fitment.history'
    _description = 'Immutable Fitment History'
    _order = 'id desc'
    company_id = fields.Many2one('res.company', required=True, index=True)
    mapping_id = fields.Many2one('gt.fitment.mapping', required=True, ondelete='restrict', index=True)
    product_id = fields.Many2one('product.product', required=True, ondelete='restrict')
    event_type = fields.Char(required=True)
    revision_number = fields.Integer(required=True)
    performed_by_id = fields.Many2one('res.users', required=True)
    performed_at = fields.Datetime(required=True)
    reason = fields.Text()
    previous_snapshot = fields.Json()
    new_snapshot = fields.Json(required=True)

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(_('History is created only by fitment workflow operations.'))

    def write(self, vals):
        raise AccessError(_('Fitment history is immutable.'))

    def unlink(self):
        raise AccessError(_('Fitment history is immutable.'))

    @api.model
    def _append(self, vals):
        # Private method: no RPC exposure or context bypass. Values originate
        # exclusively from a checked mapping operation, preserving actual actor.
        return super(FitmentHistory, self.sudo()).create(vals)
