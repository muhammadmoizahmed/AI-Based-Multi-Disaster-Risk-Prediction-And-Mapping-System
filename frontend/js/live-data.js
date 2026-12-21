/* Shared helpers for pages that display real backend data. */
window.DGData = (function () {
    function token() {
        return localStorage.getItem('auth_token') ||
            (JSON.parse(localStorage.getItem('user_data') || '{}').token) || '';
    }

    async function api(path, options) {
        options = options || {};
        const headers = Object.assign(
            { 'Content-Type': 'application/json' },
            options.headers || {}
        );
        const auth = token();
        if (auth) headers['Authorization'] = 'Bearer ' + auth;
        const response = await fetch(path, Object.assign({}, options, { headers: headers }));
        let data = null;
        try { data = await response.json(); } catch (e) { /* non-JSON error */ }
        if (!response.ok || (data && data.success === false)) {
            const message = data && (data.detail || data.message) || ('Request failed (' + response.status + ')');
            throw new Error(message);
        }
        return data;
    }

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#039;');
    }

    function formatDate(value) {
        if (!value) return '--';
        const d = new Date(value);
        return isNaN(d.getTime()) ? String(value) : d.toLocaleString();
    }

    function riskClass(level) {
        const l = String(level || '').toLowerCase();
        if (l === 'extreme' || l === 'critical') return 'extreme';
        if (l === 'high') return 'high';
        if (l === 'moderate' || l === 'medium') return 'moderate';
        return 'low';
    }

    function showError(container, message) {
        if (!container) return;
        container.innerHTML = '<div style="padding:1rem;color:var(--risk-extreme,#e74c3c);">' +
            escapeHtml(message) + '</div>';
    }

    return { api: api, token: token, escapeHtml: escapeHtml, formatDate: formatDate, riskClass: riskClass, showError: showError };
})();
