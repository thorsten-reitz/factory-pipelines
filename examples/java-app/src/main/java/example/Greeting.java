package example;

/** Verwendet ein Sprachmerkmal ab Java 21 (Pattern Matching in switch), damit ein älteres JDK nicht kompiliert. */
public final class Greeting {
  private Greeting() {}

  public static String of(Object who) {
    return switch (who) {
      case String s when !s.isBlank() -> "Hallo, " + s;
      case null, default -> "Hallo";
    };
  }
}
