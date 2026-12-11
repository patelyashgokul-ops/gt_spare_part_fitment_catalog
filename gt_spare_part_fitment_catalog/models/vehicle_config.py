import json
import hashlib
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from .catalog_base import normalize

QUALIFIERS = ('generation', 'engine_code', 'engine_description', 'fuel_type', 'body_type', 'transmission', 'market_code')
class VehicleConfig(models.Model):
    _name = 'gt.fitment.vehicle.config'
    _inherit = 'gt.fitment.coded.master'
    _description = 'Vehicle Configuration'
    model_id = fields.Many2one('gt.fitment.vehicle.model', required=True, check_company=True, index=True, ondelete='restrict', domain="[('company_id', '=', company_id), ('active', '=', True)]")
    make_id = fields.Many2one(related='model_id.make_id')
    vehicle_type_id = fields.Many2one(related='model_id.vehicle_type_id')
    generation = fields.Char(help='Empty means unknown, never all generations.')
    engine_code = fields.Char(help='Empty means unknown, never all engines.')
    engine_description = fields.Char()
    fuel_type = fields.Char()
    body_type = fields.Char()
    transmission = fields.Char()
    market_code = fields.Char()
    year_from = fields.Integer(required=True, help='Inclusive manufacturing year, 1886–2100.')
    year_to = fields.Integer(required=True, help='Inclusive manufacturing year, 1886–2100.')
    notes = fields.Text()
    canonical_key = fields.Char(compute='_canonical', store=True, index=True)
    _code_unique = models.Constraint('UNIQUE(company_id, normalized_code)', 'Configuration code must be unique per company.')
    _canonical_unique = models.Constraint('UNIQUE(company_id, model_id, canonical_key, year_from, year_to)', 'Duplicate canonical configuration.')
    _years = models.Constraint('CHECK(year_from >= 1886 AND year_to <= 2100 AND year_from <= year_to)', 'Manufacturing years must be ordered and between 1886 and 2100.')

    @api.depends(*QUALIFIERS)
    def _canonical(self):
        for rec in self:
            identity = json.dumps([normalize(rec[f]) for f in QUALIFIERS], ensure_ascii=True, separators=(',', ':'))
            rec.canonical_key = hashlib.sha256(identity.encode('utf-8')).hexdigest()

    @api.constrains('model_id', 'company_id', 'active', 'year_from', 'year_to', *QUALIFIERS)
    def _integrity(self):
        self._validate_parents(['model_id'])
        for rec in self:
            if self.with_context(active_test=False).search_count([
                ('id', '!=', rec.id), ('company_id', '=', rec.company_id.id),
                ('model_id', '=', rec.model_id.id), ('canonical_key', '=', rec.canonical_key),
                ('year_from', '<=', rec.year_to), ('year_to', '>=', rec.year_from)]):
                raise ValidationError(_('An identical configuration already covers part of this inclusive year range.'))

    def write(self, vals):
        protected = {'model_id', 'year_from', 'year_to', *QUALIFIERS}
        if protected & vals.keys() and self.env['gt.fitment.mapping'].with_context(active_test=False).search_count([('vehicle_config_id', 'in', self.ids)]):
            raise ValidationError(_('Referenced configuration identity and years cannot be changed.'))
        return super().write(vals)
    def _child_links(self):
        return [('gt.fitment.mapping', 'vehicle_config_id')]
