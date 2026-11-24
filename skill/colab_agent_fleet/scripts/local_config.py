"""Validação da topologia por run do modo IA LOCAL."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any


MODEL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,63}:[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MACHINE_PATTERN = re.compile(r"^cpu[1-6]$")
RESOURCE_FLAGS = {
    "t4": "--gpu t4",
    "l4": "--gpu l4",
    "v6e1": "--tpu V6E1",
}
RESOURCE_LABELS = {"t4": "T4", "l4": "L4", "v6e1": "TPU V6E1"}
RESOURCE_LIMITS = {"t4": 2, "l4": 2, "v6e1": 3}
DEFAULT_LOCAL_CONFIG = {
    "agentModel": "qwen3.5:4b",
    "plannerModel": "gpt-oss:20b",
    "planner": {"machine": "cpu3", "resource": "l4"},
    "executors": [
        {"machine": "cpu1", "resource": "t4"},
        {"machine": "cpu2", "resource": "t4"},
    ],
}


def _model(value: Any, field: str) -> str:
    if not isinstance(value, str) or not MODEL_PATTERN.fullmatch(value):
        raise ValueError(f"{field} inválido; use um ID Ollama como qwen3.5:4b")
    return value


def _machine(role: Any, index: int | None = None) -> dict[str, str]:
    label = "planner" if index is None else f"executor {index + 1}"
    if not isinstance(role, dict):
        raise ValueError(f"{label} deve ser um objeto")
    if set(role) != {"machine", "resource"}:
        raise ValueError(f"{label} deve conter somente machine e resource")
    machine = role.get("machine")
    resource = role.get("resource")
    if not isinstance(machine, str) or not MACHINE_PATTERN.fullmatch(machine):
        raise ValueError(f"{label}: máquina inválida; use cpu1 até cpu6")
    if resource not in RESOURCE_FLAGS:
        raise ValueError(f"{label}: recurso inválido; use t4, l4 ou v6e1")
    return {"machine": machine, "resource": resource}


def normalize_local_config(
    raw: str | dict[str, Any] | None,
    *,
    default_planner_model: str = "gpt-oss:20b",
) -> dict[str, Any]:
    """Normaliza JSON da UI e impede configurações fora da cota declarada."""
    if raw is None or raw == "":
        data = deepcopy(DEFAULT_LOCAL_CONFIG)
        data["plannerModel"] = default_planner_model
    else:
        if isinstance(raw, str):
            if len(raw) > 16_000:
                raise ValueError("localConfig excede 16000 caracteres")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(f"localConfig não é JSON válido: {exc.msg}") from exc
        elif isinstance(raw, dict):
            data = deepcopy(raw)
        else:
            raise ValueError("localConfig deve ser um objeto JSON")

    if not isinstance(data, dict):
        raise ValueError("localConfig deve ser um objeto JSON")
    allowed = {"agentModel", "plannerModel", "planner", "executors"}
    if set(data) != allowed:
        raise ValueError("localConfig deve conter agentModel, plannerModel, planner e executors")

    planner = _machine(data.get("planner"))
    executors_raw = data.get("executors")
    if not isinstance(executors_raw, list) or not 1 <= len(executors_raw) <= 5:
        raise ValueError("executors deve conter de 1 a 5 máquinas")
    executors = [_machine(role, index) for index, role in enumerate(executors_raw)]

    machines = [planner["machine"], *[role["machine"] for role in executors]]
    if len(set(machines)) != len(machines):
        raise ValueError("planner e executors devem usar máquinas diferentes")

    for resource, limit in RESOURCE_LIMITS.items():
        count = sum(role["resource"] == resource for role in [planner, *executors])
        if count > limit:
            raise ValueError(f"limite de {RESOURCE_LABELS[resource]} excedido: {count}/{limit}")

    return {
        "agentModel": _model(data.get("agentModel"), "agentModel"),
        "plannerModel": _model(data.get("plannerModel"), "plannerModel"),
        "planner": planner,
        "executors": executors,
    }


def executor_cpus(config: dict[str, Any]) -> list[int]:
    return [int(role["machine"].removeprefix("cpu")) for role in config["executors"]]


def executor_for_machine(config: dict[str, Any], machine: str) -> dict[str, str]:
    for role in config["executors"]:
        if role["machine"] == machine:
            return role
    raise ValueError(f"{machine} não é um executor configurado para IA LOCAL")


def resource_flags(resource: str) -> str:
    try:
        return RESOURCE_FLAGS[resource]
    except KeyError as exc:
        raise ValueError(f"Recurso desconhecido: {resource}") from exc


def resource_label(resource: str) -> str:
    return RESOURCE_LABELS.get(resource, resource.upper())
