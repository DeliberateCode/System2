import assert from "node:assert/strict";
import { test } from "node:test";
import { checkoutSummary } from "../src/index.ts";
import { applyCouponCents, computeOrderTotal } from "../src/pricing.ts";

test("computeOrderTotal sums line items", () => {
  const total = computeOrderTotal([
    { sku: "A1", unitCents: 1200, quantity: 2 },
    { sku: "B2", unitCents: 500, quantity: 1 },
  ]);
  assert.equal(total, 2900);
});

test("computeOrderTotal rejects negative values", () => {
  assert.throws(() => computeOrderTotal([{ sku: "BAD", unitCents: -5, quantity: 1 }]), RangeError);
});

test("checkoutSummary applies coupon without going negative", () => {
  const summary = checkoutSummary([{ sku: "A1", unitCents: 1000, quantity: 1 }], 1500);
  assert.deepEqual(summary, { subtotalCents: 1000, finalCents: 0 });
  assert.equal(applyCouponCents(1000, 250), 750);
});
