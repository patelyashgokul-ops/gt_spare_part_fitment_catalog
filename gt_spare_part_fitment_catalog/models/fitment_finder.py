from odoo import api, fields, models, Command, _
from odoo.exceptions import AccessError, ValidationError


class FitmentFinder(models.TransientModel):
    _name = 'gt.fitment.finder.wizard'
    _description = 'Internal Parts Finder'
    company_id = fields.Many2one('res.company', required=True, default=lambda s:s.env.company)
    vehicle_type_id = fields.Many2one('gt.fitment.vehicle.type', domain="[('company_id', '=', company_id), ('active', '=', True)]")
    make_id = fields.Many2one('gt.fitment.vehicle.make', domain="[('company_id', '=', company_id), ('active', '=', True)]")
    model_id = fields.Many2one('gt.fitment.vehicle.model', domain="[('company_id', '=', company_id), ('make_id', '=', make_id), ('vehicle_type_id', '=', vehicle_type_id), ('active', '=', True)]")
    manufacturing_year = fields.Integer()
    vehicle_config_id = fields.Many2one('gt.fitment.vehicle.config', domain="[('company_id', '=', company_id), ('model_id', '=', model_id), ('active', '=', True), ('year_from', '<=', manufacturing_year), ('year_to', '>=', manufacturing_year)]")
    engine_code = fields.Char(related='vehicle_config_id.engine_code')
    generation = fields.Char(related='vehicle_config_id.generation')
    fuel_type = fields.Char(related='vehicle_config_id.fuel_type')
    transmission = fields.Char(related='vehicle_config_id.transmission')
    market_code = fields.Char(related='vehicle_config_id.market_code')
    search_term = fields.Char()
    partial_search = fields.Boolean()
    product_category_id = fields.Many2one('product.category')
    result_filter = fields.Selection([('compatible', 'Verified Compatible'), ('incompatible', 'Incompatible'), ('unknown', 'Unknown'), ('all', 'All Matching Parts')], default='compatible', required=True)
    limit = fields.Integer(default=50)
    offset = fields.Integer(default=0)
    result_line_ids = fields.One2many('gt.fitment.finder.result', 'wizard_id', readonly=True)
    result_count = fields.Integer(compute='_count_results')
    search_performed = fields.Boolean(readonly=True)
    message = fields.Char(readonly=True)

    @api.depends('result_line_ids')
    def _count_results(self):
        for rec in self:
            rec.result_count = len(rec.result_line_ids)

    def _owner(self):
        self.check_access('read')
        if not self.env.su and any(r.create_uid != self.env.user for r in self):
            raise AccessError(_('Finder searches are private to their creator.'))

    @api.onchange('company_id', 'vehicle_type_id')
    def _onchange_type(self):
        self.make_id = self.model_id = self.vehicle_config_id = False

    @api.onchange('make_id')
    def _onchange_make(self):
        self.model_id = self.vehicle_config_id = False

    @api.onchange('model_id', 'manufacturing_year')
    def _onchange_model(self):
        self.vehicle_config_id = False

    def write(self, vals):
        self._owner()
        inputs = {'company_id', 'vehicle_type_id', 'make_id', 'model_id', 'manufacturing_year', 'vehicle_config_id', 'search_term', 'partial_search', 'product_category_id', 'result_filter', 'offset', 'limit'}
        if inputs & vals.keys():
            self.result_line_ids.unlink()
            vals = dict(vals, search_performed=False, message=False)
        return super().write(vals)

    def _selection(self):
        return {key: self[key].id if self._fields[key].type == 'many2one' else self[key]
                for key in ('company_id', 'vehicle_type_id', 'make_id', 'model_id', 'vehicle_config_id', 'manufacturing_year')}

    def action_search(self):
        self.ensure_one()
        self._owner()
        self.check_access('write')
        engine = self.env['gt.fitment.engine']
        selection = self._selection()
        engine._authorize(self.company_id.id)
        if not 1 <= self.limit <= 100 or self.offset < 0:
            raise ValidationError(_('Use a page size of 1–100 and a nonnegative offset.'))
        self.result_line_ids.unlink()
        selected = bool(self.vehicle_type_id or self.make_id or self.model_id or self.vehicle_config_id or self.manufacturing_year)
        reason = engine._resolve_selection(selection)[1] if selected else None
        if self.search_term:
            results = engine._search_references(self.search_term, self.company_id.id, self.partial_search, self.limit, self.offset, self.product_category_id.id)
            if selected:
                products = self.env['product.product'].browse([r['product_id'] for r in results])
                results = engine._evaluate_batch(products, selection)
                if self.result_filter != 'all':
                    results = [r for r in results if r['state'] == self.result_filter]
        elif selected and not reason:
            if self.result_filter == 'compatible':
                results = engine._find_compatible(selection, self.limit, self.offset, self.product_category_id.id)
            else:
                domain = [('company_id', '=', self.company_id.id), ('active', '=', True)]
                if self.product_category_id:
                    domain.append(('product_id.categ_id', 'child_of', self.product_category_id.id))
                profiles = self.env['gt.fitment.part.profile'].search(domain, order='product_id', limit=self.limit, offset=self.offset)
                results = engine._evaluate_batch(profiles.product_id, selection)
                if self.result_filter != 'all':
                    results = [r for r in results if r['state'] == self.result_filter]
        else:
            results = []
        for r in results:
            self.env['gt.fitment.finder.result'].create(dict(wizard_id=self.id, company_id=self.company_id.id,
                product_id=r['product_id'], compatibility_state=r['state'], reason_code=r['reason_code'],
                compatibility_message=r['message'], verified_mapping_count=len(r.get('mapping_ids', []))))
        super().write({'search_performed':True, 'message': reason or ('Reference discovery only; no compatibility established.' if not selected else 'Results are informational. Re-evaluate before any future order decision.')})
        return {'type':'ir.actions.act_window', 'res_model':self._name, 'res_id':self.id, 'view_mode':'form', 'target':'current'}

    def action_reset(self):
        self._owner()
        self.write(dict(vehicle_type_id=False, make_id=False, model_id=False, vehicle_config_id=False,
                        manufacturing_year=0, search_term=False, offset=0, result_filter='compatible'))
        return True


