from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, AccessError
class FitmentMapping(models.Model):
    _name = 'gt.fitment.mapping'
    _inherit = ['gt.fitment.catalog.base', 'mail.thread', 'mail.activity.mixin']
    _description = 'Fitment Applicability Evidence'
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
    source_type = fields.Selection([('manufacturer', 'Manufacturer document'), ('supplier', 'Supplier document'), ('technical', 'Technical document'), ('database', 'Authorized compatibility database'), ('inspection', 'Documented physical test'), ('other', 'Other documented source')], required=True)
    source_reference = fields.Char(help='A documented source supporting the entire declared scope. A part number alone is insufficient.')
    source_date = fields.Date()
    notes = fields.Text()
    _years = models.Constraint('CHECK(year_from >= 1886 AND year_to <= 2100 AND year_from <= year_to)', 'Invalid inclusive mapping years.')
    _verified_lookup = models.Index("(company_id, vehicle_type_id, vehicle_config_id, year_from, year_to, profile_id) WHERE active AND verification_state = 'verified'")
    _exact_unique = models.UniqueIndex("(profile_id, vehicle_config_id, year_from, year_to, applicability) WHERE scope_type = 'exact' AND revision_of_id IS NULL", 'Duplicate exact mapping, including archived evidence.')
    _universal_unique = models.UniqueIndex("(profile_id, vehicle_type_id, year_from, year_to, applicability) WHERE scope_type = 'universal' AND revision_of_id IS NULL", 'Duplicate universal mapping, including archived evidence.')
    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [self._add_missing_default_values(dict(vals)) for vals in vals_list]
        if any(v.get('verification_state', 'draft') != 'draft' for v in vals_list):
            raise AccessError(_('Use authorized verification actions.'))
        if any(any(v.get(k) for k in self._metadata_fields() - {'revision_number'}) or v.get('revision_number', 1) != 1 for v in vals_list):
            raise AccessError(_('Revision and verification metadata are managed by workflow actions.'))
        records = super().create(vals_list)
        records._history('draft_created')
        return records
    def write(self, vals):
        if self._metadata_fields() & vals.keys() or 'verification_state' in vals:
            raise AccessError(_('Use authorized workflow actions.'))
        if vals.keys() == {'retirement_reason'}:
            self._manager()
            return super().write(vals)
        if any(r.verification_state != 'draft' for r in self):
            raise AccessError(_('Historical mappings cannot be overwritten. Create a revision.'))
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
            elif rec.vehicle_config_id:
                raise ValidationError(_('Universal scope requires a vehicle type and no exact configuration.'))
