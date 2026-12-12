"""Authoritative sale decisions, independent exceptions and immutable receipts."""
from contextvars import ContextVar
import uuid
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from .catalog_base import PREFIX
from .fitment_import import digest
from .vehicle_config import QUALIFIERS

# A Python capability scoped to this cursor and exact orders; RPC context cannot forge it.
_CONFIRMING = ContextVar('gt_fitment_confirmation', default=None)
_CANCELLING = ContextVar('gt_fitment_cancellation', default=None)
VEHICLE_FIELDS = {'fitment_vehicle_type_id', 'fitment_make_id', 'fitment_model_id',
                  'fitment_vehicle_config_id', 'fitment_manufacturing_year'}
ORDER_INPUTS = VEHICLE_FIELDS | {'partner_id', 'company_id'}
LINE_INPUTS = {'product_id', 'product_uom_qty', 'product_uom_id', 'order_id', 'display_type'}
ELIGIBLE = {'NO_VERIFIED_MAPPING', 'NO_FITMENT_PROFILE'}
STATES = [('compatible', 'Compatible'), ('incompatible', 'Incompatible'), ('unknown', 'Unknown'), ('not_required', 'Not Required')]


class SaleOrder(models.Model):
    _inherit = 'sale.order'
    fitment_vehicle_type_id = fields.Many2one('gt.fitment.vehicle.type', domain="[('company_id', '=', company_id), ('active', '=', True)]")
    fitment_make_id = fields.Many2one('gt.fitment.vehicle.make', domain="[('company_id', '=', company_id), ('active', '=', True)]")
    fitment_model_id = fields.Many2one('gt.fitment.vehicle.model', domain="[('company_id', '=', company_id), ('active', '=', True), ('vehicle_type_id', '=', fitment_vehicle_type_id), ('make_id', '=', fitment_make_id)]")
    fitment_vehicle_config_id = fields.Many2one('gt.fitment.vehicle.config', domain="[('company_id', '=', company_id), ('active', '=', True), ('model_id', '=', fitment_model_id), ('year_from', '<=', fitment_manufacturing_year), ('year_to', '>=', fitment_manufacturing_year)]")
    fitment_manufacturing_year = fields.Integer()
    fitment_engine = fields.Char(related='fitment_vehicle_config_id.engine_code')
    fitment_generation = fields.Char(related='fitment_vehicle_config_id.generation')
    fitment_market = fields.Char(related='fitment_vehicle_config_id.market_code')
    fitment_selection_state = fields.Char(compute='_compute_fitment_summary')
    fitment_summary_state = fields.Char(compute='_compute_fitment_summary')
    fitment_compatible_count = fields.Integer(compute='_compute_fitment_summary')
    fitment_incompatible_count = fields.Integer(compute='_compute_fitment_summary')
    fitment_unknown_count = fields.Integer(compute='_compute_fitment_summary')
    fitment_exception_count = fields.Integer(compute='_compute_fitment_summary')
    fitment_checked_at = fields.Datetime(readonly=True, copy=False)
    fitment_exception_ids = fields.One2many('gt.fitment.exception', 'order_id', copy=False)
    fitment_snapshot_ids = fields.One2many('gt.fitment.sale.snapshot', 'order_id', copy=False)

    def _fitment_input(self, values):
        if 'fitment_manufacturing_year' in values:
            value = values['fitment_manufacturing_year']
            if value not in (None, False, 0, '') and (isinstance(value, bool) or not isinstance(value, (int, str)) or isinstance(value, str) and not value.isdigit()):
                raise ValidationError(_('Manufacturing year must be a whole integer, without decimals.'))

    @api.model
    def default_get(self, names):
        self._fitment_input({name: self.env.context['default_' + name] for name in names if 'default_' + name in self.env.context})
        return super().default_get(names)

    def _fitment_lock(self):
        self.check_access('write')
        self.env['gt.fitment.part.profile']._serialize(self.company_id.ids)
        for order in self.sorted('id'):
            self.env.cr.execute('UPDATE sale_order SET write_date=write_date WHERE id=%s', [order.id])
        self.invalidate_recordset()
        self.order_line.invalidate_recordset()

    def _fitment_policy(self):
        self.ensure_one()
        self.env['gt.fitment.part.profile']._authorize_company(self.company_id.ids)
        # Read only protected configuration fields after checking company membership.
        company = self.company_id.sudo()
        return {'enabled': company.fitment_validation_enabled, 'unknown': company.fitment_unknown_policy,
                'evidence': company.fitment_require_evidence}

    def _fitment_selection(self):
        self.ensure_one()
        return dict(company_id=self.company_id.id, vehicle_type_id=self.fitment_vehicle_type_id.id,
                    make_id=self.fitment_make_id.id, model_id=self.fitment_model_id.id,
                    vehicle_config_id=self.fitment_vehicle_config_id.id, manufacturing_year=self.fitment_manufacturing_year)

    def _fitment_decisions(self):
        self.ensure_one()
        self.check_access('read')
        lines = self.order_line.filtered(lambda l: l.product_id and not l.display_type)
        if not lines:
            return {}
        engine = self.env['gt.fitment.engine']
        selection = self._fitment_selection()
        results = {r['product_id']: r for r in engine._evaluate_batch(lines.product_id, selection)}
        profiles = self.env['gt.fitment.part.profile'].with_context(active_test=False).search([
            ('company_id', '=', self.company_id.id), ('product_id', 'in', lines.product_id.ids)])
        by_product = {p.product_id.id: p for p in profiles}
        selected = any(selection[k] for k in selection if k != 'company_id')
        decisions = {}
        for line in lines:
            result = dict(results[line.product_id.id])
            profile = by_product.get(line.product_id.id)
            required = bool(profile and profile.fitment_required)
            # An unmanaged standard product is ordinary sales merchandise. The
            # engine's discovery unknown is not a requirement to manage all goods.
            if not required and (not selected or not profile) and not result['blocking_integrity_issue'] and result['state'] != 'incompatible':
                result.update(state='not_required', reason_code='FITMENT_NOT_REQUIRED', message='No fitment requirement applies.')
            if profile and not profile.active and required:
                result.update(state='unknown', reason_code='INACTIVE_PROFILE', message='Restore the required fitment profile before confirmation.')
            if not line.product_id.active:
                result.update(state='unknown', reason_code='INACTIVE_PRODUCT', message='The product is archived.')
            result.update(profile_id=profile.id if profile else False, fitment_required=required)
            decisions[line.id] = result
        return decisions

    @api.depends('order_line.fitment_status', 'fitment_vehicle_config_id', 'fitment_manufacturing_year', 'fitment_exception_ids.state')
    def _compute_fitment_summary(self):
        for order in self:
            statuses = order.order_line.mapped('fitment_status')
            order.fitment_compatible_count = statuses.count('compatible')
            order.fitment_incompatible_count = statuses.count('incompatible')
            order.fitment_unknown_count = statuses.count('unknown')
            order.fitment_exception_count = len(order.fitment_exception_ids.filtered(lambda e: e.state == 'approved'))
            order.fitment_selection_state = 'Selected' if order.fitment_vehicle_config_id and order.fitment_manufacturing_year else 'Vehicle information required'
            order.fitment_summary_state = 'Blocked: catalog integrity conflict' if 'CONFLICTING_VERIFIED_DATA' in order.order_line.mapped('fitment_reason_code') else 'Blocked: incompatible' if 'incompatible' in statuses else 'Unknown: review required' if 'unknown' in statuses else 'Checked'

    @api.onchange('company_id', 'fitment_vehicle_type_id')
    def _onchange_fitment_type(self):
        self.fitment_make_id = self.fitment_model_id = self.fitment_vehicle_config_id = False

    @api.onchange('fitment_make_id')
    def _onchange_fitment_make(self):
        self.fitment_model_id = self.fitment_vehicle_config_id = False

    @api.onchange('fitment_model_id', 'fitment_manufacturing_year')
    def _onchange_fitment_model(self):
        self.fitment_vehicle_config_id = False

    @api.constrains(*VEHICLE_FIELDS, 'company_id')
    def _check_fitment_selection(self):
        for order in self:
            selection = order._fitment_selection()
            if any(selection[k] for k in selection if k != 'company_id'):
                resolved_selection, reason = self.env['gt.fitment.engine']._resolve_selection(selection)
                if reason in ('INACTIVE_CONFIGURATION', 'YEAR_OUTSIDE_RANGE'):
                    raise ValidationError(_('Invalid vehicle selection: %s', reason))

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            self._fitment_input(values)
            defaults = self._add_missing_default_values(dict(values))
            if defaults.get('state') == 'sale' or any(k.startswith('fitment_') and k not in VEHICLE_FIELDS for k in defaults):
                raise AccessError(_('Create a quotation and use standard confirmation. Fitment results cannot be supplied.'))
        orders = super().create(vals_list)
        orders.action_check_fitment()
        return orders

    def write(self, vals):
        self._fitment_input(vals)
        if 'fitment_checked_at' in vals or {'fitment_snapshot_ids', 'fitment_exception_ids'} & vals.keys():
            raise AccessError(_('Fitment history is controlled by workflow actions.'))
        if vals.get('state') == 'sale':
            capability = _CONFIRMING.get()
            if capability is None or capability[0] is not self.env.cr or not set(self.ids) <= capability[1] or ORDER_INPUTS & vals.keys() or 'order_line' in vals:
                raise AccessError(_('Use Confirm to perform current fitment validation. Direct confirmed-state assignment is forbidden.'))
        vals = dict(vals)
        if 'company_id' in vals or 'fitment_vehicle_type_id' in vals:
            for name in ('fitment_make_id', 'fitment_model_id', 'fitment_vehicle_config_id'):
                vals.setdefault(name, False)
        elif 'fitment_make_id' in vals:
            vals.setdefault('fitment_model_id', False)
            vals.setdefault('fitment_vehicle_config_id', False)
        elif {'fitment_model_id', 'fitment_manufacturing_year'} & vals.keys():
            vals.setdefault('fitment_vehicle_config_id', False)
        relevant = ORDER_INPUTS & vals.keys() or 'state' in vals
        if relevant:
            self._fitment_lock()
        if ORDER_INPUTS & vals.keys() and any(order.state == 'sale' and order._fitment_managed() for order in self):
            raise UserError(_('Fitment-relevant amendments require the standard cancellation/correction process and fresh confirmation.'))
        confirmed_managed = self.filtered(lambda order: order.state == 'sale' and order._fitment_managed()) if 'state' in vals else self.browse()
        if vals.get('state') in ('draft', 'sent') and confirmed_managed:
            raise UserError(_('Cancel the confirmed order through the standard process first.'))
        if vals.get('state') == 'cancel' and confirmed_managed:
            cancellation = _CANCELLING.get()
            if cancellation is None or cancellation[0] is not self.env.cr or not set(confirmed_managed.ids) <= cancellation[1]:
                raise UserError(_('Use the standard Cancel action so deliveries and approvals are cancelled together.'))
        result = super().write(vals)
        if ORDER_INPUTS & vals.keys() or vals.get('state') == 'cancel':
            self._invalidate_fitment_exceptions('Order vehicle, customer, company or state changed.')
        if ORDER_INPUTS & vals.keys():
            self.action_check_fitment()
        return result

    def _fitment_managed(self):
        self.ensure_one()
        return bool(self.fitment_snapshot_ids or self.fitment_vehicle_config_id or self.env['gt.fitment.part.profile'].with_context(active_test=False).search_count([('company_id', '=', self.company_id.id), ('product_id', 'in', self.order_line.product_id.ids), ('fitment_required', '=', True)]))

    def _invalidate_fitment_exceptions(self, reason, lines=None):
        domain = [('order_id', 'in', self.ids), ('state', 'in', ['requested', 'approved'])]
        if lines is not None:
            domain.append(('order_line_id', 'in', lines.ids))
        # The order is already authorized; invalidate only its existing approvals.
        for exception in self.env['gt.fitment.exception'].sudo().search(domain):
            exception._save({'state': 'invalidated', 'invalidated_at': fields.Datetime.now(), 'invalidation_reason': reason})
            exception.activity_ids.unlink()

    def action_check_fitment(self):
        self._fitment_lock()
        for order in self:
            decisions = order._fitment_decisions()
            for line in order.order_line:
                result = decisions.get(line.id)
                super(SaleOrderLine, line).write({'fitment_status': result['state'] if result else 'not_required',
                    'fitment_reason_code': result['reason_code'] if result else 'DISPLAY_LINE',
                    'fitment_message': result['message'] if result else 'No product fitment check required.',
                    'fitment_checked_at': fields.Datetime.now(), 'fitment_profile_id': result['profile_id'] if result else False,
                    'fitment_required': result['fitment_required'] if result else False})
            super(SaleOrder, order).write({'fitment_checked_at': fields.Datetime.now()})
        return True

    def action_open_fitment_finder(self):
        self.ensure_one()
        self._fitment_lock()
        if self.state not in ('draft', 'sent'):
            raise UserError(_('Open the Parts Finder from an editable quotation.'))
        vals = self._fitment_selection()
        vals['sale_order_id'] = self.id
        wizard = self.env['gt.fitment.finder.wizard'].create(vals)
        return {'type': 'ir.actions.act_window', 'res_model': wizard._name, 'res_id': wizard.id, 'view_mode': 'form', 'target': 'new'}

    def action_fitment_details(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'sale.order.line', 'view_mode': 'list',
                'views': [(self.env.ref(PREFIX+'sale_fitment_line_list').id, 'list')], 'domain': [('order_id', '=', self.id)]}

    def action_fitment_snapshots(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'gt.fitment.sale.snapshot', 'view_mode': 'list,form', 'domain': [('order_id', '=', self.id)]}

    def action_fitment_exceptions(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'gt.fitment.exception', 'view_mode': 'list,form', 'domain': [('order_id', '=', self.id)]}

    def action_cancel(self):
        self._fitment_lock()
        with self.env.cr.savepoint():
            return super().action_cancel()

    def _action_cancel(self):
        self._fitment_lock()
        with self.env.cr.savepoint():
            token = _CANCELLING.set((self.env.cr, set(self.ids)))
            try:
                return super()._action_cancel()
            finally:
                _CANCELLING.reset(token)

    def action_confirm(self):
        self._fitment_lock()
        with self.env.cr.savepoint():
            receipts = []
            for order in self:
                if order.state not in ('draft', 'sent'):
                    raise UserError(_('Only quotations can be confirmed.'))
                policy = order._fitment_policy()
                decisions = order._fitment_decisions()
                event = uuid.uuid4().hex
                for line in order.order_line.filtered(lambda l: l.id in decisions):
                    result = decisions[line.id]
                    exception = self.env['gt.fitment.exception']
                    if result['state'] == 'incompatible' or result['blocking_integrity_issue']:
                        raise UserError(_('%s: %s. Correct the catalog or vehicle; no exception is permitted.', line.product_id.display_name, result['message']))
                    if result['reason_code'] in ('INACTIVE_PROFILE', 'INACTIVE_PRODUCT'):
                        raise UserError(_('%s: %s', line.product_id.display_name, result['message']))
                    enforce = policy['enabled'] and result['fitment_required']
                    selected = any(order._fitment_selection()[k] for k in ('vehicle_type_id', 'make_id', 'model_id', 'vehicle_config_id', 'manufacturing_year'))
                    if selected and result['state'] == 'unknown' and result['reason_code'] not in ELIGIBLE:
                        raise UserError(_('%s: %s. Correct the vehicle selection before confirmation.', line.product_id.display_name, result['message']))
                    if enforce and result['state'] == 'unknown':
                        if result['reason_code'] not in ELIGIBLE or policy['unknown'] != 'exception':
                            raise UserError(_('%s: %s. Confirmation blocked.', line.product_id.display_name, result['message']))
                        exception = self.env['gt.fitment.exception'].search([('order_line_id', '=', line.id), ('state', '=', 'approved')])
                        if len(exception) != 1 or not exception._valid_for(line, result):
                            raise UserError(_('%s requires a current independent manager approval.', line.product_id.display_name))
                    if result['fitment_required'] or order.fitment_vehicle_config_id or result['state'] != 'not_required':
                        receipts.append((line, result, exception, event))
            token = _CONFIRMING.set((self.env.cr, set(self.ids)))
            try:
                answer = super().action_confirm()
            finally:
                _CONFIRMING.reset(token)
            for line, decision, exception, event in receipts:
                snapshot = self.env['gt.fitment.sale.snapshot']._from_confirmation(line, decision, exception, event)
                super(SaleOrderLine, line).write({'fitment_snapshot_id': snapshot.id, 'fitment_status': decision['state'],
                    'fitment_reason_code': decision['reason_code'], 'fitment_message': decision['message'],
                    'fitment_profile_id': decision['profile_id'], 'fitment_required': decision['fitment_required'],
                    'fitment_checked_at': fields.Datetime.now(), 'fitment_exception_id': exception.id or False})
                if exception:
                    exception._save({'state': 'consumed', 'consumed_at': fields.Datetime.now()})
                    exception.activity_ids.unlink()
            super(SaleOrder, self).write({'fitment_checked_at': fields.Datetime.now()})
            return answer


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'
    fitment_profile_id = fields.Many2one('gt.fitment.part.profile', readonly=True, copy=False)
    fitment_required = fields.Boolean(readonly=True, copy=False)
    fitment_status = fields.Selection(STATES, readonly=True, copy=False)
    fitment_reason_code = fields.Char(readonly=True, copy=False)
    fitment_message = fields.Char(readonly=True, copy=False)
    fitment_checked_at = fields.Datetime(readonly=True, copy=False)
    fitment_exception_id = fields.Many2one('gt.fitment.exception', readonly=True, copy=False, ondelete='restrict')
    fitment_snapshot_id = fields.Many2one('gt.fitment.sale.snapshot', readonly=True, copy=False, ondelete='restrict')
    fitment_request_reason = fields.Text(copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        orders = self.env['sale.order'].browse(list({v.get('order_id') or self.env.context.get('default_order_id') for v in vals_list} - {None, False}))
        orders._fitment_lock()
        for vals in vals_list:
            effective = self._add_missing_default_values(dict(vals))
            if any(k.startswith('fitment_') and k != 'fitment_request_reason' and v for k, v in effective.items()):
                raise AccessError(_('Fitment decisions are server generated.'))
            order = self.env['sale.order'].browse(effective.get('order_id'))
            product = self.env['product.product'].browse(effective.get('product_id'))
            managed_product = product and self.env['gt.fitment.part.profile'].with_context(active_test=False).search_count([('product_id', '=', product.id), ('company_id', '=', order.company_id.id), ('fitment_required', '=', True)])
            if order.state == 'sale' and (order._fitment_managed() or managed_product) and product and not effective.get('display_type'):
                raise UserError(_('Add fitment products through a new quotation and fresh confirmation.'))
        lines = super().create(vals_list)
        lines.order_id.action_check_fitment()
        return lines

    def write(self, vals):
        if any(k.startswith('fitment_') and k != 'fitment_request_reason' for k in vals):
            raise AccessError(_('Fitment decisions are server generated.'))
        if LINE_INPUTS & vals.keys():
            orders = self.order_id | self.env['sale.order'].browse(vals.get('order_id'))
            orders._fitment_lock()
            new_product = self.env['product.product'].browse(vals.get('product_id'))
            new_managed = new_product and self.env['gt.fitment.part.profile'].with_context(active_test=False).search_count([('product_id', '=', new_product.id), ('company_id', 'in', orders.company_id.ids), ('fitment_required', '=', True)])
            if any(o.state == 'sale' and (o._fitment_managed() or new_managed) for o in orders):
                raise UserError(_('Fitment-relevant line amendments require cancellation/correction and fresh confirmation.'))
            orders._invalidate_fitment_exceptions('Product, quantity, UoM or order line changed.', self)
            vals = dict(vals, fitment_status=False, fitment_reason_code=False, fitment_message=False, fitment_checked_at=False)
        result = super().write(vals)
        if LINE_INPUTS & vals.keys():
            self.order_id.action_check_fitment()
        return result

    def unlink(self):
        orders = self.order_id
        orders._fitment_lock()
        if any(o.state == 'sale' and o._fitment_managed() for o in orders):
            raise UserError(_('Confirmed fitment lines are protected. Use the standard correction process.'))
        orders._invalidate_fitment_exceptions('Order line deleted.', self)
        return super().unlink()

    def action_request_fitment_exception(self):
        self.ensure_one()
        self.check_access('write')
        return self.env['gt.fitment.exception']._request(self, self.fitment_request_reason)


class FitmentException(models.Model):
    _name = 'gt.fitment.exception'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Order Specific Unknown Fitment Exception'
    _order = 'id desc'
    name = fields.Char(required=True, readonly=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True)
    order_id = fields.Many2one('sale.order', required=True, readonly=True, ondelete='restrict', index=True)
    order_line_id = fields.Many2one('sale.order.line', readonly=True, ondelete='set null', index=True)
    product_id = fields.Many2one('product.product', required=True, readonly=True, ondelete='restrict')
    vehicle_config_id = fields.Many2one('gt.fitment.vehicle.config', required=True, readonly=True, ondelete='restrict')
    manufacturing_year = fields.Integer(readonly=True)
    requested_by_id = fields.Many2one('res.users', readonly=True)
    requested_at = fields.Datetime(readonly=True)
    request_reason = fields.Text(readonly=True)
    evidence_attachment_ids = fields.Many2many('ir.attachment', copy=False)
    evaluated_status = fields.Char(readonly=True)
    evaluated_reason_code = fields.Char(readonly=True)
    request_snapshot = fields.Json(readonly=True)
    approval_fingerprint = fields.Char(readonly=True)
    approved_by_id = fields.Many2one('res.users', readonly=True)
    approved_at = fields.Datetime(readonly=True)
    approval_reason = fields.Text()
    rejected_by_id = fields.Many2one('res.users', readonly=True)
    rejected_at = fields.Datetime(readonly=True)
    rejection_reason = fields.Text()
    invalidated_at = fields.Datetime(readonly=True)
    invalidation_reason = fields.Text(readonly=True)
    consumed_at = fields.Datetime(readonly=True)
    state = fields.Selection([(k, k.title()) for k in ('requested', 'approved', 'rejected', 'invalidated', 'consumed', 'cancelled')], readonly=True, tracking=True, required=True)
    _active_unique = models.UniqueIndex("(order_line_id) WHERE state IN ('requested','approved')", 'An active exception already exists for this line.')

    def check_access(self, operation):
        answer = super().check_access(operation)
        if self:
            self.order_id.check_access('read' if operation == 'read' else 'write')
        return answer

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(_('Request an exception from the exact quotation line.'))

    def write(self, vals):
        self._authorize()
        if set(vals) - {'approval_reason', 'rejection_reason', 'evidence_attachment_ids'} or any(e.state != 'requested' for e in self):
            raise AccessError(_('Exception state and approval context are controlled by workflow.'))
        if {'approval_reason', 'rejection_reason'} & vals.keys():
            self._authorize(manager=True)
        result = super().write(vals)
        self._check_evidence()
        return result

    def _check_evidence(self):
        for rec in self:
            rec.evidence_attachment_ids.check_access('read')
            if any(a.res_model != rec._name or a.res_id != rec.id or a.company_id != rec.company_id or a.public or a.access_token for a in rec.evidence_attachment_ids):
                raise ValidationError(_('Evidence must be private and attached to this exception and company.'))

    def unlink(self):
        raise AccessError(_('Exception history cannot be deleted.'))

    def _save(self, vals):
        return super().write(vals)

    def _authorize(self, manager=False):
        self.check_access('write')
        self.order_id._fitment_lock()
        self.invalidate_recordset()
        if manager and not self.env.su and not self.env.user.has_group(PREFIX+'group_manager'):
            raise AccessError(_('Independent Fitment Manager approval is required.'))

    def _context_snapshot(self, line, decision):
        order = line.order_id
        vehicle = order.fitment_vehicle_config_id
        profile = self.env['gt.fitment.part.profile'].with_context(active_test=False).browse(decision['profile_id'])
        mappings = self.env['gt.fitment.mapping'].browse(decision['mapping_ids'])
        return dict(company=order.company_id.id, order=order.id, line=line.id, customer=order.partner_id.id,
                    customer_name=order.partner_id.display_name, product=line.product_id.id, product_name=line.product_id.display_name,
                    sku=line.product_id.default_code, quantity=line.product_uom_qty, uom=line.product_uom_id.id, uom_name=line.product_uom_id.display_name,
                    vehicle=vehicle.id, vehicle_name=vehicle.name, make=vehicle.make_id.name, model=vehicle.model_id.name,
                    year=order.fitment_manufacturing_year, qualifiers={k: vehicle[k] for k in QUALIFIERS},
                    vehicle_active=vehicle.active, vehicle_range=[vehicle.year_from, vehicle.year_to],
                    policy=order._fitment_policy(), profile=profile.id, required=profile.fitment_required if profile else False,
                    profile_active=profile.active if profile else False, state=decision['state'], reason=decision['reason_code'],
                    mappings=[{'id': m.id, 'revision': m.revision_number, 'config': m.vehicle_config_id.id,
                               'scope': m.scope_type, 'type': m.vehicle_type_id.id, 'years': [m.year_from, m.year_to], 'sign': m.applicability} for m in mappings.sorted('id')])

    def _eligible(self, line):
        order = line.order_id
        line.check_access('write')
        order._fitment_lock()
        policy = order._fitment_policy()
        decision = order._fitment_decisions().get(line.id)
        if order.state not in ('draft', 'sent') or not policy['enabled'] or policy['unknown'] != 'exception' or not decision or not decision['fitment_required'] or decision['state'] != 'unknown' or decision['reason_code'] not in ELIGIBLE:
            raise UserError(_('Only missing-evidence unknown fitment on an editable quotation under the exception policy is eligible.'))
        resolved_selection, invalid = self.env['gt.fitment.engine']._resolve_selection(order._fitment_selection())
        if invalid:
            raise UserError(_('Select a valid exact vehicle and manufacturing year first.'))
        return decision

    def _request(self, line, reason):
        if len((reason or '').strip()) < 12:
            raise ValidationError(_('Provide a meaningful business justification of at least 12 characters.'))
        decision = self._eligible(line)
        if self.search_count([('order_line_id', '=', line.id), ('state', 'in', ['requested', 'approved'])]):
            raise UserError(_('An active request already exists.'))
        snapshot = self._context_snapshot(line, decision)
        vals = dict(name='EXC-' + uuid.uuid4().hex.upper(), company_id=line.company_id.id, order_id=line.order_id.id,
                    order_line_id=line.id, product_id=line.product_id.id, vehicle_config_id=line.order_id.fitment_vehicle_config_id.id,
                    manufacturing_year=line.order_id.fitment_manufacturing_year, requested_by_id=self.env.uid,
                    requested_at=fields.Datetime.now(), request_reason=reason.strip(), evaluated_status=decision['state'],
                    evaluated_reason_code=decision['reason_code'], request_snapshot=snapshot, approval_fingerprint=digest(snapshot), state='requested')
        clean_context = {k: v for k, v in self.env.context.items() if not k.startswith('default_')}
        rec = super(FitmentException, self.with_context(clean_context)).create(vals)
        rec._review_activity()
        return {'type': 'ir.actions.act_window', 'res_model': rec._name, 'res_id': rec.id, 'view_mode': 'form'}

    def _review_activity(self, followup=False):
        self.ensure_one()
        candidates = self.requested_by_id if followup else self.env.ref(PREFIX+'group_manager').user_ids
        for user in candidates:
            if not user.active or self.company_id not in user.company_ids or (not followup and user == self.requested_by_id):
                continue
            try:
                self.order_id.with_user(user).check_access('write')
                self.with_user(user).check_access('read')
            except AccessError:
                continue
            self.with_context(mail_activity_quick_update=True).activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                summary='Fitment exception correction' if followup else 'Review unknown-fitment exception')
            break

    def action_approve(self):
        self.ensure_one()
        self._authorize(manager=True)
        if self.state != 'requested' or self.requested_by_id == self.env.user or len((self.approval_reason or '').strip()) < 12:
            raise UserError(_('An independent manager must review a pending request and record a meaningful approval reason.'))
        decision = self._eligible(self.order_line_id)
        if digest(self._context_snapshot(self.order_line_id, decision)) != self.approval_fingerprint:
            raise UserError(_('The request context changed. Request fresh approval.'))
        self.evidence_attachment_ids.check_access('read')
        self._check_evidence()
        self._save({'state': 'approved', 'approved_by_id': self.env.uid, 'approved_at': fields.Datetime.now()})
        self.activity_ids.unlink()
        return True

    def action_reject(self):
        self.ensure_one()
        self._authorize(manager=True)
        if self.state != 'requested' or len((self.rejection_reason or '').strip()) < 12:
            raise UserError(_('Reject a pending request with a meaningful reason.'))
        self._save({'state': 'rejected', 'rejected_by_id': self.env.uid, 'rejected_at': fields.Datetime.now()})
        self.activity_ids.unlink()
        self._review_activity(followup=True)
        return True

    def action_cancel(self):
        self._authorize()
        if any(e.state not in ('requested', 'approved') or (e.requested_by_id != self.env.user and not self.env.user.has_group(PREFIX+'group_manager')) for e in self):
            raise UserError(_('Only the requester or an authorized manager can cancel an active request.'))
        self._save({'state': 'cancelled'})
        self.activity_ids.unlink()
        return True

    def _valid_for(self, line, decision):
        self.ensure_one()
        self.check_access('read')
        reviewer = self.approved_by_id
        if self.state != 'approved' or self.order_line_id != line or self.order_id != line.order_id or self.company_id != line.company_id or not reviewer.active or reviewer == self.requested_by_id or not reviewer.has_group(PREFIX+'group_manager') or self.company_id not in reviewer.company_ids:
            return False
        try:
            line.order_id.with_user(reviewer).check_access('write')
            self._check_evidence()
        except AccessError:
            return False
        return digest(self._context_snapshot(line, decision)) == self.approval_fingerprint


