package com.colabfleet.model;

import com.fasterxml.jackson.databind.JsonNode;

public record RunResponse(
        String id,
        String request,
        boolean browserEnabled,
        boolean trembolona,
        JsonNode localConfig,
        RunState state,
        Plan plan,
        RunResult result,
        String error,
        String createdAt,
        String updatedAt) {
}
