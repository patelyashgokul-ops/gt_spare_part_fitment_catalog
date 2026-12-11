from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, AccessError
class FitmentMapping(models.Model):
    _name = 'gt.fitment.mapping'
    _inherit = 'gt.fitment.catalog.base'
    _description = 'Draft Fitment Evidence'
    _rec_name = 'profile_id'
    profile_id = fields.Many2one('gt.fitment.part.profile', required=True, check_company=True, index=True, ondelete='restrict', domain="[('company_id', '=', company_id), ('active', '=', True)]")
    product_id = fields.Many2one(related='profile_id.product_id')
    vehicle_config_id = fields.Many2one('gt.fitment.vehicle.config', check_company=True, index=True, ondelete='restrict', domain="[('company_id', '=', company_id), ('active', '=', True)]")
    vehicle_type_id = fields.Many2one('gt.fitment.vehicle.type', required=True, check_company=True, index=True, ondelete='restrict', domain="[('company_id', '=', company_id), ('active', '=', True)]")
    scope_type = fields.Selection([('exact', 'Exact vehicle configuration'), ('universal', 'Explicit vehicle type scope')], default='exact', required=True)
    year_from = fields.Integer(required=True)
    year_to = fields.Integer(required=True)
    applicability = fields.Selection([('compatible', 'Compatible'), ('incompatible', 'Incompatible')], default='compatible', required=True)
    verification_state = fields.Selection([('draft', 'Draft'), ('verified', 'Verified'), ('rejected', 'Rejected')], default='draft', required=True, readonly=True, copy=False, index=True)
    source_type = fields.Selection([('manufacturer', 'Manufacturer document'), ('supplier', 'Supplier document'), ('inspection', 'Physical inspection'), ('other', 'Other')], required=True)
    source_reference = fields.Char(help='Evidence required before future verification can be implemented.')
    source_date = fields.Date()
    notes = fields.Text()
    _years = models.Constraint('CHECK(year_from >= 1886 AND year_to <= 2100 AND year_from <= year_to)', 'Invalid inclusive mapping years.')
    _exact_unique = models.UniqueIndex("(profile_id, vehicle_config_id, year_from, year_to, applicability) WHERE scope_type = 'exact'", 'Duplicate exact mapping, including archived evidence.')
    _universal_unique = models.UniqueIndex("(profile_id, vehicle_type_id, year_from, year_to, applicability) WHERE scope_type = 'universal'", 'Duplicate universal vehicle-type mapping, including archived evidence.')
    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [self._add_missing_default_values(dict(vals)) for vals in vals_list]
        if any(v.get('verification_state', 'draft') != 'draft' for v in vals_list):
            raise AccessError(_('Verification transitions are disabled until Phase 2.'))
        return super().create(vals_list)
    def write(self, vals):
        if 'verification_state' in vals or any(r.verification_state != 'draft' for r in self):
            raise AccessError(_('Verification transitions and historical edits are disabled in Phase 1.'))
        return super().write(vals)
    @api.onchange('vehicle_config_id')
    def _onchange_vehicle(self):
        if self.vehicle_config_id:
            self.vehicle_type_id = self.vehicle_config_id.vehicle_type_id
            self.year_from = self.vehicle_config_id.year_from
            self.year_to = self.vehicle_config_id.year_to
    @api.constrains('profile_id', 'vehicle_config_id', 'vehicle_type_id', 'company_id', 'active', 'scope_type', 'year_from', 'year_to')
    def _integrity(self):
        for rec in self:
            for parent in (rec.profile_id, rec.vehicle_config_id, rec.vehicle_type_id):
                if parent and (parent.company_id != rec.company_id or (rec.active and not parent.active)):
                    raise ValidationError(_('Mapping parents must be active and belong to the same company.'))
            if rec.scope_type == 'exact':
                vehicle = rec.vehicle_config_id
                if not vehicle or rec.vehicle_type_id != vehicle.vehicle_type_id or rec.year_from < vehicle.year_from or rec.year_to > vehicle.year_to:
                    raise ValidationError(_('Exact mappings require the matching vehicle type and years within its configuration.'))
            elif rec.vehicle_config_id or rec.applicability != 'compatible':
                raise ValidationError(_('Universal scope requires a vehicle type, no exact configuration, and compatible applicability.'))
