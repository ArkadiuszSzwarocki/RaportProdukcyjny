/**
 * Dashboard Packaging Navigation Helper
 * Redirects packaging actions to the unified AGRO film settlement panel.
 */
function linkPackaging(opakId, planId) {
    window.location.assign('/agro/folio?plan_id=' + encodeURIComponent(planId) + '#pobranie-folii');
}
