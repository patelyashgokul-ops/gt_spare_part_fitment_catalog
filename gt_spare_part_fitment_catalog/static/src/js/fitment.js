import { Interaction } from '@web/public/interaction';
import { registry } from '@web/core/registry';
import { _t } from '@web/core/l10n/translation';
import { patch } from '@web/core/utils/patch';
import { ProductPage } from '@website_sale/interactions/product_page';

async function getJSON(url, signal) {
    const response = await fetch(url, { signal, credentials: 'same-origin' });
    if (!response.ok) { throw new Error(_t('Unable to check compatibility. Please reload or contact the seller.')); }
    return response.json();
}

class VehicleFinder extends Interaction {
    static selector = '.gt-fitment';
    dynamicContent = { '.gt-option': { 't-on-change': this.changeOption } };
    async start() {
        this.inputs = [...this.el.querySelectorAll('.gt-option')];
        this.sequence = 0;
        this.controller = new AbortController();
        try {
            const [options, vehicle] = await Promise.all([
                getJSON('/fitment/options?stage=types', this.controller.signal),
                getJSON('/fitment/vehicle', this.controller.signal),
            ]);
            this.fill(this.inputs[0], options.options);
            this.el.querySelector('.gt-selected').textContent = vehicle.summary || _t('No vehicle selected');
            // Garage forms use the same cart revision as the selector on this page.
            this.el.ownerDocument.querySelectorAll('.gt-revision').forEach(input => { input.value = vehicle.revision; });
        } catch (error) { this.error(error); }
    }
    fill(input, options) {
        input.replaceChildren(new Option(_t('Choose an option'), ''));
        options.forEach(option => input.add(new Option(option.name, option.id)));
        input.disabled = !options.length;
    }
    async changeOption(event) {
        const index = this.inputs.indexOf(event.currentTarget);
        const sequence = ++this.sequence;
        this.el.querySelector('.gt-error').textContent = '';
        this.inputs.slice(index + 1).forEach(input => this.fill(input, []));
        if (!event.currentTarget.value || index === this.inputs.length - 1) { return; }
        const params = new URLSearchParams({ stage: this.inputs[index + 1].dataset.stage });
        this.inputs.slice(0, index + 1).forEach(input => params.set(input.name, input.value));
        try {
            const result = await getJSON(`/fitment/options?${params}`, this.controller.signal);
            if (sequence === this.sequence) { this.fill(this.inputs[index + 1], result.options); }
        } catch (error) { if (sequence === this.sequence) { this.error(error); } }
    }
    error(error) {
        if (error.name !== 'AbortError') { this.el.querySelector('.gt-error').textContent = _t('Vehicle options unavailable. Reload or contact the seller.'); }
    }
    destroy() { this.sequence++; this.controller?.abort(); }
}
registry.category('public.interactions').add('gt_fitment.vehicle', VehicleFinder);

patch(ProductPage.prototype, {
    _onChangeCombination(event, parent, combination, ...args) {
        const result = super._onChangeCombination(event, parent, combination, ...args);
        this.el.dispatchEvent(new CustomEvent('gt-fitment-variant', { detail: combination.product_id }));
        return result;
    },
});

class ProductFitment extends Interaction {
    static selector = '.o_wsale_product_page';
    dynamicContent = {
        '_root': { 't-on-gt-fitment-variant': this.variantChanged },
        '.o_wsale_product_page_variants': { 't-on-change': this.loading },
    };
    setup() { this.sequence = 0; this.controller = new AbortController(); }
    loading() {
        this.sequence++;
        const status = this.el.querySelector('.gt-product-status');
        if (status) { status.textContent = _t('Checking vehicle compatibility…'); status.dataset.state = 'loading'; }
    }
    async variantChanged(event) {
        const panel = this.el.querySelector('.gt-product-fitment');
        if (!panel) { return; }
        this.loading();
        const sequence = this.sequence;
        const status = panel.querySelector('.gt-product-status');
        try {
            const result = await getJSON(`/fitment/status?product_id=${encodeURIComponent(event.detail || 0)}`, this.controller.signal);
            if (sequence !== this.sequence) { return; }
            status.textContent = result.message;
            status.dataset.state = result.state;
            panel.querySelector('.gt-product-vehicle').textContent = result.summary;
        } catch (error) {
            if (sequence === this.sequence && error.name !== 'AbortError') {
                status.textContent = _t('Compatibility unavailable. Contact the seller.');
                status.dataset.state = 'error';
            }
        }
    }
    destroy() { this.sequence++; this.controller.abort(); }
}
registry.category('public.interactions').add('gt_fitment.product', ProductFitment);

class GarageForm extends Interaction {
    static selector = '.gt-garage-form';
    dynamicContent = { '_root': { 't-on-submit': this.confirmArchive } };
    confirmArchive(event) {
        if (event.submitter?.value === 'archive' && !window.confirm(_t('Archive this saved vehicle? You can restore it later if its configuration remains available.'))) {
            event.preventDefault();
        }
    }
}
registry.category('public.interactions').add('gt_fitment.garage', GarageForm);
