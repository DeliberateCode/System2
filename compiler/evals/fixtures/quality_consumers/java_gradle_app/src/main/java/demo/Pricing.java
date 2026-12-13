package demo;

public final class Pricing {
  private Pricing() {}

  public static long lineTotalCents(long unitPriceCents, long quantity) {
    return unitPriceCents * quantity;
  }
}
