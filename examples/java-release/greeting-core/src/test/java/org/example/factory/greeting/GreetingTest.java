package org.example.factory.greeting;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class GreetingTest {

    @Test
    void greets() {
        assertEquals("Hello, factory!", Greeting.hello("factory"));
    }
}
