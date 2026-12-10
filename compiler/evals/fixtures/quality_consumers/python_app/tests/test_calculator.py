"""Behavioral tests for sample billing module."""

import unittest

from billing.calculator import (
    apply_discount,
    calculate_subtotal,
    is_eligible_for_free_shipping,
)


class CalculatorTest(unittest.TestCase):
    def test_calculate_subtotal(self) -> None:
        self.assertEqual(calculate_subtotal(250, 4), 1000)
        self.assertEqual(calculate_subtotal(0, 5), 0)

    def test_calculate_subtotal_rejects_negative(self) -> None:
        with self.assertRaises(ValueError):
            calculate_subtotal(-1, 2)
        with self.assertRaises(ValueError):
            calculate_subtotal(10, -1)

    def test_apply_discount(self) -> None:
        self.assertEqual(apply_discount(1000, 15), 850)
        self.assertEqual(apply_discount(1000, 0), 1000)
        self.assertEqual(apply_discount(1000, 100), 0)

    def test_apply_discount_bounds(self) -> None:
        with self.assertRaises(ValueError):
            apply_discount(1000, -1)
        with self.assertRaises(ValueError):
            apply_discount(1000, 101)

    def test_free_shipping_threshold(self) -> None:
        self.assertFalse(is_eligible_for_free_shipping(4999, 5000))
        self.assertTrue(is_eligible_for_free_shipping(5000, 5000))
        self.assertTrue(is_eligible_for_free_shipping(7500, 5000))


if __name__ == "__main__":
    unittest.main()
