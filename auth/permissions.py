ROLES = {
    "owner": {
        "label": "Owner",
        "permissions": frozenset({
            "inventory.view",
            "inventory.create",
            "inventory.edit",
            "inventory.delete",
            "inventory.scan",
            "inventory.export",
            "settings.manage",
            "users.manage",
        }),
    },
    "co_owner": {
        "label": "Co Owner",
        "permissions": frozenset({
            "inventory.view",
            "inventory.create",
            "inventory.edit",
            "inventory.delete",
            "inventory.scan",
            "inventory.export",
            "settings.manage",
            "users.manage",
        }),
    },
    "senior_manager": {
        "label": "Senior Manager",
        "permissions": frozenset({
            "inventory.view",
            "inventory.create",
            "inventory.edit",
            "inventory.delete",
            "inventory.scan",
            "inventory.export",
        }),
    },
    "manager": {
        "label": "Manager",
        "permissions": frozenset({
            "inventory.view",
            "inventory.create",
            "inventory.edit",
            "inventory.scan",
            "inventory.export",
        }),
    },
    "staff": {
        "label": "Staff",
        "permissions": frozenset({
            "inventory.view",
            "inventory.scan",
        }),
    },
}


def has_permission(role, permission):
    return permission in ROLES.get(role, {}).get("permissions", ())
