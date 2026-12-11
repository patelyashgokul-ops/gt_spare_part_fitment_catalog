import logging
from markupsafe import Markup
from psycopg2.errors import SerializationFailure, DeadlockDetected
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from .catalog_base import PREFIX

_logger = logging.getLogger(__name__)


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _website_fitment_service(self):
        self.ensure_one()
        return self.website_id._fitment_service()

    def _website_fitment_validate_product(self, product):
        self.ensure_one()
        service = self._website_fitment_service()
        from odoo.http import request
        if request and request.is_frontend:
            if self.website_id != request.env.website or self != request.cart:
                raise AccessError(_('Cart unavailable.'))
            # Linked products and generated variants must obey the visitor's
            # publication and record rules even when core cart code uses sudo.
            self.website_id.with_user(request.env.user)._fitment_service()._visible_product(product.id)
        selection = None
        if self.fitment_vehicle_config_id:
            selection = service._selection(self.fitment_vehicle_config_id.id, self.fitment_manufacturing_year)
        decision = service._decision(product, selection)
        if decision['conflict'] or decision['state'] == 'incompatible' or (decision['required'] and decision['state'] != 'compatible'):
            raise UserError(service._message('missing' if not selection and decision['required'] else decision['state']))

    def _website_fitment_guard(self):
        """Fresh Phase 3 decisions and approval fingerprints, never stored badges."""
        self.ensure_one()
        if not self.website_id:
            return True
        self._fitment_lock()
        if self.company_id != self.website_id.company_id:
            raise UserError(_('This cart is unavailable on this website.'))
        decisions = self.sudo()._fitment_decisions()
        for line in self.order_line:
            result = decisions.get(line.id)
            if not result:
                continue
            blocked = result['state'] == 'incompatible' or result['blocking_integrity_issue'] or result['reason_code'] in ('INACTIVE_PROFILE', 'INACTIVE_PRODUCT')
            if result['fitment_required'] and result['state'] != 'compatible':
                approved = self.env['gt.fitment.exception'].sudo().search([('order_line_id', '=', line.id), ('state', '=', 'approved')])
                blocked |= len(approved) != 1 or not approved._valid_for(line.sudo(), result)
            if self.fitment_vehicle_config_id and result['state'] == 'unknown' and result['reason_code'] not in ('NO_VERIFIED_MAPPING', 'NO_FITMENT_PROFILE'):
                blocked = True
            if blocked:
                raise UserError(_('Vehicle compatibility needs attention. Review your cart, select a valid vehicle or contact the seller.'))
        return True

    def _cart_add(self, product_id, quantity=1.0, *, uom_id=None, **kwargs):
        if self.website_id:
            self._fitment_lock()
            if quantity > 0:
                self._website_fitment_validate_product(self.env['product.product'].browse(product_id))
        return super()._cart_add(product_id, quantity, uom_id=uom_id, **kwargs)

    def _cart_update_line_quantity(self, line_id, quantity, **kwargs):
        if self.website_id:
            self._fitment_lock()
            line = self.order_line.filtered(lambda l: l.id == line_id)
            if not line:
                raise UserError(_('Cart line unavailable.'))
            if quantity > line.product_uom_qty:
                self._website_fitment_validate_product(line.product_id)
        return super()._cart_update_line_quantity(line_id, quantity, **kwargs)

    def _create_new_cart_line(self, product_id, quantity, uom_id, **kwargs):
        # Verify the actual variant after standard dynamic variant generation.
        with self.env.cr.savepoint():
            line = super()._create_new_cart_line(product_id, quantity, uom_id, **kwargs)
            if self.website_id and line:
                self._website_fitment_validate_product(line.product_id)
            return line

    def _is_cart_ready_for_checkout(self):
        ready = super()._is_cart_ready_for_checkout()
        try:
            self._website_fitment_guard()
        except (UserError, ValidationError):
            self._add_blocking_alert(_('Vehicle compatibility needs attention. Review your cart or contact the seller.'))
            return False
        return ready

    def _is_cart_ready_for_payment(self):
        ready = super()._is_cart_ready_for_payment()
        try:
            self._website_fitment_guard()
        except (UserError, ValidationError):
            self._add_blocking_alert(_('Vehicle compatibility needs attention. Review your cart or contact the seller.'))
            return False
        return ready

    def _website_fitment_summary(self):
        self.ensure_one()
        service = self._website_fitment_service()
        decisions = self.sudo()._fitment_decisions()
        return [{'name': line.product_id.display_name, 'message': service._message(result['state'])}
                for line in self.order_line if (result := decisions.get(line.id))]


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    @api.model_create_multi
    def create(self, vals_list):
        # Also covers the standard sale portal and express-payment entry points.
        # A savepoint removes a rejected new transaction without altering provider results.
        with self.env.cr.savepoint():
            transactions = super().create(vals_list)
            for order in transactions.sale_order_ids.filtered(lambda o: o.website_id and o.state in ('draft', 'sent')):
                order._website_fitment_guard()
            return transactions

    def _check_amount_and_confirm_order(self):
        confirmed = self.env['sale.order']
        for transaction in self:
            blocked = False
            for order in transaction.sale_order_ids.filtered(lambda o: o.website_id and o.state in ('draft', 'sent')):
                try:
                    with self.env.cr.savepoint():
                        order._website_fitment_guard()
                except (SerializationFailure, DeadlockDetected):
                    raise
                except Exception:
                    _logger.warning('Website order %s held for fitment review after payment', order.id, exc_info=True)
                    blocked = True
                    # Keep provider state truthful; an activity is an operational hold,
                    # and the existing confirmation guard prevents stock procurement.
                    summary = _('Paid order requires fitment review')
                    order.sudo().message_post(body=_('Payment result retained. Order confirmation is on hold pending vehicle fitment review.'), subtype_xmlid='mail.mt_note')
                    managers = self.env['res.users'].sudo().search([
                        ('active', '=', True), ('company_ids', 'in', order.company_id.id),
                        ('group_ids', 'in', self.env.ref(PREFIX+'group_manager').id)])
                    for manager in managers:
                        if not order.activity_ids.filtered(lambda a: a.summary == summary and a.user_id == manager):
                            order.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=manager.id, summary=summary,
                                note=_('Payment was received or authorized. The order remains unconfirmed because fitment requires review. Preserve the payment result and resolve the order before fulfillment.'))
            if not blocked:
                confirmed |= super(PaymentTransaction, transaction)._check_amount_and_confirm_order()
        return confirmed

    def _get_status_message(self, *, order=None, **kwargs):
        if order and order.website_id and order.state in ('draft', 'sent') and self.state in ('done', 'authorized'):
            return Markup('<p>%s</p>') % _('Your payment was received or authorized. Your order is not confirmed yet. Contact the seller for assistance with order review.')
        return super()._get_status_message(order=order, **kwargs)
