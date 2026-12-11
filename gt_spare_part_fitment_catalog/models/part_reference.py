from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from .catalog_base import normalize
class PartReference(models.Model):
    _name = 'gt.fitment.reference'
    _inherit = 'gt.fitment.catalog.base'
    _description = 'Part Reference (Not Fitment Evidence)'
    _rec_name = 'reference_number'
    profile_id = fields.Many2one('gt.fitment.part.profile', required=True, check_company=True, index=True, ondelete='restrict', domain="[('company_id', '=', company_id), ('active', '=', True)]")
    product_id = fields.Many2one(related='profile_id.product_id')
    reference_type = fields.Selection([('oem', 'OEM'), ('mpn', 'MPN'), ('aftermarket', 'Aftermarket'), ('cross', 'Cross-reference')], required=True, default='oem')
    reference_number = fields.Char(required=True)
    normalized_reference = fields.Char(compute='_normalize', store=True, index='trigram')
    manufacturer_name = fields.Char()
    normalized_manufacturer = fields.Char(compute='_normalize', store=True)
    source_reference = fields.Char()
    notes = fields.Text(help='A reference match never proves vehicle compatibility.')
    _identity_unique = models.Constraint('UNIQUE(profile_id, reference_type, normalized_reference, normalized_manufacturer)', 'Duplicate reference identity in this profile.')
    _exact_lookup = models.Index('(company_id, normalized_reference) WHERE active')
    @api.depends('reference_number', 'manufacturer_name')
    def _normalize(self):
        for rec in self:
            rec.normalized_reference = normalize(rec.reference_number)
            rec.normalized_manufacturer = normalize(rec.manufacturer_name)
    @api.constrains('reference_number', 'profile_id', 'company_id', 'active')
    def _integrity(self):
        for rec in self:
            if not normalize(rec.reference_number):
                raise ValidationError(_('Reference number cannot be blank.'))
            if rec.profile_id.company_id != rec.company_id or (rec.active and not rec.profile_id.active):
                raise ValidationError(_('Reference requires an active profile in the same company.'))
