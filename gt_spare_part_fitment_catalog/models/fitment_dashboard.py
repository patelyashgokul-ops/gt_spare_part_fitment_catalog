"""Live company intelligence. All source searches run with the caller's rules.

Coverage is a current-state review metric, never a guarantee of vehicle coverage.
Requests fail explicitly at safety limits rather than returning partial totals.
"""
import csv
import io
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta

import pytz
from dateutil.relativedelta import relativedelta
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from .catalog_base import PREFIX
from .fitment_import import safe_cell


class FitmentDashboard(models.AbstractModel):
    _name = 'gt.fitment.dashboard'
    _description = 'Company Fitment Intelligence'
    _MAX_ROWS = 250000

    def _scope(self, filters=None):
        if not self.env.user.active or not self.env.user.has_group(PREFIX + 'group_user') or self.env.user.share:
            raise AccessError(_('Internal fitment access is required.'))
        if filters is not None and not isinstance(filters, dict):
            raise ValidationError(_('Invalid dashboard filters.'))
        f = dict(filters or {})
        if set(f) - {'company_id', 'period', 'date_from', 'date_to', 'category_id', 'make_id', 'offset'}:
            raise ValidationError(_('Unsupported dashboard filter.'))
        company = f.setdefault('company_id', self.env.company.id)
        if type(company) is not int or company not in self.env.user.company_ids.ids or company not in self.env.companies.ids:
            raise AccessError(_('Choose an authorized operating company.'))
        for key, model in [('category_id', 'product.category'), ('make_id', 'gt.fitment.vehicle.make')]:
            value = f.get(key)
            if value:
                if type(value) is not int:
                    raise ValidationError(_('Filter identities must be integers.'))
                record = self.env[model].browse(value).exists()
                record.check_access('read')
                if not record or key == 'make_id' and record.company_id.id != company:
                    raise ValidationError(_('Invalid catalog filter.'))
        offset = f.setdefault('offset', 0)
        if type(offset) is not int or not 0 <= offset <= 10000:
            raise ValidationError(_('Invalid report page.'))
        service = self.with_context(allowed_company_ids=[company], active_test=True)
        start, end = service._period(f)
        return service, f, start, end

    def _period(self, f):
        today = fields.Date.context_today(self)
        month = today.replace(day=1)
        period = f.setdefault('period', 'month')
        ranges = {
            'today': (today, today), '7days': (today-timedelta(days=6), today),
            'month': (month, today), 'last_month': (month-relativedelta(months=1), month-timedelta(days=1)),
            'quarter': (today.replace(month=((today.month-1)//3)*3+1, day=1), today),
            'year': (today.replace(month=1, day=1), today),
        }
        if not isinstance(period, str):
            raise ValidationError(_('Unsupported reporting period.'))
        if period == 'custom':
            if any(not isinstance(f.get(key), str) or len(f[key]) != 10 for key in ('date_from', 'date_to')):
                raise ValidationError(_('Use YYYY-MM-DD dates.'))
            try:
                start, end = (fields.Date.to_date(f.get(k)) for k in ('date_from', 'date_to'))
            except (ValueError, TypeError):
                raise ValidationError(_('Choose valid reporting dates.')) from None
            if not start or not end or start.year < 2 or end.year >= 9999 or start > end or (end-start).days > 730:
                raise ValidationError(_('Use an ordered reporting range of at most 731 days.'))
        elif period in ranges:
            start, end = ranges[period]
        else:
            raise ValidationError(_('Unsupported reporting period.'))
        try:
            zone = pytz.timezone(self.env.context.get('tz') or self.env.user.tz or 'UTC')
        except pytz.UnknownTimeZoneError:
            raise ValidationError(_('Invalid reporting timezone.')) from None
        f.update(date_from=str(start), date_to=str(end))
        def utc(day):
            return zone.localize(datetime.combine(day, time.min), is_dst=False).astimezone(pytz.UTC).replace(tzinfo=None)
        return utc(start), utc(end+timedelta(days=1))

    def _bounded(self, model, domain, **kwargs):
        records = self.env[model].search(domain, limit=self._MAX_ROWS+1, **kwargs)
        if len(records) > self._MAX_ROWS:
            raise ValidationError(_('Report exceeds the safety limit. Narrow the catalog filters.'))
        return records

    def _catalog(self, f, only_profiles=None):
        company = f['company_id']
        products = [('active', '=', True), ('company_id', 'in', [False, company]),
                    ('fitment_profile_ids', 'any', [('company_id', '=', company), ('active', '=', True)])]
        if f.get('category_id'):
            products += [('categ_id', 'child_of', f['category_id'])]
        if only_profiles is not None:
            products += [('fitment_profile_ids', 'any', [('id', 'in', only_profiles), ('company_id', '=', company)])]
        # Explicit product search intersects product record rules; a related-field
        # domain alone does not enforce the related model's access policy.
        product_ids = self._bounded('product.product', products).ids
        profiles = self._bounded('gt.fitment.part.profile', [('company_id', '=', company), ('product_id', 'in', product_ids)])
        kinds = self._bounded('gt.fitment.vehicle.type', [('company_id', '=', company)])
        makes = self._bounded('gt.fitment.vehicle.make', [('company_id', '=', company)])
        models_ = self._bounded('gt.fitment.vehicle.model', [('company_id', '=', company), ('make_id', 'in', makes.ids), ('vehicle_type_id', 'in', kinds.ids)])
        vehicles = self._bounded('gt.fitment.vehicle.config', [('company_id', '=', company), ('model_id', 'in', models_.ids)])
        valid_vehicles = {v.id: v for v in vehicles if v.vehicle_type_id in kinds and v.make_id in makes and v.year_from <= v.year_to}
        mappings = self.with_context(active_test=False)._bounded('gt.fitment.mapping', [('company_id', '=', company), ('profile_id', 'in', profiles.ids)])
        kind_ids = set(kinds.ids)
        def valid(m):
            if not m.active or m.vehicle_type_id.id not in kind_ids or not 1886 <= m.year_from <= m.year_to <= 2100:
                return False
            if m.scope_type == 'universal':
                return not m.vehicle_config_id
            v = valid_vehicles.get(m.vehicle_config_id.id)
            return bool(v and v.vehicle_type_id == m.vehicle_type_id and v.year_from <= m.year_from <= m.year_to <= v.year_to)
        valid_ids = {m.id for m in mappings if valid(m)}
        # Prefix maxima provide O(log n) overlap checks against the opposite sign.
        # Universal ranges overlap any exact configuration of the same type.
        ranges = defaultdict(list)
        for m in mappings:
            if m.id in valid_ids and m.verification_state == 'verified':
                key = (m.profile_id.id, m.vehicle_type_id.id, m.applicability)
                ranges[key + (m.vehicle_config_id.id or 0,)].append((m.year_from, m.year_to))
                ranges[key + (-1,)].append((m.year_from, m.year_to))
        indexes = {}
        for key, values in ranges.items():
            values.sort()
            maximum = 0
            ends = []
            for _, end in values:
                maximum = max(maximum, end)
                ends.append(maximum)
            indexes[key] = ([v[0] for v in values], ends)
        conflicts, usable = set(), set()
        for m in mappings:
            if m.id not in valid_ids or m.verification_state != 'verified':
                continue
            opposite = 'incompatible' if m.applicability == 'compatible' else 'compatible'
            base = (m.profile_id.id, m.vehicle_type_id.id, opposite)
            scopes = [-1] if m.scope_type == 'universal' else [0, m.vehicle_config_id.id]
            conflict = False
            for scope in scopes:
                starts, ends = indexes.get(base + (scope,), ([], []))
                pos = bisect_right(starts, m.year_to)-1
                conflict |= pos >= 0 and ends[pos] >= m.year_from
            if conflict:
                conflicts.add(m.id)
            elif m.verified_by_id and m.verified_at:
                usable.add(m.id)
        if f.get('make_id'):
            # Make filtering selects explicitly mapped variants. Universal scope
            # is never attributed to every manufacturer.
            selected = {m.profile_id.id for m in mappings if m.id in valid_ids and m.scope_type == 'exact' and m.vehicle_config_id.make_id.id == f['make_id']}
            profiles = profiles.filtered(lambda p: p.id in selected)
            mappings = mappings.filtered(lambda m: m.profile_id.id in selected and m.scope_type == 'exact' and m.vehicle_config_id.make_id.id == f['make_id'])
            makes = makes.filtered(lambda r: r.id == f['make_id'])
            models_ = models_.filtered(lambda r: r.make_id.id == f['make_id'])
            vehicles = vehicles.filtered(lambda r: r.make_id.id == f['make_id'])
        positive = {m.profile_id.id for m in mappings if m.id in usable and m.applicability == 'compatible'}
        return dict(profiles=profiles, mappings=mappings, positive=positive, usable=usable, conflicts=conflicts,
                    valid=valid_ids, makes=makes, models=models_, vehicles=vehicles)

    def _rights(self):
        return dict(editor=self.env.user.has_group(PREFIX+'group_editor'), manager=self.env.user.has_group(PREFIX+'group_manager'),
                    sales=self.env['sale.order'].has_access('read') and self.env['gt.fitment.sale.snapshot'].has_access('read'),
                    payment=self.env['sale.order'].has_access('read')
                    and self.env['sale.order'].has_field_access(self.env['sale.order']._fields['transaction_ids'], 'read')
                    and self.env['payment.transaction'].has_access('read'))

    def _events(self, model, f, field, start, end, extra=None):
        domain = [('company_id', '=', f['company_id']), (field, '>=', start), (field, '<', end)] + (extra or [])
        if model in ('gt.fitment.sale.snapshot', 'gt.fitment.history', 'gt.fitment.exception'):
            domain += [('product_id', 'access', 'read')]
            if f.get('category_id'):
                domain += [('product_id.categ_id', 'child_of', f['category_id'])]
        if model in ('gt.fitment.sale.snapshot', 'gt.fitment.exception'):
            domain += [('order_id.company_id', '=', f['company_id']), ('order_id', 'access', 'read')]
        if f.get('make_id') and model == 'gt.fitment.exception':
            domain += [('vehicle_config_id.make_id', '=', f['make_id'])]
        return domain

    def _coverage_rows(self, data, by):
        rows = {}
        def row(record):
            return rows.setdefault(record.id, dict(id=record.id, name=record.display_name, profiles=set(), positive=set(), required=set(), draft=0, negative=0, verified=0))
        if by == 'category':
            for p in data['profiles']:
                r = row(p.product_id.categ_id)
                r['profiles'].add(p.id)
                if p.fitment_required:
                    r['required'].add(p.id)
                if p.id in data['positive']:
                    r['positive'].add(p.id)
        for m in data['mappings']:
            if by == 'manufacturer':
                if m.id not in data['valid'] or m.scope_type != 'exact':
                    continue
                r = row(m.vehicle_config_id.make_id)
                r['profiles'].add(m.profile_id.id)
            else:
                r = row(m.product_id.categ_id)
            if m.active and m.verification_state == 'draft':
                r['draft'] += 1
            if m.id in data['usable']:
                if m.applicability == 'compatible':
                    r['positive'].add(m.profile_id.id)
                    r['verified'] += 1
                else:
                    r['negative'] += 1
        result = []
        for r in rows.values():
            r.update(managed=len(r.pop('profiles')), covered=len(r.pop('positive')), fitment_required=len(r.pop('required')))
            r.update(uncovered=r['managed']-r['covered'], coverage=100*r['covered']/r['managed'] if r['managed'] else None)
            result.append(r)
        return sorted(result, key=lambda r: (r['name'], r['id']))

    @api.model
    def get_options(self, company_id=None):
        service, f, start, end = self._scope({'company_id': company_id or self.env.company.id})
        return dict(companies=[dict(id=c.id, name=c.display_name) for c in self.env.companies if c in self.env.user.company_ids],
                    categories=service.env['product.category'].search_read([], ['display_name'], limit=100, order='complete_name'),
                    makes=service.env['gt.fitment.vehicle.make'].search_read([('company_id','=',f['company_id'])], ['display_name'], limit=100, order='name'))

    @api.model
    def get_dashboard(self, filters=None):
        service, f, start, end = self._scope(filters)
        return service._dashboard(f, start, end)

    def _dashboard(self, f, start, end):
        d = self._catalog(f)
        rights = self._rights()
        profiles, mappings = d['profiles'], d['mappings']
        counts = dict(managed=len(profiles), required=len(profiles.filtered('fitment_required')), covered=len(d['positive']),
                      uncovered=len(profiles)-len(d['positive']), makes=len(d['makes']), models=len(d['models']), configurations=len(d['vehicles']),
                      verified=len(set(mappings.ids) & d['usable']))
        if rights['editor']:
            counts.update(pending=len(mappings.filtered(lambda m: m.active and m.verification_state == 'draft')),
                          revisions=len(mappings.filtered(lambda m: m.active and m.verification_state == 'draft' and m.revision_of_id)))
        result = dict(company_id=f['company_id'], filters=f, rights=rights, counts=counts,
                      coverage=100*counts['covered']/counts['managed'] if counts['managed'] else None,
                      refreshed_at=fields.Datetime.to_string(fields.Datetime.now()),
                      interval=dict(start=fields.Datetime.to_string(start), end=fields.Datetime.to_string(end)),
                      manufacturers=self._coverage_rows(d, 'manufacturer')[f['offset']:f['offset']+20],
                      categories=self._coverage_rows(d, 'category')[f['offset']:f['offset']+20])
        if rights['editor']:
            drafts = mappings.filtered(lambda m: m.active and m.verification_state == 'draft')
            ages = [(fields.Datetime.now()-m.create_date).total_seconds()/86400 for m in drafts if m.create_date]
            result['review_aging'] = [sum(low <= age < high for age in ages) for low, high in [(0,3),(3,8),(8,15),(15,31),(31,float('inf'))]]
            domain = self._events('gt.fitment.history', f, 'performed_at', start, end)
            result['history'] = dict(self.env['gt.fitment.history']._read_group(domain, ['event_type'], ['__count']))
            # Import date filters use their real event timestamp independently.
            batches = self.env['gt.fitment.import.batch']
            result['imports'] = dict(batches._read_group(self._events(batches._name, f, 'uploaded_at', start, end), ['state'], ['__count']))
            applied = self._events(batches._name, f, 'applied_at', start, end, [('state', '=', 'applied')])
            result['imports_applied'] = batches._read_group(applied, [], ['__count', 'total_rows:sum', 'created_records_count:sum', 'skipped_rows:sum'])[0]
            validated = self._events(batches._name, f, 'validated_at', start, end, [('error_rows', '=', 0)])
            result['imports_validated'] = batches.search_count(validated)
            upload = self._events(batches._name, f, 'uploaded_at', start, end)
            result['import_rows'] = batches._read_group(upload, [], ['total_rows:sum', 'valid_rows:sum', 'warning_rows:sum', 'duplicate_rows:sum', 'error_rows:sum'])[0]
            result['import_executions'] = dict(self.env['gt.fitment.import.line']._read_group(
                [('batch_id', 'any', applied), ('company_id', '=', f['company_id'])], ['execution_state'], ['__count']))
        if rights['sales']:
            domain = self._events('gt.fitment.sale.snapshot', f, 'confirmed_at', start, end)
            snapshots = self._bounded('gt.fitment.sale.snapshot', domain)
            # History identities stay in decision_snapshot. Do not join mutable
            # vehicle masters to reinterpret old confirmation decisions.
            legacy_unclassified = 0
            if f.get('make_id'):
                legacy_unclassified = len(snapshots.filtered(lambda s: not s.decision_snapshot.get('make_id')))
                snapshots = snapshots.filtered(lambda s: s.decision_snapshot.get('make_id') == f['make_id'])
            relevant = snapshots.filtered(lambda s: s.fitment_result != 'not_required')
            result['sales'] = dict(lines=len(relevant), orders=len(relevant.order_id), products=len(relevant.product_id),
                events=len(set(relevant.mapped('confirmation_event_reference'))),
                compatible=len(relevant.filtered(lambda s: s.fitment_result == 'compatible' and not s.exception_reference)),
                exceptions=len(relevant.filtered('exception_reference')),
                vehicles=len({s.decision_snapshot.get('vehicle') for s in relevant if s.decision_snapshot.get('vehicle')}),
                legacy_manufacturer_unclassified=legacy_unclassified)
            days = (fields.Date.to_date(f['date_to'])-fields.Date.to_date(f['date_from'])).days+1
            grouping = 'day' if days <= 31 else 'week' if days <= 180 else 'month'
            def bucket(dt):
                day = fields.Datetime.context_timestamp(self, dt).date()
                return day if grouping == 'day' else day-timedelta(days=day.weekday()) if grouping == 'week' else day.replace(day=1)
            series = {}
            day = fields.Date.to_date(f['date_from'])
            day = day if grouping == 'day' else day-timedelta(days=day.weekday()) if grouping == 'week' else day.replace(day=1)
            final = fields.Date.to_date(f['date_to'])
            while day <= final:
                series[str(day)] = dict(period=str(day), compatible=0, exceptions=0)
                day += relativedelta(months=1) if grouping == 'month' else timedelta(days=7 if grouping == 'week' else 1)
            for snapshot in relevant:
                key = str(bucket(snapshot.confirmed_at))
                if key in series and (snapshot.exception_reference or snapshot.fitment_result == 'compatible'):
                    series[key]['exceptions' if snapshot.exception_reference else 'compatible'] += 1
            result['sales_series'] = list(series.values())
            result['sales_grouping'] = grouping
            domain = self._events('gt.fitment.exception', f, 'requested_at', datetime(1900, 1, 1), datetime(2200, 1, 1))
            exceptions = self._bounded('gt.fitment.exception', domain)
            pending = exceptions.filtered(lambda e: e.state == 'requested')
            ages = [(fields.Datetime.now()-e.requested_at).total_seconds()/3600 for e in pending if e.requested_at]
            result['exceptions'] = dict(states=dict(Counter(exceptions.mapped('state'))), pending=len(pending),
                oldest_hours=max(ages) if ages else None, average_hours=sum(ages)/len(ages) if ages else None,
                aging=[sum(low <= age < high for age in ages) for low, high in [(0,24),(24,72),(72,192),(192,360),(360,float('inf'))]],
                approved_in_period=len(exceptions.filtered(lambda e: e.approved_at and start <= e.approved_at < end)),
                rejected_in_period=len(exceptions.filtered(lambda e: e.rejected_at and start <= e.rejected_at < end)),
                invalidations=dict(Counter(e.invalidation_reason or _('Unclassified') for e in exceptions if e.invalidated_at and start <= e.invalidated_at < end)))
            turnaround = [(e.approved_at-e.requested_at).total_seconds()/3600 for e in exceptions if e.approved_at and e.requested_at and start <= e.approved_at < end and e.approved_at >= e.requested_at]
            result['exceptions']['approval_turnaround_hours'] = sum(turnaround)/len(turnaround) if turnaround else None
            result['exceptions']['pending_by_requester'] = dict(Counter(e.requested_by_id.id for e in pending))
            result['exceptions']['pending_by_category'] = dict(Counter(e.product_id.categ_id.id for e in pending))
            counts['exceptions'] = len(pending)
        if rights['payment']:
            holds = self._payment_holds(f)
            counts['payment_holds'] = len(holds)
        return result

    def _payment_holds(self, f):
        if not self._rights()['payment']:
            raise AccessError(_('Payment and sales read access are required.'))
        tx_domain = [('company_id', '=', f['company_id']), ('state', 'in', ['done', 'authorized'])]
        domain = [('company_id', '=', f['company_id']), ('state', 'in', ['draft', 'sent']), ('website_id', '!=', False),
                  ('transaction_ids', 'any', tx_domain), ('activity_ids.summary', 'in', [_('Paid order requires fitment review'), 'Paid order requires fitment review'])]
        if f.get('category_id'):
            domain += [('order_line', 'any', [('product_id', 'access', 'read'), ('product_id.categ_id', 'child_of', f['category_id'])])]
        if f.get('make_id'):
            domain += [('fitment_vehicle_config_id.make_id', '=', f['make_id'])]
        return self._bounded('sale.order', domain)

    def _report(self, key, f, start, end):
        rights = self._rights()
        profile_keys = {'managed', 'required', 'covered', 'uncovered', 'missing', 'category', 'manufacturer'}
        mapping_keys = {'verified', 'pending', 'revisions', 'evidence', 'rejected'}
        if key in profile_keys | mapping_keys:
            if key in {'pending', 'revisions', 'evidence', 'rejected'} and not rights['editor']:
                raise AccessError(_('Catalog reviewer access is required.'))
            d = self._catalog(f)
            if key in profile_keys:
                records = d['profiles']
                if key == 'category' and f.get('category_id'):
                    records = records.filtered(lambda p: p.product_id.categ_id.id == f['category_id'])
                if key in {'covered', 'uncovered', 'missing'}:
                    records = records.filtered(lambda p: (p.id in d['positive']) == (key == 'covered'))
                if key in {'required', 'missing'}:
                    records = records.filtered('fitment_required')
                return records
            records = d['mappings'].filtered(lambda m: m.active)
            if key == 'verified':
                return records.filtered(lambda m: m.id in d['usable'])
            if key == 'rejected':
                return records.filtered(lambda m: m.verification_state == 'rejected')
            records = records.filtered(lambda m: m.verification_state == 'draft')
            if key == 'revisions':
                return records.filtered('revision_of_id')
            if key == 'evidence':
                missing = self.env['gt.fitment.mapping']
                for record in records:
                    try:
                        record._validate_evidence()
                    except (ValidationError, AccessError):
                        missing |= record
                return missing
            return records
        if key in {'makes', 'models', 'configurations'}:
            return self._catalog(f)[{'makes':'makes','models':'models','configurations':'vehicles'}[key]]
        if key in {'sales', 'exceptions', 'exception_history', 'payment_holds'}:
            if not rights['sales'] and key != 'payment_holds':
                raise AccessError(_('Sales reporting access is required.'))
            if key == 'payment_holds':
                return self._payment_holds(f)
            model, field = ('gt.fitment.sale.snapshot', 'confirmed_at') if key == 'sales' else ('gt.fitment.exception', 'requested_at')
            if key != 'sales':
                start, end = datetime(1900,1,1), datetime(2200,1,1)
            records = self._bounded(model, self._events(model, f, field, start, end, [('state', '=', 'requested')] if key == 'exceptions' else []))
            if key == 'sales':
                records = records.filtered(lambda s: s.fitment_result != 'not_required' and (not f.get('make_id') or s.decision_snapshot.get('make_id') == f['make_id']))
            return records
        if key in {'imports', 'import_failures', 'history'}:
            if not rights['editor']:
                raise AccessError(_('Catalog reviewer access is required.'))
            model, field = ('gt.fitment.history','performed_at') if key == 'history' else ('gt.fitment.import.batch','uploaded_at')
            extra = [('state','in',['validation_failed','execution_failed'])] if key == 'import_failures' else []
            return self._bounded(model, self._events(model, f, field, start, end, extra))
        raise ValidationError(_('Unsupported report action.'))

    @api.model
    def drill_down(self, key, filters=None):
        service, f, start, end = self._scope(filters)
        if not isinstance(key, str):
            raise ValidationError(_('Invalid report.'))
        records = service._report(key, f, start, end)
        records.check_access('read')
        prefix = 'gt_spare_part_fitment_catalog.'
        report_views = {'gt.fitment.part.profile': 'profile', 'gt.fitment.mapping': 'mapping', 'gt.fitment.exception': 'exception',
                        'gt.fitment.history': 'history', 'gt.fitment.import.batch': 'import', 'gt.fitment.sale.snapshot': 'snapshot'}
        report = report_views.get(records._name)
        list_view = self.env.ref(prefix+report+'_report_list', raise_if_not_found=False) if report else False
        if key == 'payment_holds':
            list_view = self.env.ref(prefix+'payment_hold_report_list')
        search_view = self.env.ref(prefix+report+'_report_search', raise_if_not_found=False) if report else False
        views = [(list_view.id if list_view else False, 'list'), (False, 'form')]
        if report in {'profile', 'exception', 'history', 'import', 'snapshot'}:
            views += [(self.env.ref(prefix+report+'_report_'+kind).id, kind) for kind in ('graph', 'pivot')]
        return dict(type='ir.actions.act_window', name=_('Fitment Intelligence'), res_model=records._name,
                    view_mode=','.join(v[1] for v in views), views=views, search_view_id=search_view.id if search_view else False, domain=[('id', 'in', records.ids)],
                    context=dict(allowed_company_ids=[f['company_id']], fitment_report_make=f.get('make_id') or False,
                                 active_test=False, create=False, delete=False))

    @api.model
    def export_report(self, key, filters=None):
        service, f, start, end = self._scope(filters)
        if not isinstance(key, str) or key not in {'managed', 'uncovered', 'missing', 'category', 'manufacturer'}:
            raise ValidationError(_('Choose a catalog coverage report for CSV export.'))
        d = service._catalog(f)
        out = io.StringIO(newline='')
        writer = csv.writer(out)
        if key in {'category', 'manufacturer'}:
            writer.writerow(['Name', 'Managed variants', 'Covered variants', 'Uncovered variants', 'Coverage percent'])
            rows = service._coverage_rows(d, key)
            if len(rows) > 5000:
                raise ValidationError(_('Narrow the export to 5,000 groups or fewer.'))
            for r in rows:
                writer.writerow([safe_cell(r['name']), r['managed'], r['covered'], r['uncovered'], r['coverage']])
        else:
            records = d['profiles']
            if key != 'managed':
                records = records.filtered(lambda p: p.id not in d['positive'] and (key != 'missing' or p.fitment_required))
            if len(records) > 5000:
                raise ValidationError(_('CSV exports are limited to 5,000 variants. Narrow the filters.'))
            writer.writerow(['Product', 'SKU', 'Company', 'Category', 'Fitment required', 'Verified positive coverage'])
            for p in records:
                writer.writerow([safe_cell(p.product_id.display_name), safe_cell(p.product_id.default_code or ''), safe_cell(p.company_id.name), safe_cell(p.product_id.categ_id.display_name), p.fitment_required, p.id in d['positive']])
        return dict(filename='fitment-%s.csv' % key, content=out.getvalue())

    @api.model
    def diagnose(self, filters=None):
        service, f, start, end = self._scope(filters)
        if not service._rights()['manager']:
            raise AccessError(_('Only a fitment manager can run integrity diagnostics.'))
        return service._diagnose(f)

    def _diagnose(self, f):
        d = self._catalog(f)
        mappings = d['mappings']
        if len(mappings) > 10000:
            raise ValidationError(_('On-demand diagnostics are limited to 10,000 mappings. Select a category or manufacturer.'))
        issues = []
        active_revisions = Counter(m.revision_of_id.id for m in mappings if m.active and m.verification_state == 'verified' and m.revision_of_id)
        def identity(m):
            return (m.profile_id.id, m.vehicle_type_id.id, m.scope_type, m.vehicle_config_id.id,
                    m.year_from, m.year_to, m.applicability)
        identities = Counter(identity(m) for m in mappings if m.active and m.verification_state == 'verified')
        for m in mappings:
            messages = []
            try:
                m._integrity()
            except (ValidationError, AccessError):
                messages.append(_('Invalid scope, company relationship or inactive parent.'))
            if m.active and m.id not in d['valid'] and not messages:
                messages.append(_('Invalid hierarchy or manufacturing years.'))
            if m.active and m.verification_state == 'verified':
                # Reuse the full-company interval index, including universal conflicts
                # outside a selected make. Never probe mappings hidden by user rules.
                if m.id in d['conflicts'] or identities[identity(m)] > 1:
                    messages.append(_('Contradictory or duplicate verified overlap.'))
                if not m.verified_by_id or not m.verified_at:
                    messages.append(_('Missing verification metadata.'))
                try:
                    m._validate_evidence()
                except (ValidationError, AccessError):
                    messages.append(_('Required verification evidence is incomplete, invalid or inaccessible.'))
            if m.superseded_by_id and (m.active or m.superseded_by_id.revision_of_id != m):
                messages.append(_('Inconsistent superseding revision chain.'))
            if m.revision_of_id and (m.revision_of_id.profile_id != m.profile_id or m.revision_of_id.company_id != m.company_id or m.revision_number != m.revision_of_id.revision_number+1):
                messages.append(_('Inconsistent revision identity or number.'))
            if m.revision_of_id and active_revisions[m.revision_of_id.id] > 1:
                messages.append(_('Multiple active verified superseding revisions.'))
            if messages:
                issues.append(dict(mapping_id=m.id, messages=messages))
        return dict(company_id=f['company_id'], status='complete', executed_at=fields.Datetime.to_string(fields.Datetime.now()),
                    scanned=len(mappings), issue_count=len(issues), issues=issues[:200], truncated=len(issues)>200,
                    counting_unit='distinct mapping records with one or more diagnosed issues')
