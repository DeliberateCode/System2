export interface LineItem {
  readonly sku: string;
  readonly unitCents: number;
  readonly quantity: number;
}

export function computeOrderTotal(items: readonly LineItem[]): number {
  let total = 0;
  for (const item of items) {
    if (item.unitCents < 0 || item.quantity < 0) {
      throw new RangeError(`Invalid line item for ${item.sku}`);
    }
    total += item.unitCents * item.quantity;
  }
  return total;
}

export function applyCouponCents(totalCents: number, couponCents: number): number {
  if (couponCents < 0) {
    throw new RangeError("Coupon amount cannot be negative");
  }
  return Math.max(0, totalCents - couponCents);
}
