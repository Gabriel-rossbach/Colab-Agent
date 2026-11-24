import pytest

from skill.colab_agent_fleet.scripts.local_config import (
    executor_cpus,
    executor_for_machine,
    normalize_local_config,
    resource_flags,
)


def test_config_padrao_usa_cpu3_l4_como_planner_e_duas_t4():
    config = normalize_local_config(None)

    assert config["agentModel"] == "qwen3.5:4b"
    assert config["planner"] == {"machine": "cpu3", "resource": "l4"}
    assert executor_cpus(config) == [1, 2]
    assert resource_flags(config["planner"]["resource"]) == "--gpu l4"


def test_config_customizada_permite_duas_l4_e_tpu_v6e1():
    config = normalize_local_config({
        "agentModel": "qwen3-vl:4b",
        "plannerModel": "gpt-oss:20b",
        "planner": {"machine": "cpu6", "resource": "v6e1"},
        "executors": [
            {"machine": "cpu1", "resource": "l4"},
            {"machine": "cpu2", "resource": "l4"},
            {"machine": "cpu4", "resource": "t4"},
            {"machine": "cpu5", "resource": "v6e1"},
        ],
    })

    assert config["agentModel"] == "qwen3-vl:4b"
    assert executor_cpus(config) == [1, 2, 4, 5]
    assert resource_flags(config["planner"]["resource"]) == "--tpu V6E1"
    assert executor_for_machine(config, "cpu4")["resource"] == "t4"


@pytest.mark.parametrize("resource,quantidade,limite", [
    ("t4", 3, 2),
    ("l4", 3, 2),
    ("v6e1", 4, 3),
])
def test_limites_somam_planner_e_executores(resource, quantidade, limite):
    machines = [f"cpu{index}" for index in range(1, quantidade + 1)]
    with pytest.raises(ValueError, match="limite"):
        normalize_local_config({
            "agentModel": "qwen3.5:4b",
            "plannerModel": "gpt-oss:20b",
            "planner": {"machine": machines[0], "resource": resource},
            "executors": [{"machine": machine, "resource": resource} for machine in machines[1:]],
        })


def test_rejeita_mesma_maquina_como_planner_e_executor():
    with pytest.raises(ValueError, match="máquinas diferentes"):
        normalize_local_config({
            "agentModel": "qwen3.5:4b",
            "plannerModel": "gpt-oss:20b",
            "planner": {"machine": "cpu3", "resource": "l4"},
            "executors": [{"machine": "cpu3", "resource": "t4"}],
        })


def test_rejeita_modelo_ou_recurso_invalido():
    with pytest.raises(ValueError, match="agentModel"):
        normalize_local_config({"agentModel": "modelo sem tag"})
    with pytest.raises(ValueError, match="recurso inválido"):
        normalize_local_config({
            "agentModel": "qwen3.5:4b",
            "plannerModel": "gpt-oss:20b",
            "planner": {"machine": "cpu3", "resource": "a100"},
            "executors": [{"machine": "cpu1", "resource": "t4"}],
        })
