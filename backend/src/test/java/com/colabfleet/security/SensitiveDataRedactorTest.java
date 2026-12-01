package com.colabfleet.security;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;

class SensitiveDataRedactorTest {

    private final ObjectMapper objectMapper = new ObjectMapper();

    @Test
    void redactsCamelCaseAndCommonSensitiveFields() {
        ObjectNode payload = objectMapper.createObjectNode();
        payload.put("apiKey", "valor-sintetico-api-key");
        payload.put("sessionId", "valor-sintetico-session");
        payload.put("credentials", "valor-sintetico-credentials");
        payload.put("message", "apiKey=valor-sintetico-texto");

        ObjectNode safe = SensitiveDataRedactor.redactJson(payload);

        assertEquals("[OCULTO]", safe.path("apiKey").asText());
        assertEquals("[OCULTO]", safe.path("sessionId").asText());
        assertEquals("[OCULTO]", safe.path("credentials").asText());
        assertFalse(safe.path("message").asText().contains("valor-sintetico-texto"));
        assertEquals("valor-sintetico-api-key", payload.path("apiKey").asText(), "o original não deve mudar");
    }

    @Test
    void preservesOrdinaryText() {
        assertEquals("pesquisa pública sem credenciais", SensitiveDataRedactor.redact("pesquisa pública sem credenciais"));
    }
}
