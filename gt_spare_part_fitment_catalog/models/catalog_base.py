from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError, UserError

PREFIX = 'gt_spare_part_fitment_catalog.'
def normalize(value):
    return (value or '').strip().casefold()

class CatalogBase(models.AbstractModel):
    _name = 'gt.fitment.catalog.base'
    _description = 'Company isolated catalog foundation'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company, index=True, ondelete='restrict')
    active = fields.Boolean(default=True, index=True)

    def _authorize_company(self, company_ids):
        # env.companies validates allowed_company_ids against actual user membership.
        allowed = set(self.env.companies.ids) & set(self.env.user.company_ids.ids)
        if not self.env.su and not set(company_ids) <= allowed:
            raise AccessError(_('Choose an authorized operating company.'))

    def _serialize(self, company_ids):
        self._authorize_company(company_ids)
        # A real row UPDATE is essential under Odoo REPEATABLE READ: concurrent
        # stale snapshots fail with SerializationFailure and must retry.
        # Advisory locks alone would leave stale snapshots able to miss overlaps.
        for company_id in sorted(set(company_ids)):
            self.env.cr.execute('UPDATE res_company SET write_date = write_date WHERE id = %s', [company_id])

    def _validate_input(self, vals):
        for name in ('year_from', 'year_to'):
            if name in self._fields and name in vals:
                value = vals[name]
                if isinstance(value, bool) or not isinstance(value, (int, str)) or (isinstance(value, str) and not value.strip().isdigit()):
                    raise ValidationError(_('Manufacturing years must be whole integer values.'))
        derived = {'normalized_code', 'canonical_key', 'normalized_reference', 'normalized_manufacturer', 'product_tmpl_id'}
        if self._name in ('gt.fitment.mapping', 'gt.fitment.reference'):
            derived.add('product_id')
        if self._name == 'gt.fitment.vehicle.config':
            derived.update(('make_id', 'vehicle_type_id'))
        if derived & vals.keys():
            raise ValidationError(_('Derived catalog identities cannot be assigned directly.'))

    @api.model
    def default_get(self, names):
        # Odoo converts integer defaults before returning them. Inspect raw
        # context/user defaults first so a fractional year cannot be truncated.
        stored_defaults = self.env['ir.default']._get_model_defaults(self._name)
        raw_defaults = {}
        for name in names:
            key = 'default_' + name
            if key in self.env.context:
                raw_defaults[name] = self.env.context[key]
            elif name in stored_defaults:
                raw_defaults[name] = stored_defaults[name]
        self._validate_input(raw_defaults)
        return super().default_get(names)

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access('create')
        # Validate effective ORM defaults too: RPC/import callers control
        # default_* context values, not just the explicit values dictionary.
        vals_list = [self._add_missing_default_values(dict(vals)) for vals in vals_list]
        for vals in vals_list:
            self._validate_input(vals)
            if not vals.get('active', True) and not self.env.su and not self.env.user.has_group(PREFIX + 'group_manager'):
                raise AccessError(_('Only a fitment manager can create archived catalog records.'))
        self._serialize([v.get('company_id') or self.env.company.id for v in vals_list])
        for vals in vals_list:
            for key in ('name', 'code'):
                if key in self._fields and key in vals:
                    vals[key] = (vals[key] or '').strip()
        return super().create(vals_list)

    def write(self, vals):
        self.check_access('write')
        self._validate_input(vals)
        self._serialize(self.company_id.ids + ([vals['company_id']] if vals.get('company_id') else []))
        if 'company_id' in vals and any(r.company_id.id != vals['company_id'] for r in self):
            raise ValidationError(_('Catalog company cannot be changed; create a new record.'))
        if 'active' in vals and any(rec.active != bool(vals['active']) for rec in self) and not self.env.su and not self.env.user.has_group(PREFIX + 'group_manager'):
            raise AccessError(_('Only a fitment manager can archive or restore catalog records.'))
        vals = dict(vals)
        for key in ('name', 'code'):
            if key in vals:
                vals[key] = (vals[key] or '').strip()
        result = super().write(vals)
        if self._name in ('gt.fitment.mapping', 'gt.fitment.part.profile', 'gt.fitment.vehicle.config', 'gt.fitment.vehicle.model', 'gt.fitment.vehicle.make', 'gt.fitment.vehicle.type'):
            self._invalidate_sales_context(self.company_id.ids, 'Relevant catalog configuration changed.')
        if 'active' in vals and not vals['active']:
            for model, field in self._child_links():
                if self.env[model].with_context(active_test=False).search_count([(field, 'in', self.ids), ('active', '=', True)]):
                    raise ValidationError(_('Archive active dependent catalog records first.'))
        return result

    def _invalidate_sales_context(self, companies, reason):
        if 'gt.fitment.exception' not in self.env:
            return
        domain = [('company_id', 'in', companies), ('state', 'in', ['requested', 'approved'])]
        if self and self._name in ('gt.fitment.mapping', 'gt.fitment.part.profile'):
            domain.append(('product_id', 'in', self.product_id.ids))
        elif self._name == 'gt.fitment.vehicle.config':
            domain.append(('vehicle_config_id', 'in', self.ids))
        elif self._name.startswith('gt.fitment.vehicle.'):
            field = {'gt.fitment.vehicle.type': 'vehicle_type_id', 'gt.fitment.vehicle.make': 'make_id', 'gt.fitment.vehicle.model': 'model_id'}[self._name]
            domain.append(('vehicle_config_id.' + field, 'in', self.ids))
        for exception in self.env['gt.fitment.exception'].sudo().search(domain):
            exception._save({'state': 'invalidated', 'invalidated_at': fields.Datetime.now(), 'invalidation_reason': reason})
            exception.activity_ids.unlink()

    def _child_links(self):
        return []

    @api.constrains('company_id', 'active')
    def _validate_company(self):
        self._authorize_company(self.company_id.ids)

    @api.ondelete(at_uninstall=False)
    def _preserve_history(self):
        raise UserError(_('Catalog history is preserved. Archive records instead of deleting them.'))

class CodedMaster(models.AbstractModel):
    _name = 'gt.fitment.coded.master'
    _inherit = 'gt.fitment.catalog.base'
    _description = 'Normalized catalog identity'
    _order = 'name, id'
    name = fields.Char(required=True, index=True)
    code = fields.Char(required=True)
    normalized_code = fields.Char(compute='_compute_code', store=True, index=True)
    description = fields.Text()

    @api.depends('code')
    def _compute_code(self):
        for rec in self:
            rec.normalized_code = normalize(rec.code)

    @api.constrains('name', 'code')
    def _nonblank(self):
        for rec in self:
            if not normalize(rec.name) or not normalize(rec.code):
                raise ValidationError(_('Name and code cannot be blank.'))

    def _validate_parents(self, names):
        for rec in self:
            for name in names:
                parent = rec[name]
                if parent and (parent.company_id != rec.company_id or (rec.active and not parent.active)):
                    raise ValidationError(_('Parents must belong to the same company and be active for active children.'))
