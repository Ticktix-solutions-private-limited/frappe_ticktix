# JWT API module for frappe_ticktix

import frappe
from urllib.parse import urlencode
from ...config.config_manager import get_config_manager, require_org_id, build_org_scope

@frappe.whitelist(allow_guest=True)
def ticktix_login(redirect_to=None, tenant=None, mobile=None):
    """Override /login to force redirect to TickTix OAuth (Zitadel)."""
    url = ticktix_authorize_url(redirect_to=redirect_to, tenant=tenant, mobile=mobile)

    if mobile:
        # For mobile app, return the URL instead of redirecting
        return {'login_url': url, 'tenant': tenant if tenant else 'default'}
    else:
        # For web, redirect directly
        frappe.local.response['type'] = 'redirect'
        frappe.local.response['location'] = url
        return ''


def ticktix_authorize_url(scope=None, redirect_to=None, tenant=None, mobile=None, extra_state=None):
    """The Zitadel authorize URL for this site's sign-in.

    Shared with the Ticktix staff sign-in (WP1 §7.2), which passes the Ticktix organisation's
    ``scope`` and ``extra_state={"staff": 1}``. Everything else is built the same way.
    """
    # Get TickTix settings using ConfigManager
    config_manager = get_config_manager()
    auth_config = config_manager.get_auth_config()

    # org_id / urn:zitadel:iam:... scoping is Zitadel-only - IdentityServer4
    # doesn't recognize those scope tokens, so this must not run when the
    # site is on the identityserver provider.
    is_zitadel = auth_config.get('ticktix_identity_provider', 'zitadel') == 'zitadel'

    client_id = auth_config.get('ticktix_client_id') or 'ticktix'
    base_url = auth_config.get('ticktix_base_url') or 'https://login.ticktix.com'
    authorize_path = auth_config.get('ticktix_authorize_url') or '/oauth/v2/authorize'
    tenant_param = 'tenant'  # Standard tenant parameter

    if scope:
        auth_params = {"response_type": "code", "scope": scope}
    elif is_zitadel:
        org_id = require_org_id(auth_config)
        auth_params = {"response_type": "code", "scope": build_org_scope(org_id)}  # Standard OAuth params, org-scoped
    else:
        configured_scope = ((config_manager.get_config_value('ticktix', {}) or {})
                             .get('oauth', {}).get('auth_params', {}).get('scope'))
        auth_params = {"response_type": "code", "scope": configured_scope or "openid profile email"}

    # Build full authorize URL
    if authorize_path.startswith('http'):
        # Already a full URL
        authorize_url = authorize_path
    else:
        # Relative path, combine with base URL
        authorize_url = base_url.rstrip('/') + authorize_path

    # Build redirect URI using Frappe's standard URL construction
    # This matches the same method used by Frappe's OAuth system
    redirect_uri_template = auth_config.get('ticktix_redirect_url_template') or '/api/method/frappe.integrations.oauth2_logins.custom/ticktix'
    redirect_uri = frappe.utils.get_url(redirect_uri_template)

    # Generate state and nonce for CSRF protection
    state_data = {
        'token': frappe.generate_hash(),
        'redirect_to': redirect_to,
        'mobile': mobile
    }
    state_data.update(extra_state or {})

    import base64
    import json
    state = base64.b64encode(json.dumps(state_data).encode()).decode()

    params = {
        'client_id': client_id,
        'redirect_uri': redirect_uri,
        'state': state,
        'nonce': frappe.generate_hash(),
    }
    params.update(auth_params)

    # Add tenant parameter only if explicitly provided (for mobile apps)
    if tenant:
        params[tenant_param] = tenant

    return authorize_url + ('?' + urlencode(params))


@frappe.whitelist(allow_guest=True)
def mobile_login(tenant_domain):
    """Mobile app login endpoint that returns TickTix login URL with tenant."""
    return ticktix_login(mobile=True, tenant=tenant_domain)


@frappe.whitelist()
def mobile_logout():
    """Mobile app logout endpoint that clears session and returns logout info."""
    # For mobile apps using JWT, logout is client-side (delete token from storage)
    # But we can provide useful logout info and clear any server-side session if exists

    try:
        current_user = frappe.session.user

        # Clear server-side session if exists (for hybrid auth scenarios)
        if hasattr(frappe.local, 'session'):
            frappe.local.session.user = 'Guest'

        return {
            'status': 'success',
            'message': 'Logout successful',
            'user_logged_out': current_user,
            'instructions': {
                'mobile_apps': 'Delete JWT token from secure storage',
                'next_steps': 'User must authenticate again to access protected resources'
            }
        }
    except Exception as e:
        frappe.log_error(f"Mobile logout error: {str(e)}", "Mobile Logout")
        return {
            'status': 'error',
            'message': 'Logout failed',
            'error': str(e)
        }


def force_ticktix_login():
    """Before-request hook to redirect authentication-related paths to TickTix for website requests."""
    try:
        path = frappe.local.request.path
    except Exception:
        path = None

    if path:
        # Handle both login and logout paths
        clean_path = path.rstrip('/')
        if clean_path == '/login':
            return ticktix_login()
        elif clean_path == '/logout':
            return ticktix_logout()


@frappe.whitelist(allow_guest=True)
def ticktix_logout():
    """
    Override /logout to clear Frappe session and redirect to Zitadel end-session.
    """
    # Capture the session id before logging out, so we can retrieve the cached id_token
    sid = frappe.session.sid

    # Clear Frappe session
    if frappe.session.user != "Guest":
        frappe.local.login_manager.logout()
        frappe.db.commit()

    # Get TickTix settings
    config_manager = get_config_manager()
    auth_config = config_manager.get_auth_config()

    base_url = auth_config.get('ticktix_base_url') or 'https://login.ticktix.com'
    endsession_path = auth_config.get('ticktix_endsession_url') or '/oidc/v1/end_session'

    # Build full endsession URL
    if endsession_path.startswith('http'):
        endsession_url = endsession_path
    else:
        endsession_url = base_url.rstrip('/') + endsession_path

    # Add post_logout_redirect_uri to return to the app after logout
    # We redirect back to the base URL of the app
    post_logout_redirect_uri = frappe.utils.get_url()

    params = {
        'post_logout_redirect_uri': post_logout_redirect_uri
    }

    id_token = frappe.cache().get_value(f"ticktix_id_token:{sid}")
    if id_token:
        params['id_token_hint'] = id_token
        frappe.cache().delete_value(f"ticktix_id_token:{sid}")

    url = endsession_url + ('?' + urlencode(params))

    is_ajax = frappe.request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    if is_ajax:
        return {'message': 'Logged out', 'redirect_to': url, 'redirect_url': url}

    frappe.local.response['type'] = 'redirect'
    frappe.local.response['location'] = url
    return ''