class SaleSnapshot(models.Model):
    _name = 'gt.fitment.sale.snapshot'
    _description = 'Immutable Sales Fitment Confirmation'
    _order = 'id desc'
    company_id = fields.Many2one('res.company', required=True, index=True)
    order_id = fields.Many2one('sale.order', required=True, ondelete='restrict', index=True)
    order_line_id = fields.Many2one('sale.order.line', ondelete='set null', index=True)
    confirmation_event_reference = fields.Char(required=True)
    product_id = fields.Many2one('product.product', required=True, ondelete='restrict')
    product_name_snapshot = fields.Char()
    product_sku_snapshot = fields.Char()
    quantity_snapshot = fields.Float()
    uom_snapshot = fields.Char()
    customer_snapshot = fields.Char()
    vehicle_configuration_snapshot = fields.Char()
    manufacturing_year = fields.Integer()
    fitment_result = fields.Selection(STATES, required=True)
    reason_code = fields.Char()
    exception_reference = fields.Char()
    confirmed_by_id = fields.Many2one('res.users', required=True)
    confirmed_at = fields.Datetime(required=True)
    decision_snapshot = fields.Json(required=True)
    _event_unique = models.Constraint('UNIQUE(order_line_id, confirmation_event_reference)', 'A line has one snapshot per confirmation event.')

    def check_access(self, operation):
        answer = super().check_access(operation)
        if self:
            self.order_id.check_access('read')
        return answer

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(_('Snapshots are generated only during successful confirmation.'))

    def write(self, vals):
        raise AccessError(_('Confirmation snapshots are immutable.'))

    def unlink(self):
        raise AccessError(_('Confirmation snapshots are retained.'))

    def _from_confirmation(self, line, decision, exception, event):
        line.order_id.check_access('write')
        if line.order_id.state != 'sale':
            raise AccessError(_('A confirmed order is required.'))
        snapshot = self.env['gt.fitment.exception']._context_snapshot(line, decision)
        # Keep the existing exception fingerprint stable across upgrades.
        snapshot['make_id'] = line.order_id.fitment_vehicle_config_id.make_id.id
        snapshot['decision'] = decision
        snapshot['exception'] = {'reference': exception.name, 'requested_by': exception.requested_by_id.id,
            'approved_by': exception.approved_by_id.id, 'approved_at': str(exception.approved_at), 'reason': exception.approval_reason,
            'fingerprint': exception.approval_fingerprint, 'context': exception.request_snapshot} if exception else None
        return super(SaleSnapshot, self.sudo()).create(dict(company_id=line.company_id.id, order_id=line.order_id.id,
            order_line_id=line.id, confirmation_event_reference=event, product_id=line.product_id.id,
            product_name_snapshot=line.product_id.display_name, product_sku_snapshot=line.product_id.default_code,
            quantity_snapshot=line.product_uom_qty, uom_snapshot=line.product_uom_id.display_name,
            customer_snapshot=line.order_id.partner_id.display_name, vehicle_configuration_snapshot=line.order_id.fitment_vehicle_config_id.display_name,
            manufacturing_year=line.order_id.fitment_manufacturing_year, fitment_result=decision['state'], reason_code=decision['reason_code'],
            exception_reference=exception.name if exception else False, confirmed_by_id=self.env.uid, confirmed_at=fields.Datetime.now(), decision_snapshot=snapshot))
