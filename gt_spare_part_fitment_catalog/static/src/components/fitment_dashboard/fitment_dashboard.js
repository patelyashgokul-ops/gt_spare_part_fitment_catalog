import { Component, onMounted, onWillDestroy, proxy, useProps } from "@odoo/owl";
import { user } from "@web/core/user";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

export class FitmentDashboard extends Component {
    static template = "gt_spare_part_fitment_catalog.Dashboard";
    props = useProps({ ...standardActionServiceProps });

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = proxy({ filters: { company_id: user.activeCompany.id, period: "month", category_id: false, make_id: false, offset: 0 }, data: null, options: null, loading: false, error: false, diagnostics: null, diagnosing: false });
        this.sequence = 0;
        this.destroyed = false;
        onMounted(() => this.load(true));
        onWillDestroy(() => { this.destroyed = true; this.sequence++; });
    }

    get cards() {
        const labels = {
            managed: _t("Managed Spare Parts"), required: _t("Fitment-Required Parts"),
            covered: _t("Parts With Verified Positive Fitment"), uncovered: _t("Parts Without Verified Positive Fitment"),
            makes: _t("Vehicle Makes"), models: _t("Vehicle Models"), configurations: _t("Vehicle Configurations"),
            verified: _t("Usable Verified Mappings"), pending: _t("Pending Verification"), revisions: _t("Pending Revision Reviews"),
            exceptions: _t("Pending Sales Exceptions"), payment_holds: _t("Paid or Authorized Orders Awaiting Review"),
        };
        return Object.entries(this.state.data?.counts || {}).map(([key, value]) => ({ key, value, label: labels[key] }));
    }

    get chartMaximum() {
        return Math.max(1, ...(this.state.data?.sales_series || []).flatMap(p => [p.compatible, p.exceptions]));
    }

    get focus() {
        return this.props.action?.params?.focus;
    }

    get sections() {
        return ["manufacturers", "categories"].includes(this.focus)
            ? [this.focus] : ["manufacturers", "categories"];
    }

    async load(options = false) {
        const sequence = ++this.sequence;
        const filters = { ...this.state.filters };
        this.state.loading = true;
        this.state.error = false;
        this.state.data = null;
        this.state.diagnostics = null;
        try {
            const [data, choices] = await Promise.all([
                this.orm.call("gt.fitment.dashboard", "get_dashboard", [filters]),
                options ? this.orm.call("gt.fitment.dashboard", "get_options", [filters.company_id]) : Promise.resolve(null),
            ]);
            if (this.destroyed || sequence !== this.sequence) return;
            this.state.data = data;
            if (choices) {
                this.state.options = choices;
                this.optionsChanged = false;
            }
        } catch {
            if (!this.destroyed && sequence === this.sequence) this.state.error = _t("Dashboard unavailable. Check the filters and your access, then refresh. No successful totals are available.");
        } finally {
            if (!this.destroyed && sequence === this.sequence) this.state.loading = false;
        }
    }

    changeFilter(event) {
        const { name, value } = event.target;
        this.state.filters[name] = ["company_id", "category_id", "make_id"].includes(name) ? (Number(value) || false) : value;
        this.state.filters.offset = 0;
        if (name === "company_id") {
            this.state.filters.make_id = false;
            this.optionsChanged = true;
        }
        // Wait for both custom date inputs before sending a custom request.
        if (this.state.filters.period === "custom" && (!this.state.filters.date_from || !this.state.filters.date_to)) {
            this.sequence++;
            this.state.data = null;
            this.state.loading = false;
            return;
        }
        return this.load(this.optionsChanged);
    }

    async open(key, extra = {}) {
        const sequence = this.sequence;
        try {
            const action = await this.orm.call("gt.fitment.dashboard", "drill_down", [key, { ...this.state.filters, ...extra }]);
            if (!this.destroyed && sequence === this.sequence) await this.action.doAction(action);
        } catch {
            this.notification.add(_t("This report is unavailable for the selected filters or your access rights."), { type: "warning" });
        }
    }

    async diagnose() {
        const sequence = this.sequence;
        this.state.diagnosing = true;
        this.state.diagnostics = null;
        try {
            const result = await this.orm.call("gt.fitment.dashboard", "diagnose", [{ ...this.state.filters }]);
            if (!this.destroyed && sequence === this.sequence) this.state.diagnostics = result;
        } catch {
            this.notification.add(_t("Diagnostics failed or exceeded the 10,000 mapping limit. Narrow the catalog scope and retry. No integrity result is available."), { type: "warning" });
        } finally {
            if (!this.destroyed) this.state.diagnosing = false;
        }
    }

    async exportCoverage(key = "managed") {
        const sequence = this.sequence;
        try {
            const result = await this.orm.call("gt.fitment.dashboard", "export_report", [key, { ...this.state.filters }]);
            if (this.destroyed || sequence !== this.sequence) return;
            const url = URL.createObjectURL(new Blob(["\ufeff", result.content], { type: "text/csv;charset=utf-8" }));
            const link = document.createElement("a");
            link.href = url;
            link.download = result.filename;
            link.click();
            URL.revokeObjectURL(url);
        } catch {
            this.notification.add(_t("Export unavailable. Narrow the filters to at most 5,000 variants and check your access."), { type: "warning" });
        }
    }

    page(delta) {
        this.state.filters.offset = Math.max(0, this.state.filters.offset + delta * 20);
        return this.load();
    }
}

registry.category("actions").add("gt_fitment_dashboard", FitmentDashboard);
