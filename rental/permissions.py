from rest_framework.permissions import SAFE_METHODS
from rest_framework.permissions import DjangoModelPermissions


class StaffModelPermissionsOrReadOnly(DjangoModelPermissions):
    """Reading for everybody logged in, writing only for staff with the model permission.

    Borrowers book through the workflow endpoints, which check availability
    and write the matching transactions; writing here would go around that.
    """

    def has_permission(self, request, view):
        """Allow safe methods; otherwise ask for staff and add/change/delete."""
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if request.method in SAFE_METHODS:
            return True
        return (user.is_staff or user.is_superuser) and super().has_permission(request, view)
