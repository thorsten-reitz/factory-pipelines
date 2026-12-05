package example;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

class GreetingTest {
  @Test
  void greets() {
    assertEquals("Hallo, Welt", Greeting.of("Welt"));
    assertEquals("Hallo", Greeting.of(null));
  }

  @Test
  void runsOnJava21OrNewer() {
    assertTrue(Runtime.version().feature() >= 21, "JDK " + Runtime.version());
  }
}
