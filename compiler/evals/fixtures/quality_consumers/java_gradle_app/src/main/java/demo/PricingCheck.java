package demo;

public final class PricingCheck {
  public static void main(String[] args) {
    long actual = Pricing.lineTotalCents(250L, 3L);
    if (actual != 750L) {
      throw new AssertionError("Expected 750 but got " + actual);
    }
  }
}
