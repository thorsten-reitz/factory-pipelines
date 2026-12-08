package org.example.factory.greeting;

/** Greetings of the release example. */
public final class Greeting {

    private Greeting() {
    }

    /**
     * Greets someone.
     *
     * @param name who to greet
     * @return the greeting
     */
    public static String hello(String name) {
        return "Hello, " + name + "!";
    }

    /**
     * The version from the JAR manifest (Implementation-Version).
     *
     * @return the version, or "unknown" outside a JAR
     */
    public static String version() {
        String version = Greeting.class.getPackage().getImplementationVersion();
        return version == null ? "unknown" : version;
    }
}
