import {Component, proxy, useProps} from "@odoo/owl";
import {Dialog} from "@web/core/dialog/dialog";
import {_t} from "@web/core/l10n/translation";
import {browser} from "@web/core/browser/browser";
import {registry} from "@web/core/registry";

export class GocardlessDialog extends Component {
    props = useProps();

    setup() {
        this.state = proxy({
            searchString: "",
            country: false,
            institutions: Object.values(this.props.context.institutions || {}),
        });
    }

    onChangeCountry(event) {
        const country = event.target.value || false;
        this.state.country = country;
        this.state.institutions = this.get_institutions(
            country,
            this.state.searchString
        );
    }

    onInstitutionSearch(event) {
        const searchString = event.target.value;
        this.state.searchString = searchString;
        this.state.institutions = this.get_institutions(
            this.state.country,
            searchString
        );
    }

    get_institutions(country, searchString) {
        const institutions = Object.values(this.props.context.institutions || {});
        return institutions.filter(
            (institution) =>
                (!country || institution.countries.includes(country)) &&
                institution.name.toUpperCase().includes(searchString.toUpperCase())
        );
    }

    get country_names() {
        return this.props.context.country_names;
    }
}

GocardlessDialog.template =
    "account_statement_import_online_gocardless.OnlineSyncSearchBankGoCardless";
GocardlessDialog.components = {Dialog};

async function OnlineSyncAccountInstitutionSelector(env, action) {
    env.services.dialog.add(GocardlessDialog, {
        title: _t("Gocardless selection"),
        context: action.context,
        onClickInstitution: async function (institutionId) {
            if (!institutionId) {
                return;
            }
            await env.services.orm.write(
                "online.bank.statement.provider",
                [action.context.provider_id],
                {gocardless_institution_id: institutionId}
            );
            const redirect_url = await env.services.orm.call(
                "online.bank.statement.provider",
                "action_check_gocardless_agreement",
                [[action.context.provider_id]]
            );
            if (redirect_url !== undefined) {
                browser.location.replace(redirect_url);
            }
        },
    });
}

registry
    .category("actions")
    .add(
        "online_sync_institution_selector_gocardless",
        OnlineSyncAccountInstitutionSelector
    );
