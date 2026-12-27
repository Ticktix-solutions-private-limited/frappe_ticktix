"""
Entitlements: what this client has bought, how much of it they may use, and what happens when
they go past it.

The plan lives on our ERP and is fetched by this site (BR-15.1). Everything below reads the
cached plan; nothing here decides policy. Code asks :func:`has_feature`, :func:`get_limit` and
:func:`current_usage`, and never checks a plan name (BR-1.4).

Business requirements: ``plan-restrictions-business-requirements.md``.
Where each rule sits in the code: ``plan-restrictions-technical-notes.md``.
Our own notes: ``docs/architecture/PLAN_RESTRICTIONS_IMPLEMENTATION.md``.
"""

from frappe_ticktix.plugins.entitlements.plan import (  # noqa: F401
    get_plan,
    invalidate,
    is_provisioned,
    is_stale,
)
from frappe_ticktix.plugins.entitlements.checks import (  # noqa: F401
    FeatureNotInPlan,
    LimitReached,
    check_limit,
    current_usage,
    enforce_limit,
    enforcement_suspended,
    get_limit,
    has_feature,
    has_product,
    is_control_plane,
    is_in_grace,
    is_read_only,
    is_staff,
    is_suspended,
    staff_user_ids,
    product_plan,
    require_feature,
    subscription_state,
    trial,
    trials,
)

__all__ = [
    "FeatureNotInPlan",
    "LimitReached",
    "check_limit",
    "current_usage",
    "enforce_limit",
    "enforcement_suspended",
    "get_limit",
    "get_plan",
    "has_feature",
    "has_product",
    "invalidate",
    "is_control_plane",
    "is_in_grace",
    "is_provisioned",
    "is_read_only",
    "is_staff",
    "is_stale",
    "is_suspended",
    "product_plan",
    "require_feature",
    "staff_user_ids",
    "subscription_state",
    "trial",
    "trials",
]
