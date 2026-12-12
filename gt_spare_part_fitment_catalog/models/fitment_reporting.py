"""Read-only report columns on source models; no duplicate reporting tables."""
from collections import defaultdict
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .catalog_base import PREFIX


class ProfileReport(models.Model):
    _inherit = 'gt.fitment.part.profile'

    report_category_id = fields.Many2one(related='product_id.categ_id', store=True, index=True)
    report_sku = fields.Char(related='product_id.default_code')
    report_usable_positive = fields.Boolean(compute='_compute_report_coverage', string='Usable verified positive fitment')
    report_conflicting = fields.Boolean(compute='_compute_report_coverage', groups=PREFIX+'group_editor')
    report_condition = fields.Char(compute='_compute_review', groups=PREFIX+'group_editor')
    report_total = fields.Integer(compute='_compute_review', groups=PREFIX+'group_editor')
    report_draft = fields.Integer(compute='_compute_review', groups=PREFIX+'group_editor')
    report_negative = fields.Integer(compute='_compute_review', groups=PREFIX+'group_editor')
    report_rejected = fields.Integer(compute='_compute_review', groups=PREFIX+'group_editor')
    report_retired = fields.Integer(compute='_compute_review', groups=PREFIX+'group_editor')
    report_reviewed_at = fields.Datetime(compute='_compute_review', groups=PREFIX+'group_editor')

    @api.depends_context('uid', 'company', 'fitment_report_make')
    @api.depends('mapping_ids', 'mapping_ids.active', 'mapping_ids.verification_state', 'mapping_ids.applicability', 'active', 'product_id.active')
    def _compute_report_coverage(self):
        service = self.env['gt.fitment.dashboard']
        self.report_usable_positive = self.report_conflicting = False
        for company in self.company_id:
            profiles = self.filtered(lambda p: p.company_id == company)
            scoped, filters, start, end = service._scope({'company_id': company.id, 'make_id': self.env.context.get('fitment_report_make')})
            data = scoped._catalog(filters, only_profiles=profiles.ids)
            conflicts = {m.profile_id.id for m in data['mappings'] if m.id in data['conflicts']}
            for p in profiles:
                p.report_usable_positive = p.id in data['positive']
                p.report_conflicting = p.id in conflicts

    @api.depends_context('uid', 'company', 'fitment_report_make')
    @api.depends('mapping_ids', 'mapping_ids.active', 'mapping_ids.verification_state', 'mapping_ids.applicability', 'mapping_ids.verified_at', 'mapping_ids.rejected_at')
    def _compute_review(self):
        grouped = defaultdict(list)
        records = self.env['gt.fitment.mapping'].with_context(active_test=False).search([('profile_id', 'in', self.ids)])
        make = self.env.context.get('fitment_report_make')
        if make:
            records = records.filtered(lambda m: m.scope_type == 'exact' and m.vehicle_config_id.make_id.id == make)
        for m in records:
            grouped[m.profile_id.id].append(m)
        for p in self:
            rows = grouped[p.id]
            p.report_total = len(rows)
            p.report_draft = sum(m.active and m.verification_state == 'draft' for m in rows)
            p.report_negative = sum(m.active and m.verification_state == 'verified' and m.applicability == 'incompatible' for m in rows)
            p.report_rejected = sum(m.verification_state == 'rejected' for m in rows)
            p.report_retired = sum(not m.active for m in rows)
            dates = [date for m in rows for date in (m.verified_at, m.rejected_at) if date]
            p.report_reviewed_at = max(dates) if dates else False
            if not rows:
                p.report_condition = _('No mapping exists')
            elif all(not m.active or m.verification_state == 'rejected' for m in rows):
                p.report_condition = _('Only rejected or retired mappings')
            elif all(m.verification_state == 'draft' for m in rows if m.active):
                p.report_condition = _('Draft evidence awaiting review')
            elif not any(m.active and m.verification_state == 'verified' and m.applicability == 'compatible' for m in rows):
                p.report_condition = _('No verified positive mapping; negative evidence may be intentional')
            elif p.report_usable_positive:
                p.report_condition = _('Usable verified positive fitment')
            else:
                p.report_condition = _('Unresolved contradictory positive evidence') if p.report_conflicting else _('Positive evidence has invalid or inactive scope, or incomplete verification metadata')

    def action_report_product(self):
        self.ensure_one()
        self.check_access('read')
        self.product_id.check_access('read')
        return dict(type='ir.actions.act_window', res_model='product.product', res_id=self.product_id.id, view_mode='form')

    def action_report_mappings(self):
        self.ensure_one()
        self.check_access('read')
        return dict(type='ir.actions.act_window', res_model='gt.fitment.mapping', view_mode='list,form',
                    domain=[('profile_id','=',self.id), ('company_id','=',self.company_id.id)], context=dict(active_test=False))


