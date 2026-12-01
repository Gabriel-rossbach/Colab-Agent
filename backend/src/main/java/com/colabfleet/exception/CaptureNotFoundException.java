package com.colabfleet.exception;

public class CaptureNotFoundException extends RuntimeException {
    public CaptureNotFoundException() {
        super("Captura do browser não encontrada.");
    }
}
