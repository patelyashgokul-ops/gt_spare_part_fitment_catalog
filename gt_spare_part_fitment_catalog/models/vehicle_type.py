from odoo import fields, models
class VehicleType(models.Model):
    _name = 'gt.fitment.vehicle.type'
    _inherit = 'gt.fitment.coded.master'
    _description = 'Vehicle Type'
    sequence = fields.Integer(default=10)
    _code_unique = models.Constraint('UNIQUE(company_id, normalized_code)', 'Code must be unique in this company, including archived records.')
    def _child_links(self):
        return [('gt.fitment.vehicle.model', 'vehicle_type_id'), ('gt.fitment.mapping', 'vehicle_type_id')]