class FitmentFinderResult(models.TransientModel):
    _name = 'gt.fitment.finder.result'
    _description = 'Private Parts Finder Result'
    wizard_id = fields.Many2one('gt.fitment.finder.wizard', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', required=True)
    product_id = fields.Many2one('product.product', required=True)
    product_name = fields.Char(related='product_id.display_name', string='Product Name')
    default_code = fields.Char(related='product_id.default_code')
    compatibility_state = fields.Selection([('compatible','Compatible'),('incompatible','Incompatible'),('unknown','Unknown'),('not_required','Not Required')], required=True)
    reason_code = fields.Char()
    compatibility_message = fields.Char()
    verified_mapping_count = fields.Integer()
    matched_vehicle = fields.Many2one(related='wizard_id.vehicle_config_id')
    manufacturing_year = fields.Integer(related='wizard_id.manufacturing_year')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            wizard = self.env['gt.fitment.finder.wizard'].browse(vals.get('wizard_id'))
            wizard._owner()
            product = self.env['product.product'].browse(vals.get('product_id'))
            product.check_access('read')
            if wizard.company_id.id != vals.get('company_id') or (product.company_id and product.company_id != wizard.company_id):
                raise AccessError(_('Invalid result company.'))
        return super().create(vals_list)

    def write(self, vals):
        raise AccessError(_('Search again to refresh result lines.'))

    def _authorize(self):
        self.ensure_one()
        self.check_access('read')
        self.wizard_id._owner()
        self.product_id.check_access('read')

    def action_product(self):
        self._authorize()
        return {'type':'ir.actions.act_window', 'res_model':'product.product', 'res_id':self.product_id.id, 'view_mode':'form'}

    def action_fitments(self):
        self._authorize()
        self.env['gt.fitment.mapping'].check_access('read')
        return {'type':'ir.actions.act_window', 'res_model':'gt.fitment.mapping', 'view_mode':'list,form',
                'domain':[('product_id','=',self.product_id.id),('company_id','=',self.company_id.id)]}

    def action_references(self):
        self._authorize()
        self.env['gt.fitment.reference'].check_access('read')
        return {'type':'ir.actions.act_window', 'res_model':'gt.fitment.reference', 'view_mode':'list,form',
                'domain':[('product_id','=',self.product_id.id),('company_id','=',self.company_id.id)]}

    def action_evidence(self):
        self._authorize()
        engine = self.env['gt.fitment.engine']
        current = engine._evaluate(self.product_id, self.wizard_id._selection())
        mappings = self.env['gt.fitment.mapping'].browse(current['mapping_ids'])
        engine._evidence(mappings)
        return {'type':'ir.actions.act_window', 'res_model':'gt.fitment.mapping', 'view_mode':'list,form',
                'domain':[('id','in',mappings.ids)]}