class MappingReport(models.Model):
    _inherit = 'gt.fitment.mapping'

    report_category_id = fields.Many2one(related='profile_id.product_id.categ_id')
    report_creation_age = fields.Float(compute='_compute_report_evidence', groups=PREFIX+'group_editor', string='Creation age (days)')
    report_missing_evidence = fields.Char(compute='_compute_report_evidence', groups=PREFIX+'group_editor')
    report_has_reference = fields.Boolean(compute='_compute_report_evidence', groups=PREFIX+'group_editor', string='Reference supplied')
    report_has_attachment = fields.Boolean(compute='_compute_report_evidence', groups=PREFIX+'group_editor', string='Attachment supplied')

    @api.depends('source_type', 'source_reference', 'verification_notes', 'evidence_attachment_ids', 'company_id.fitment_require_evidence', 'create_date')
    def _compute_report_evidence(self):
        for record in self:
            record.report_has_reference = bool((record.source_reference or '').strip())
            record.report_has_attachment = bool(record.evidence_attachment_ids)
            record.report_creation_age = max(0, (fields.Datetime.now()-record.create_date).total_seconds()/86400) if record.create_date else 0
            try:
                record._validate_evidence()
            except AccessError:
                record.report_missing_evidence = _('Evidence is inaccessible')
            except ValidationError as error:
                record.report_missing_evidence = str(error)
            else:
                record.report_missing_evidence = False


class ExceptionReport(models.Model):
    _inherit = 'gt.fitment.exception'

    report_pending_hours = fields.Float(compute='_compute_report_age', string='Pending age (hours)')
    report_category_id = fields.Many2one(related='product_id.categ_id')

    @api.depends('state', 'requested_at')
    def _compute_report_age(self):
        for record in self:
            record.report_pending_hours = max(0, (fields.Datetime.now()-record.requested_at).total_seconds()/3600) if record.state == 'requested' and record.requested_at else False


class HistoryReport(models.Model):
    _inherit = 'gt.fitment.history'

    report_product_snapshot = fields.Char(compute='_compute_report_identity', string='Historical product')
    report_vehicle_snapshot = fields.Char(compute='_compute_report_identity', string='Historical vehicle')

    @api.depends('new_snapshot')
    def _compute_report_identity(self):
        for record in self:
            record.report_product_snapshot = (record.new_snapshot or {}).get('product')
            record.report_vehicle_snapshot = (record.new_snapshot or {}).get('vehicle')


class OperationalHoldReport(models.Model):
    _inherit = 'sale.order'

    report_payment_states = fields.Char(compute='_compute_report_payment', groups='base.group_system', string='Recorded payment states')
    report_hold_created_at = fields.Datetime(compute='_compute_report_payment', groups='base.group_system', string='Fitment hold created')
    report_hold_reviewers = fields.Char(compute='_compute_report_payment', groups='base.group_system', string='Hold reviewers')

    def _compute_report_payment(self):
        self.env['payment.transaction'].check_access('read')
        for order in self:
            order.transaction_ids.check_access('read')
            order.report_payment_states = ', '.join(sorted(set(order.transaction_ids.mapped('state'))))
            holds = order.activity_ids.filtered(lambda a: a.summary == _('Paid order requires fitment review'))
            order.report_hold_created_at = min(holds.mapped('create_date')) if holds else False
            order.report_hold_reviewers = ', '.join(holds.user_id.mapped('display_name'))
