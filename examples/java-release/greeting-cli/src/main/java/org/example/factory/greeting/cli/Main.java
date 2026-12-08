package org.example.factory.greeting.cli;

import org.example.factory.greeting.Greeting;

/** Command line of the release example: "version" prints "greeting X.Y.Z", anything else greets. */
public final class Main {

    private Main() {
    }

    /**
     * Entry point.
     *
     * @param args "version", or a name to greet
     */
    public static void main(String[] args) {
        if (args.length == 1 && args[0].equals("version")) {
            String version = Main.class.getPackage().getImplementationVersion();
            System.out.println("greeting " + (version == null ? "unknown" : version));
            return;
        }
        System.out.println(Greeting.hello(args.length > 0 ? args[0] : "world"));
    }
}
