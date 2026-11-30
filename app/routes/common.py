from decimal import Decimal

from fastapi.encoders import jsonable_encoder


def J(obj):
    """Decimal -> string so money never passes through a float."""
    return jsonable_encoder(obj, custom_encoder={Decimal: str})
