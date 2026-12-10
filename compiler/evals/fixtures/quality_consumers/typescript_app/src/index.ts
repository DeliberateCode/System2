import { applyCouponCents, computeOrderTotal, type LineItem } from "./pricing.ts";

export function checkoutSummary(items: readonly LineItem[], couponCents = 0): {
  subtotalCents: number;
  finalCents: number;
} {
  const subtotalCents = computeOrderTotal(items);
  const finalCents = applyCouponCents(subtotalCents, couponCents);
  return { subtotalCents, finalCents };
}
