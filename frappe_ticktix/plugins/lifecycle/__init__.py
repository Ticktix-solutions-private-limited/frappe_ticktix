"""
Lifecycle states on the site, banners and the Plan and Usage page (WP6).

The site only reacts to ``subscription.state`` from our ERP (active, grace, read_only,
suspended, closed); the clock and the emails are WP4's. Only the client's own users are
stopped (D28): inbound email, web forms, the Helpdesk portal and check-ins keep working.
"""
