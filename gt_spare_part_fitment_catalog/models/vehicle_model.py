from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
class VehicleModel(models.Model):
    _name = 'gt.fitment.vehicle.model'
    _inherit = 'gt.fitment.coded.master'
    _description = 'Vehicle Model'
    make_id = fields.Many2one('gt.fitment.vehicle.make', required=True, check_company=True, ondelete='restrict', index=True, domain="[('company_id', '=', company_id), ('active', '=', True)]")
    vehicle_type_id = fields.Many2one('gt.fitment.vehicle.type', required=True, check_company=True, ondelete='restrict', index=True, domain="[('company_id', '=', company_id), ('active', '=', True)]")
    _code_unique = models.Constraint('UNIQUE(company_id, make_id, normalized_code)', 'Model code must be unique for this company and make.')
    @api.constrains('make_id', 'vehicle_type_id', 'company_id', 'active')
    def _parents(self):
        self._validate_parents(['make_id', 'vehicle_type_id'])
    def write(self, vals):
        if {'make_id', 'vehicle_type_id'} & vals.keys() and self.env['gt.fitment.vehicle.config'].with_context(active_test=False).search_count([('model_id', 'in', self.ids)]):
            raise ValidationError(_('Referenced model relationships cannot be changed.'))
        return super().write(vals)
    def _child_links(self):
        return [('gt.fitment.vehicle.config', 'model_id')]
