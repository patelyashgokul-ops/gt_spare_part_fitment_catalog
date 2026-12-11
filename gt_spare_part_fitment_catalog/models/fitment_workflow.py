from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .catalog_base import PREFIX


class FitmentWorkflow(models.Model):
    _inherit = 'gt.fitment.mapping'

    source_reference = fields.Char(groups=PREFIX+'group_editor')
    notes = fields.Text(groups=PREFIX+'group_editor')
    evidence_attachment_ids = fields.Many2many('ir.attachment', groups=PREFIX+'group_editor', copy=False)
    verification_notes = fields.Text(groups=PREFIX+'group_editor')
    verified_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    verified_at = fields.Datetime(readonly=True, copy=False)
    rejected_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    rejected_at = fields.Datetime(readonly=True, copy=False)
    rejection_reason = fields.Text()
    revision_reason = fields.Text()
    retirement_reason = fields.Text()
    revision_number = fields.Integer(default=1, readonly=True, copy=False)
    revision_of_id = fields.Many2one('gt.fitment.mapping', readonly=True, copy=False, ondelete='restrict')
    superseded_by_id = fields.Many2one('gt.fitment.mapping', readonly=True, copy=False, ondelete='restrict')

    def _metadata_fields(self):
        return {'verified_by_id', 'verified_at', 'rejected_by_id', 'rejected_at',
                'revision_number', 'revision_of_id', 'superseded_by_id'}

    def _manager(self):
        self.check_access('write')
        if not self.env.su and not self.env.user.has_group(PREFIX+'group_manager'):
            raise AccessError(_('A fitment manager must perform this action.'))
        self._serialize(self.company_id.ids)
        self.invalidate_recordset()

    def _snapshot(self):
        self.ensure_one()
        c = self.vehicle_config_id
        return dict(mapping_id=self.id, product_id=self.product_id.id,
                    product=self.product_id.display_name, sku=self.product_id.default_code,
                    company_id=self.company_id.id, vehicle_config_id=c.id,
                    vehicle=c.display_name, make=c.make_id.name, model=c.model_id.name,
                    engine_code=c.engine_code, engine_description=c.engine_description,
                    generation=c.generation, market=c.market_code, fuel_type=c.fuel_type,
                    body_type=c.body_type, transmission=c.transmission,
                    scope=self.scope_type, vehicle_type=self.vehicle_type_id.name,
                    year_from=self.year_from, year_to=self.year_to,
                    applicability=self.applicability, state=self.verification_state,
                    active=self.active, revision=self.revision_number,
                    revision_of_id=self.revision_of_id.id, source_type=self.source_type,
                    source_reference=self.source_reference, source_date=str(self.source_date),
                    attachment_ids=self.evidence_attachment_ids.ids,
                    documentary_evidence_required=self.company_id.sudo().fitment_require_evidence,
                    verified_by_id=self.verified_by_id.id, verified_at=str(self.verified_at))

    def _history(self, event, previous=None, reason=None):
        for rec in self:
            self.env['gt.fitment.history']._append(dict(
                company_id=rec.company_id.id, mapping_id=rec.id, product_id=rec.product_id.id,
                event_type=event, revision_number=rec.revision_number,
                performed_by_id=self.env.uid, performed_at=fields.Datetime.now(),
                reason=reason, previous_snapshot=previous, new_snapshot=rec._snapshot()))

    def _workflow_write(self, vals):
        # Skip only the public write guard, retaining catalog integrity checks.
        from .fitment_mapping import FitmentMapping
        return super(FitmentMapping, self).write(vals)

    def _validate_evidence(self):
        for rec in self:
            require_document = rec.company_id.sudo().fitment_require_evidence
            if not rec.source_type or require_document and not (rec.source_reference or '').strip() and not rec.evidence_attachment_ids:
                raise ValidationError(_('A documented source reference or private evidence attachment is required.'))
            if require_document and not rec.evidence_attachment_ids and len((rec.source_reference or '').strip()) < 12:
                raise ValidationError(_('Describe the document, catalogue location, or recorded test. A part number alone is not fitment evidence (minimum 12 characters).'))
            if not (rec.verification_notes or '').strip():
                raise ValidationError(_('Record manager review notes explaining the applicability evidence.'))
            if not require_document and not (rec.source_reference or '').strip() and not rec.evidence_attachment_ids and len((rec.verification_notes or '').strip()) < 12:
                raise ValidationError(_('Without documentary evidence, record a meaningful manager attestation of at least 12 characters.'))
            rec.evidence_attachment_ids.check_access('read')
            for att in rec.evidence_attachment_ids:
                if (att.public or att.access_token or att.company_id != rec.company_id
                        or att.res_model != rec._name or att.res_id != rec.id):
                    raise ValidationError(_('Evidence must be private, without a public token, and attached to this mapping in its company.'))

    def _check_conflicts(self, exclude=None):
        for rec in self:
            self.env['gt.fitment.engine']._check_conflicts(rec, exclude or [])

    def action_verify(self):
        self._manager()
        # Savepoint makes revision replacement atomic even for callers that catch
        # a validation exception and continue the transaction.
        with self.env.cr.savepoint():
            for rec in self.sorted('id'):
                if rec.verification_state != 'draft' or not rec.active:
                    raise ValidationError(_('Only active drafts can be verified.'))
                rec._integrity()
                rec.env['gt.fitment.engine']._validate_mapping_vehicle(rec)
                rec._validate_evidence()
                old = rec.revision_of_id
                if old:
                    old.check_access('write')
                    if (not old.active or old.verification_state != 'verified' or old.superseded_by_id
                            or old.company_id != rec.company_id or old.profile_id != rec.profile_id
                            or not (rec.revision_reason or '').strip()):
                        raise ValidationError(_('The revision requires a reason and an active, unsuperseded original for the same product and company.'))
                rec._check_conflicts(old.ids)
                before = rec._snapshot()
                if old:
                    previous = old._snapshot()
                    old._workflow_write({'active': False, 'superseded_by_id': rec.id})
                    old._history('superseded', previous, rec.revision_reason)
                rec._workflow_write({'verification_state': 'verified', 'verified_by_id': self.env.uid,
                                     'verified_at': fields.Datetime.now()})
                rec._history('revision_verified' if old else 'verified', before, rec.verification_notes)
                rec.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def action_reject(self):
        self._manager()
        for rec in self:
            if rec.verification_state != 'draft' or not (rec.rejection_reason or '').strip():
                raise ValidationError(_('Reject an active draft with a meaningful rejection reason.'))
            before = rec._snapshot()
            rec._workflow_write({'verification_state': 'rejected', 'rejected_by_id': self.env.uid, 'rejected_at': fields.Datetime.now()})
            rec._history('rejected', before, rec.rejection_reason)
            rec.activity_unlink(['mail.mail_activity_data_todo'])
            creator = rec.create_uid
            if creator.active and creator.has_group(PREFIX+'group_editor') and rec.company_id in creator.company_ids:
                rec.activity_schedule('mail.mail_activity_data_todo', user_id=creator.id, summary='Correct rejected fitment evidence')
        return True

    def action_draft(self):
        self.check_access('write')
        for rec in self:
            if rec.verification_state != 'rejected':
                raise ValidationError(_('Only rejected mappings can return to draft.'))
            before = rec._snapshot()
            rec._workflow_write({'verification_state': 'draft'})
            rec._history('returned_to_draft', before)
        return True

    def action_revision(self):
        self.ensure_one()
        self.check_access('write')
        self._serialize(self.company_id.ids)
        if self.verification_state != 'verified' or not self.active or self.superseded_by_id:
            raise ValidationError(_('Create a revision of an active verified mapping.'))
        values = {k: self[k].id if self._fields[k].type == 'many2one' else self[k]
                  for k in ('company_id', 'profile_id', 'vehicle_config_id', 'vehicle_type_id',
                            'scope_type', 'year_from', 'year_to', 'applicability', 'source_type',
                            'source_reference', 'source_date', 'notes')}
        values.update(revision_of_id=self.id, revision_number=self.revision_number+1,
                      verification_state='draft', active=True, verified_by_id=False,
                      verified_at=False, rejected_by_id=False, rejected_at=False,
                      superseded_by_id=False)
        from .fitment_mapping import FitmentMapping
        clean = self.with_context({k:v for k,v in self.env.context.items() if not k.startswith('default_')})
        revision = super(FitmentMapping, clean).create([values])
        revision._history('revision_created')
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': revision.id, 'view_mode': 'form'}

    def action_retire(self):
        self._manager()
        for rec in self:
            if not rec.active or not (rec.retirement_reason or '').strip():
                raise ValidationError(_('Retirement requires an active mapping and a reason.'))
            before = rec._snapshot()
            rec._workflow_write({'active': False})
            rec._history('retired', before, rec.retirement_reason)
            rec.activity_unlink(['mail.mail_activity_data_todo'])
        return True

    def action_restore(self):
        self._manager()
        for rec in self:
            if rec.active or rec.superseded_by_id:
                raise ValidationError(_('Only unsuperseded retired mappings can be restored.'))
            rec._integrity()
            rec.env['gt.fitment.engine']._validate_mapping_vehicle(rec)
            if rec.verification_state == 'verified':
                rec._validate_evidence()
                rec._check_conflicts()
            before = rec._snapshot()
            rec._workflow_write({'active': True})
            rec._history('restored', before)
        return True

    def action_history(self):
        self.check_access('read')
        self.env['gt.fitment.history'].check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'gt.fitment.history', 'view_mode': 'list,form', 'domain': [('mapping_id', 'in', self.ids)]}

    def action_submit(self):
        self.check_access('write')
        self._serialize(self.company_id.ids)
        self.invalidate_recordset()
        for rec in self:
            if rec.verification_state != 'draft' or not rec.active:
                raise ValidationError(_('Only active drafts can be submitted.'))
            managers = self.env['res.users'].search([('active', '=', True), ('company_ids', 'in', rec.company_id.ids)])
            managers = managers.filtered(lambda u: u.has_group(PREFIX+'group_manager'))
            if not managers:
                raise ValidationError(_('No authorized fitment manager is available.'))
            user = managers[0]
            corrections = rec.activity_ids.filtered(lambda a:a.summary == 'Correct rejected fitment evidence')
            corrections.unlink()
            if not rec.activity_ids.filtered(lambda a: a.activity_type_id == self.env.ref('mail.mail_activity_data_todo') and a.user_id == user):
                rec.activity_schedule('mail.mail_activity_data_todo', user_id=user.id, summary='Review proposed fitment revision' if rec.revision_of_id else 'Review fitment evidence')
        return True

    def activity_schedule(self, act_type_xmlid='', date_deadline=None, summary='', note='', activity_user_id_fname='', **act_values):
        self.check_access('write')
        user = self.env['res.users'].browse(act_values.get('user_id') or self.env.uid)
        correction = all(rec.verification_state == 'rejected' for rec in self) and user.has_group(PREFIX+'group_editor')
        if not user.active or not (user.has_group(PREFIX+'group_manager') or correction) or any(rec.company_id not in user.company_ids for rec in self):
            raise AccessError(_('Fitment review activities require a manager authorized for the record company.'))
        return super(FitmentWorkflow, self.with_context(mail_activity_quick_update=True)).activity_schedule(act_type_xmlid, date_deadline, summary, note, activity_user_id_fname, **act_values)

    def action_investigate(self):
        self._manager()
        for rec in self:
            try:
                rec._check_conflicts()
            except ValidationError:
                if not rec.activity_ids.filtered(lambda a:a.summary == 'Investigate conflicting fitment evidence' and a.user_id.id == self.env.uid):
                    rec.activity_schedule('mail.mail_activity_data_todo', user_id=self.env.uid, summary='Investigate conflicting fitment evidence')
            else:
                raise ValidationError(_('No verified overlap requiring investigation was found.'))
        return True
