from odoo import fields, models
class VehicleMake(models.Model):
    _name = 'gt.fitment.vehicle.make'
    _inherit = 'gt.fitment.coded.master'
    _description = 'Vehicle Make'
    sequence = fields.Integer(default=10)
    _code_unique = models.Constraint('UNIQUE(company_id, normalized_code)', 'Code must be unique in this company, including archived records.')
    def _child_links(self):
        return [('gt.fitment.vehicle.model', 'make_id')]
