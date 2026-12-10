"""Sample billing calculation module for System2 consuming-repo verification."""


def calculate_subtotal(unit_price_cents: int, quantity: int) -> int:
    if unit_price_cents < 0 or quantity < 0:
        raise ValueError("price and quantity must be non-negative")
    return unit_price_cents * quantity


def apply_discount(subtotal_cents: int, discount_percent: int) -> int:
    if discount_percent < 0 or discount_percent > 100:
        raise ValueError("discount_percent must be between 0 and 100")
    discount = (subtotal_cents * discount_percent) // 100
    return subtotal_cents - discount


def is_eligible_for_free_shipping(subtotal_cents: int, threshold_cents: int = 5000) -> bool:
    return subtotal_cents >= threshold_cents
