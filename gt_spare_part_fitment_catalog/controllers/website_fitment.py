import hashlib
import json
from odoo import _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request, route, Controller
from odoo.fields import Domain
from odoo.tools import consteq
from werkzeug.exceptions import NotFound
from odoo.addons.website_sale.controllers.main import WebsiteSale
from odoo.addons.website_sale.controllers.cart import Cart
from odoo.addons.website_sale.controllers.payment import PaymentPortal
from ..models.website_fitment import positive_int

SESSION_KEY = 'gt_fitment_vehicles_v1'


def private_json(data, status=200):
    return request.make_json_response(data, status=status, headers=[('Cache-Control', 'private, no-store')])


def private_render(template, values, status=200):
    return request.render(template, values, status=status, headers=[('Cache-Control', 'private, no-store')])


def service():
    return request.env.website._fitment_service()


def authorized_cart():
    order = request.cart
    if order and (order.website_id != request.env.website or order.company_id != request.env.website.company_id or order.state != 'draft'):
        raise AccessError(_('Cart unavailable.'))
    return order


def recovery_order(identity, token):
    if not isinstance(token, str) or len(token) > 128:
        raise NotFound()
    order = request.env['sale.order'].sudo().search([('id', '=', positive_int(identity)),
        ('website_id', '=', request.env.website.id), ('company_id', '=', request.env.website.company_id.id)], limit=1)
    if not order or not consteq(order.access_token or '', token):
        raise NotFound()
    return order


def session_selection():
    payload = request.session.get(SESSION_KEY, {}).get(str(request.env.website.id))
    if not payload:
        return None
    try:
        if payload.get('version') != 1 or payload.get('company_id') != request.env.website.company_id.id:
            raise ValidationError(_('Vehicle unavailable.'))
        return service()._selection(payload['vehicle_config_id'], payload['manufacturing_year'])
    except (KeyError, TypeError, AccessError, ValidationError):
        save_session(None)
        return None


def save_session(selection):
    payload = dict(request.session.get(SESSION_KEY, {}))
    if selection:
        payload[str(request.env.website.id)] = dict(version=1, company_id=request.env.website.company_id.id,
            vehicle_config_id=selection['vehicle_config_id'], manufacturing_year=selection['manufacturing_year'])
    else:
        payload.pop(str(request.env.website.id), None)
    request.session[SESSION_KEY] = payload


def current_selection():
    order = authorized_cart()
    if order and order.order_line:
        if order.fitment_vehicle_config_id:
            try:
                return service()._selection(order.fitment_vehicle_config_id.id, order.fitment_manufacturing_year)
            except (AccessError, ValidationError):
                return None
        return None
    selected = session_selection()
    if selected:
        return selected
    if not request.env.user._is_public() and request.env.website.fitment_enable_my_garage:
        garage = request.env['gt.fitment.garage'].search([('user_id', '=', request.env.uid), ('website_id', '=', request.env.website.id), ('is_default', '=', True)], limit=1)
        if garage and garage.available:
            return service()._selection(garage.vehicle_config_id.id, garage.manufacturing_year)
    return None


def cart_revision(order):
    if not order:
        return 'empty'
    return hashlib.sha256(json.dumps([order.id, str(order.write_date), order.fitment_vehicle_config_id.id,
        order.fitment_manufacturing_year, [(l.id, l.product_uom_qty) for l in order.order_line]]).encode()).hexdigest()


def apply_selection(selection, expected, apply=False):
    order = authorized_cart()
    if order:
        order._fitment_lock()
        authorized_cart()
    if expected != cart_revision(order):
        raise UserError(_('Your cart changed in another tab. Reload and review the current vehicle.'))
    old = (order.fitment_vehicle_config_id.id, order.fitment_manufacturing_year) if order else (False, 0)
    new = (selection['vehicle_config_id'], selection['manufacturing_year']) if selection else (False, 0)
    if order and order.order_line and old != new and not apply:
        return False
    if order:
        order._check_not_partially_paid()
        if order.get_portal_last_transaction().state in ('pending', 'authorized', 'done'):
            raise UserError(_('Payment is in progress. Contact the seller before changing the vehicle.'))
        vals = {f'fitment_{key}': selection.get(key, False) if selection else False for key in
                ('vehicle_type_id', 'make_id', 'model_id', 'vehicle_config_id', 'manufacturing_year')}
        order.write(vals)
    save_session(selection)
    return True


