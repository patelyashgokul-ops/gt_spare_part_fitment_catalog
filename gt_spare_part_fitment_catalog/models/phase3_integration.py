from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from .catalog_base import PREFIX


class Finder(models.TransientModel):
    _inherit = 'gt.fitment.finder.wizard'
    sale_order_id = fields.Many2one('sale.order')

    def _owner(self):
        super()._owner()
        for wizard in self.filtered('sale_order_id'):
            wizard.sale_order_id.check_access('write')
            if wizard.sale_order_id.company_id != wizard.company_id:
                raise AccessError(_('Finder and quotation companies must match.'))


class FinderResult(models.TransientModel):
    _inherit = 'gt.fitment.finder.result'

    def action_add_to_quotation(self):
        self._authorize()
        order = self.wizard_id.sale_order_id
        if not order:
            raise UserError(_('Open this finder from a quotation.'))
        order._fitment_lock()
        if order.state not in ('draft', 'sent') or order.company_id != self.company_id:
            raise UserError(_('Choose an editable quotation in the same company.'))
        decision = self.env['gt.fitment.engine']._evaluate(self.product_id, order._fitment_selection())
        if decision['state'] != 'compatible' or decision['blocking_integrity_issue']:
            raise UserError(_('Only currently verified compatible products can be added from the finder.'))
        self.env['sale.order.line'].create({'order_id': order.id, 'product_id': self.product_id.id, 'product_uom_qty': 1})
        return {'type': 'ir.actions.act_window', 'res_model': 'sale.order', 'res_id': order.id, 'view_mode': 'form'}


class PrivateFiles(models.Model):
    _inherit = 'ir.attachment'

    def _phase3_file_check(self, values=None, mutate=False):
        values = values or {}
        for record in self:
            old_model = record.res_model
            target_model = values.get('res_model', old_model)
            for model, record_id in {(old_model, record.res_id), (target_model, values.get('res_id', record.res_id))}:
                if model not in ('gt.fitment.import.batch', 'gt.fitment.exception'):
                    continue
                parent = self.env[model].browse(record_id).exists()
                parent.check_access('write' if mutate else 'read')
                if not parent or values.get('company_id', record.company_id.id) != parent.company_id.id:
                    raise AccessError(_('Private file company and parent must match.'))
                if values.get('public', record.public) or values.get('access_token', record.access_token):
                    raise AccessError(_('Catalog import and exception files must remain private and token-free.'))
                if mutate:
                    if model == 'gt.fitment.import.batch':
                        parent._authorize()
                        raise AccessError(_('Original import files are immutable. Upload a new batch.'))
                    parent._authorize()
                    if values.get('res_model', record.res_model) != record.res_model or values.get('res_id', record.res_id) != record.res_id or values.get('company_id', record.company_id.id) != record.company_id.id:
                        raise AccessError(_('Exception evidence cannot be reassigned to another parent or company.'))
                    if parent.state != 'requested':
                        raise AccessError(_('Reviewed exception evidence is immutable.'))

    def check_access(self, operation):
        answer = super().check_access(operation)
        self._phase3_file_check()
        return answer

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [self._add_missing_default_values(dict(v)) for v in vals_list]
        for vals in vals_list:
            model = vals.get('res_model')
            if model not in ('gt.fitment.import.batch', 'gt.fitment.exception'):
                continue
            parent = self.env[model].browse(vals.get('res_id')).exists()
            parent.check_access('write')
            if not parent:
                raise AccessError(_('An authorized parent record is required.'))
            parent._authorize()
            if model == 'gt.fitment.import.batch' and (parent.state != 'draft' or parent.file_attachment_id):
                raise AccessError(_('An import has exactly one original file.'))
            if model == 'gt.fitment.exception' and parent.state != 'requested':
                raise AccessError(_('Attach evidence only to pending requests.'))
        records = super().create(vals_list)
        records._phase3_file_check()
        return records

    def write(self, vals):
        self._phase3_file_check(vals, mutate=True)
        return super().write(vals)

    def unlink(self):
        if any(r.res_model in ('gt.fitment.import.batch', 'gt.fitment.exception') for r in self):
            raise AccessError(_('Import and exception files are retained for audit.'))
        return super().unlink()


class ExceptionActivity(models.Model):
    _inherit = 'mail.activity'

    @api.constrains('res_model_id', 'res_id', 'user_id')
    def _exception_recipient(self):
        for activity in self.filtered(lambda a: a.res_model == 'gt.fitment.exception'):
            exception = self.env['gt.fitment.exception'].browse(activity.res_id).exists()
            exception.check_access('read')
            user = activity.user_id
            correction = exception.state in ('rejected', 'invalidated') and user == exception.requested_by_id
            if not exception or not user.active or exception.company_id not in user.company_ids or (not correction and (not user.has_group(PREFIX+'group_manager') or user == exception.requested_by_id)):
                raise AccessError(_('Assign exception activities only to an authorized independent reviewer or requester for corrections.'))
            exception.order_id.with_user(user).check_access('write')


class Profile(models.Model):
    _inherit = ['gt.fitment.part.profile', 'mail.thread']
    _name = 'gt.fitment.part.profile'
    fitment_required = fields.Boolean(default=False, tracking=True, help='Require vehicle fitment validation under company policy. Verified negative applicability always blocks.')

    def write(self, vals):
        if {'fitment_required', 'active'} & vals.keys() and not self.env.su and not self.env.user.has_group(PREFIX+'group_manager'):
            raise AccessError(_('Only a Fitment Manager may change profile requirements or archive profiles.'))
        return super().write(vals)
