# Image des Release-Beispiels: lauffähiges JAR aus den Quellen, Laufzeit Temurin 21 JRE.
# Der Build läuft auf der Plattform der Build-Maschine; das JAR ist für alle Plattformen dasselbe.
FROM --platform=$BUILDPLATFORM eclipse-temurin:21-jdk-noble AS build
WORKDIR /src
COPY .mvn/ .mvn/
COPY mvnw pom.xml ./
COPY greeting-core/ greeting-core/
COPY greeting-cli/ greeting-cli/
RUN --mount=type=cache,target=/root/.m2 ./mvnw -B -q -DskipTests package \
    && cp greeting-cli/target/greeting-cli-*-all.jar /greeting.jar

FROM eclipse-temurin:21-jre-noble
ARG GIT_COMMIT=unknown
ARG APP_VERSION=0.0.0
LABEL org.opencontainers.image.title="greeting" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.revision="${GIT_COMMIT}" \
      org.opencontainers.image.version="${APP_VERSION}"
COPY --from=build /greeting.jar /opt/greeting/greeting.jar
USER 10001
ENTRYPOINT ["java", "-jar", "/opt/greeting/greeting.jar"]