class FitmentWebsite(Controller):
    @route('/fitment/cart/recover', type='http', auth='public', website=True, methods=['POST'], csrf=True, sitemap=False)
    def recover_cart(self, order_id=None, access_token=None, choice=None, **kw):
        if choice == 'keep':
            return request.redirect('/shop/cart')
        if choice != 'recover':
            raise NotFound()
        recovered = recovery_order(order_id, access_token)
        recovered._fitment_lock()
        if recovered.state != 'draft' or recovered.get_portal_last_transaction().state in ('pending', 'authorized', 'done'):
            raise NotFound()
        recovered._check_not_partially_paid()
        # Explicitly choose a whole cart. Both existing carts and all their products
        # are retained; no line is reassigned between differing fitment contexts.
        request.session['sale_order_id'] = recovered.id
        request.session['website_sale_cart_quantity'] = recovered.cart_quantity
        request.cart = recovered
        try:
            selected = service()._selection(recovered.fitment_vehicle_config_id.id, recovered.fitment_manufacturing_year) if recovered.fitment_vehicle_config_id else None
        except (ValidationError, AccessError):
            selected = None
        save_session(selected)
        return request.redirect('/shop/cart')

    @route('/fitment/options', type='http', auth='public', website=True, methods=['GET'], sitemap=False)
    def options(self, stage='types', **kw):
        try:
            if not request.env.website.fitment_finder_enabled:
                raise ValidationError(_('Vehicle finder unavailable. Contact the seller.'))
            result = service()._options(stage, **{k: kw.get(k) for k in ('type_id', 'make_id', 'model_id', 'year')})
            return request.make_json_response({'options': result})
        except (ValidationError, AccessError):
            return request.make_json_response({'error': _('Vehicle options unavailable. Check your selection.')}, status=400)

    @route('/fitment/vehicle', type='http', auth='public', website=True, methods=['GET'], sitemap=False)
    def vehicle(self, **kw):
        selection = current_selection()
        return private_json({'summary': service()._summary(selection) if selection else '',
                                          'revision': cart_revision(authorized_cart())})

    @route('/fitment/select', type='http', auth='public', website=True, methods=['POST'], csrf=True, sitemap=False)
    def select(self, config_id=None, year=None, revision=None, confirm=None, clear=None, **kw):
        try:
            if not request.env.website.fitment_finder_enabled and not clear:
                raise UserError(_('Contact the seller to select a vehicle.'))
            selected = None if clear == '1' else service()._selection(config_id, year)
            if not apply_selection(selected, revision, confirm == '1'):
                order = authorized_cart()
                results = service()._engine()._evaluate_batch(order.order_line.product_id, selected or {'company_id': request.env.website.company_id.id})
                return private_render('gt_spare_part_fitment_catalog.vehicle_review', {
                    'selection': selected, 'revision': cart_revision(order),
                    'summary': service()._summary(selected) if selected else _('No vehicle selected'),
                    'lines': [{'name': p.display_name, 'message': service()._message(r['state'])} for p, r in zip(order.order_line.product_id, results)]})
            return request.redirect('/my/garage' if kw.get('return_to') == 'garage' else '/shop/cart' if authorized_cart() else '/shop')
        except (AccessError, UserError, ValidationError):
            return request.render('gt_spare_part_fitment_catalog.fitment_error', {'message': _('The vehicle or cart changed. Reload and choose a valid vehicle, or contact the seller.')}, status=400)

    @route('/fitment/status', type='http', auth='public', website=True, methods=['GET'], sitemap=False)
    def status(self, product_id=None, **kw):
        try:
            product = service()._visible_product(product_id)
            selected = current_selection()
            decision = service()._decision(product, selected)
            state = 'missing' if not selected and decision['required'] else decision['state']
            return private_json({'state': state, 'message': service()._message(state),
                'summary': service()._summary(selected) if selected else ''})
        except (AccessError, UserError, ValidationError):
            return private_json({'error': _('Compatibility unavailable. Contact the seller.')}, status=404)

    @route('/my/garage', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def garage(self, **kw):
        if not request.env.website.fitment_enable_my_garage:
            raise NotFound()
        records = request.env['gt.fitment.garage'].with_context(active_test=False).search([
            ('user_id', '=', request.env.uid), ('website_id', '=', request.env.website.id), ('company_id', '=', request.env.website.company_id.id)])
        return private_render('gt_spare_part_fitment_catalog.garage', {'garages': records, 'page_name': 'garage'})

    @route('/my/garage/save', type='http', auth='user', website=True, methods=['POST'], csrf=True, sitemap=False)
    def garage_save(self, garage_id=None, action='save', nickname='', config_id=None, year=None, revision=None, confirm=None, **kw):
        try:
            if not request.env.website.fitment_enable_my_garage:
                raise AccessError(_('Garage unavailable.'))
            Garage = request.env['gt.fitment.garage'].with_context(active_test=False)
            rec = Garage
            if garage_id:
                rec = Garage.search([('id', '=', positive_int(garage_id)), ('user_id', '=', request.env.uid),
                    ('website_id', '=', request.env.website.id), ('company_id', '=', request.env.website.company_id.id)], limit=1)
                if not rec:
                    raise AccessError(_('Garage vehicle unavailable.'))
            if action == 'save':
                selected = service()._selection(config_id, year) if config_id else current_selection()
                if not selected:
                    raise ValidationError(_('Select a vehicle first.'))
                vals = dict(nickname=nickname, vehicle_config_id=selected['vehicle_config_id'], manufacturing_year=selected['manufacturing_year'])
                if rec:
                    rec.write(vals)
                else:
                    Garage.create(dict(vals, website_id=request.env.website.id))
            elif not rec:
                raise AccessError(_('Garage vehicle unavailable.'))
            elif action == 'archive':
                rec.write({'active': False})
            elif action == 'restore':
                rec.write({'active': True})
            elif action == 'default':
                rec.write({'is_default': True})
            elif action == 'rename':
                rec.write({'nickname': nickname})
            elif action == 'select' and rec.active:
                return self.select(config_id=rec.vehicle_config_id.id, year=rec.manufacturing_year,
                                   revision=revision, confirm=confirm)
            else:
                raise ValidationError(_('Invalid garage action.'))
            return request.redirect('/my/garage')
        except (AccessError, UserError, ValidationError):
            return request.render('gt_spare_part_fitment_catalog.fitment_error', {'message': _('Unable to update this saved vehicle. Check for a duplicate or unavailable configuration.')}, status=400)


class Shop(WebsiteSale):
    def _add_search_subdomains_hook(self, search):
        base = super()._add_search_subdomains_hook(search)
        extra = service()._reference_domain(search) if request.env.website.fitment_show_reference_search else Domain.FALSE
        return Domain.OR([base, extra]) if base else extra

    def _get_shop_domain(self, *args, **kwargs):
        domain = Domain(super()._get_shop_domain(*args, **kwargs))
        if request.httprequest.args.get('compatible', '1' if request.env.website.fitment_default_compatible_filter else '0') == '1':
            domain &= service()._compatible_domain(current_selection())
        return domain

    def _shop_get_query_url_kwargs(self, *args, **kwargs):
        return dict(super()._shop_get_query_url_kwargs(*args, **kwargs), compatible=request.httprequest.args.get('compatible'))


class FitmentCart(Cart):
    @route()
    def add_to_cart(self, product_template_id, product_id, quantity, **kwargs):
        # Preflight before standard code creates a cart. Standard route still handles
        # quantity/UoM/prices/custom attributes; model hook also checks linked variants.
        product = service()._visible_product(product_id)
        selected = current_selection()
        decision = service()._decision(product, selected)
        if decision['conflict'] or decision['state'] == 'incompatible' or (decision['required'] and decision['state'] != 'compatible'):
            raise UserError(service()._message('missing' if not selected and decision['required'] else decision['state']))
        with request.env.cr.savepoint():
            order = authorized_cart() or request.env.website._create_cart()
            if not order.order_line and selected:
                order.write({f'fitment_{k}': selected[k] for k in ('vehicle_type_id', 'make_id', 'model_id', 'vehicle_config_id', 'manufacturing_year')})
            return super().add_to_cart(product_template_id, product_id, quantity, **kwargs)

    @route()
    def cart(self, id=None, access_token=None, **post):
        # The standard token grants recovery access, but never permission to merge
        # different vehicles or websites. Cancel/review through explicit cart actions.
        if id and access_token:
            abandoned = recovery_order(id, access_token)
            current = authorized_cart()
            if current and current != abandoned and abandoned.order_line and (
                current.fitment_vehicle_config_id != abandoned.fitment_vehicle_config_id or
                current.fitment_manufacturing_year != abandoned.fitment_manufacturing_year):
                return private_render('gt_spare_part_fitment_catalog.cart_recovery_choice',
                    {'recovered_order_id': abandoned.id, 'recovered_token': access_token}, status=409)
        return super().cart(id=id, access_token=access_token, **post)


class FitmentPayment(PaymentPortal):
    @route()
    def shop_payment_transaction(self, order_id, access_token, amount=None, **kwargs):
        order = self._document_check_access('sale.order', order_id, access_token)
        if order.website_id != request.env.website or order.company_id != request.env.website.company_id:
            raise AccessError(_('Order unavailable.'))
        order._website_fitment_guard()
        return super().shop_payment_transaction(order_id, access_token, amount=amount, **kwargs)
