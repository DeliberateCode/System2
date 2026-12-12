/// Compute total price in cents.
///
/// ```
/// assert_eq!(rust_app::line_total_cents(250, 3), 750);
/// ```
pub fn line_total_cents(unit_price_cents: i64, quantity: i64) -> i64 {
    unit_price_cents * quantity
}

#[cfg(test)]
mod tests {
    use super::line_total_cents;

    #[test]
    fn multiplies_unit_price_by_quantity() {
        assert_eq!(line_total_cents(125, 4), 500);
    }
}
