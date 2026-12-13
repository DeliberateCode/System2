package demo;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class PricingTest {
  @Test
  void computesLineTotal() {
    assertEquals(750L, Pricing.lineTotalCents(250L, 3L));
  }
}
