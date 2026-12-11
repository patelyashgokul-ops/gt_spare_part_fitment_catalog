from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain
from .website_fitment import positive_int


class Garage(models.Model):
    _name = 'gt.fitment.garage'
    _description = 'Individual Customer Garage'
    _order = 'is_default desc, id desc'

    name = fields.Char(compute='_compute_name')
    company_id = fields.Many2one('res.company', required=True, index=True)
    website_id = fields.Many2one('website', required=True, index=True, ondelete='restrict')
    user_id = fields.Many2one('res.users', required=True, index=True, ondelete='restrict')
    partner_id = fields.Many2one(related='user_id.partner_id')
    vehicle_config_id = fields.Many2one('gt.fitment.vehicle.config', required=True, ondelete='restrict')
    manufacturing_year = fields.Integer(required=True)
    nickname = fields.Char(size=120)
    notes = fields.Text()
    active = fields.Boolean(default=True)
    is_default = fields.Boolean(default=False)
    available = fields.Boolean(compute='_compute_name')

    _active_identity = models.UniqueIndex('(user_id, website_id, vehicle_config_id, manufacturing_year) WHERE active')
    _default_identity = models.UniqueIndex('(user_id, website_id) WHERE active AND is_default')

    def _request_website(self):
        from odoo.http import request
        if not self.env.su and request:
            if request.is_frontend:
                return request.env.website
            if not self.env.user._is_internal():
                raise AccessError(_('Use My Garage on the website to manage your vehicles.'))
        return self.env['website']

    def check_access(self, operation):
        result = super().check_access(operation)
        website = self._request_website()
        if website and any(r.website_id != website or r.company_id != website.company_id for r in self.sudo()):
            raise AccessError(_('Garage vehicle unavailable.'))
        return result

    def _search(self, domain, *args, **kwargs):
        website = self._request_website()
        if website:
            domain = Domain(domain) & Domain('website_id', '=', website.id) & Domain('company_id', '=', website.company_id.id)
        return super()._search(domain, *args, **kwargs)

    def _read_format(self, fnames, load='_classic_read'):
        # Odoo can satisfy read() from cache without invoking fetch access checks.
        # Recheck the trusted website even for an already-cached own record.
        self.check_access('read')
        return super()._read_format(fnames, load=load)

    @api.depends('vehicle_config_id', 'vehicle_config_id.active', 'vehicle_config_id.year_from',
                 'vehicle_config_id.year_to', 'vehicle_config_id.model_id.active',
                 'vehicle_config_id.make_id.active', 'vehicle_config_id.vehicle_type_id.active',
                 'manufacturing_year', 'nickname', 'website_id')
    def _compute_name(self):
        for rec in self:
            try:
                service = rec.website_id._fitment_service()
                selection = service._selection(rec.vehicle_config_id.id, rec.manufacturing_year)
                summary = service._summary(selection)
                rec.available = True
            except (ValidationError, AccessError):
                summary = _('Vehicle unavailable — choose a valid configuration')
                rec.available = False
            rec.name = rec.nickname or summary

    def _lock_owner(self):
        # A common row serializes inserts and default switches, including empty garages.
        self.env.cr.execute('UPDATE res_users SET write_date=write_date WHERE id=%s', [self.env.uid])

    def _duplicate(self, website_id, config_id, year, exclude=None):
        if self.search_count([('user_id', '=', self.env.uid), ('website_id', '=', website_id),
                ('vehicle_config_id', '=', config_id), ('manufacturing_year', '=', year),
                ('id', 'not in', exclude or [])]):
            raise ValidationError(_('This vehicle is already saved in your garage.'))

    def _owner(self):
        self.check_access('write')
        if any(r.user_id != self.env.user for r in self):
            raise AccessError(_('Garage vehicle unavailable.'))

    def _validate_values(self, vals):
        vals = dict(vals)
        for key in ('nickname', 'notes'):
            if key in vals:
                if vals[key] and (not isinstance(vals[key], str) or len(vals[key]) > (120 if key == 'nickname' else 2000)):
                    raise ValidationError(_('Vehicle text is too long.'))
                vals[key] = (vals[key] or '').strip()
        if 'manufacturing_year' in vals:
            vals['manufacturing_year'] = positive_int(vals['manufacturing_year'])
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.user._is_public():
            raise AccessError(_('Sign in to save a vehicle.'))
        self._lock_owner()
        clean = []
        for values in vals_list:
            vals = self._validate_values(self._add_missing_default_values(dict(values)))
            if vals.get('user_id', self.env.uid) != self.env.uid:
                raise AccessError(_('Garage ownership cannot be assigned.'))
            website = self.env['website'].browse(positive_int(vals.get('website_id'))).exists()
            current_website = self._request_website()
            if current_website and website != current_website:
                raise AccessError(_('Garage vehicle unavailable.'))
            if not website or not website.fitment_enable_my_garage:
                raise ValidationError(_('Garage unavailable.'))
            if vals.get('company_id', website.company_id.id) != website.company_id.id:
                raise AccessError(_('Garage website company does not match.'))
            vals.update(user_id=self.env.uid, company_id=website.company_id.id)
            website._fitment_service()._selection(vals.get('vehicle_config_id'), vals.get('manufacturing_year'))
            if vals.get('active', True):
                self._duplicate(website.id, vals.get('vehicle_config_id'), vals.get('manufacturing_year'))
            if vals.get('is_default'):
                if not vals.get('active', True):
                    raise ValidationError(_('Restore this vehicle before making it default.'))
                previous = self.search([('user_id', '=', self.env.uid), ('website_id', '=', website.id), ('is_default', '=', True)])
                previous.write({'is_default': False})
                previous.flush_recordset(['is_default'])
            clean.append(vals)
        return super().create(clean)

    def write(self, vals):
        self._owner()
        self._lock_owner()
        if {'user_id', 'partner_id', 'website_id', 'company_id'} & vals.keys():
            raise AccessError(_('Garage ownership and website cannot be changed.'))
        vals = self._validate_values(vals)
        for rec in self:
            if vals.get('active', rec.active):
                self._duplicate(rec.website_id.id, vals.get('vehicle_config_id', rec.vehicle_config_id.id), vals.get('manufacturing_year', rec.manufacturing_year), rec.ids)
            if {'vehicle_config_id', 'manufacturing_year'} & vals.keys() or vals.get('active'):
                rec.website_id._fitment_service()._selection(vals.get('vehicle_config_id', rec.vehicle_config_id.id), vals.get('manufacturing_year', rec.manufacturing_year))
            if vals.get('is_default'):
                if not vals.get('active', rec.active):
                    raise ValidationError(_('Restore this vehicle before making it default.'))
                previous = self.search([('id', '!=', rec.id), ('user_id', '=', self.env.uid), ('website_id', '=', rec.website_id.id), ('is_default', '=', True)])
                previous.write({'is_default': False})
                previous.flush_recordset(['is_default'])
        if vals.get('active') is False:
            vals['is_default'] = False
        return super().write(vals)

    def unlink(self):
        raise AccessError(_('Archive saved vehicles instead of deleting them.'))
