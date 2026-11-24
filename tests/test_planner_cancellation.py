import asyncio

import pytest

from skill.colab_agent_fleet.scripts import init_fleet_plan


def test_planner_respeita_cancelamento_antes_de_chamar_colab(tmp_path, monkeypatch):
    cancel = tmp_path / "cancel.requested"
    cancel.write_text("cancel", encoding="utf-8")
    chamadas = 0

    async def factory(*args, **kwargs):
        nonlocal chamadas
        chamadas += 1
        raise AssertionError("Nenhum subprocesso deveria ser criado")

    monkeypatch.setattr(asyncio, "create_subprocess_shell", factory)
    with pytest.raises(init_fleet_plan.PlannerCancelled):
        init_fleet_plan.gerar_plano(
            "pesquise carros rápidos",
            "gpt-oss:20b",
            planner_machine="cpu6",
            flags_gpu="--gpu t4",
            cancel_path=cancel,
        )
    assert chamadas == 0


def test_planner_remoto_cancela_e_tenta_limpeza(tmp_path, monkeypatch):
    cancel = tmp_path / "cancel.requested"
    processos = []

    class FakeStdin:
        def write(self, content):
            pass

        def close(self):
            pass

    class FakeStdout:
        async def readline(self):
            cancel.write_text("cancel", encoding="utf-8")
            await asyncio.sleep(2)
            return b""

    class FakeProcess:
        def __init__(self):
            self.stdin = FakeStdin()
            self.stdout = FakeStdout()
            self.returncode = None
            self.terminated = False

        async def wait(self):
            self.returncode = 0 if self.terminated else self.returncode
            return self.returncode

        def terminate(self):
            self.terminated = True
            self.returncode = -15

        def kill(self):
            self.returncode = -9

    async def sem_provisionamento(*args, **kwargs):
        return None

    async def factory(*args, **kwargs):
        process = FakeProcess()
        processos.append(process)
        return process

    monkeypatch.setattr(init_fleet_plan, "garantir_maquina_remota", sem_provisionamento)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", factory)

    with pytest.raises(init_fleet_plan.PlannerCancelled):
        asyncio.run(
            init_fleet_plan.chamar_ollama_remoto(
                "cpu6",
                init_fleet_plan.montar_mensagens("pesquise carros"),
                cancel_path=cancel,
            )
        )

    assert processos[0].terminated is True
    assert len(processos) == 2  # sessão principal + limpeza remota de melhor esforço


def test_flags_gpu_nao_aceitam_comando_arbitrario():
    with pytest.raises(ValueError):
        init_fleet_plan.gerar_plano(
            "pesquise carros",
            "gpt-oss:20b",
            flags_gpu="--gpu t4; comando-invalido",
        )


def test_instrucao_do_planner_respeita_toggle_browser():
    disabled = init_fleet_plan.montar_mensagens("pesquise carros", False)[1]["content"]
    enabled = init_fleet_plan.montar_mensagens("pesquise carros", True)[1]["content"]
    assert "Browser DESABILITADO" in disabled
    assert "Browser HABILITADO" in enabled


def test_planner_recebe_regras_de_isolamento_entre_cpus():
    system = init_fleet_plan.montar_mensagens("faça um cadastro", True)[0]["content"]
    assert "Cada CPU é uma VM Colab separada" in system
    assert "NÃO compartilham browser" in system
    assert "A ordem de execução entre CPUs NÃO é garantida" in system
    assert "Uma jornada com estado = UMA tarefa em UMA CPU" in system
    assert "Não crie tarefas extras só para usar mais máquinas" in system


def test_trembolona_limita_plano_a_dois_executores(monkeypatch):
    mensagens = []

    def fake_ollama(chamadas, modelo):
        mensagens.extend(chamadas)
        return "[cpu1] [tarefa1] Use web_search para pesquisar carros elétricos. Traga em português."

    monkeypatch.setattr(init_fleet_plan, "chamar_ollama", fake_ollama)
    plan = init_fleet_plan.gerar_plano(
        "pesquise carros elétricos", "gpt-oss:20b", max_tentativas=1, trembolona=True
    )

    assert plan is not None
    assert plan["tasks"][0]["cpu"] == 1
    assert "Use SOMENTE estes executores: cpu1, cpu2" in mensagens[1]["content"]
    assert "cpu3 é o PLANNER e NUNCA executa tarefas" in mensagens[1]["content"]
    assert "sem API NVIDIA" in mensagens[1]["content"]


@pytest.mark.parametrize("cpu", [3, 4])
def test_trembolona_rejeita_planner_e_maquinas_extras_na_validacao(cpu):
    plan = {
        "request": "pesquise carros elétricos",
        "tasks": [{
            "cpu": cpu,
            "task": 1,
            "prompt": "Use web_search para pesquisar carros elétricos. Traga em português.",
        }],
    }
    valid, errors = init_fleet_plan.validar_plano_json(plan, plan["request"], True, True)
    assert not valid
    assert any("executores IA LOCAL configurados: cpu1, cpu2" in error for error in errors)


def test_ia_local_aceita_executores_customizados_fora_da_sequencia(monkeypatch):
    mensagens = []

    async def fake_remote(machine, chamadas, modelo, *args):
        mensagens.extend(chamadas)
        return "[cpu4] [tarefa1] Use web_search para pesquisar formulário de cadastro. Traga em português."

    monkeypatch.setattr(init_fleet_plan, "chamar_ollama_remoto", fake_remote)
    plan = init_fleet_plan.gerar_plano(
        "pesquise formulários",
        "gpt-oss:20b",
        max_tentativas=1,
        planner_machine="cpu6",
        flags_gpu="--tpu V6E1",
        trembolona=True,
        local_executors=[4, 5],
    )

    assert plan is not None
    assert plan["tasks"][0]["cpu"] == 4
    assert "Use SOMENTE estes executores: cpu4, cpu5" in mensagens[1]["content"]
    assert "cpu6 é o PLANNER" in mensagens[1]["content"]


def test_planner_tem_exemplo_errado_e_certo_para_cadastro():
    system = init_fleet_plan.montar_mensagens("faça um cadastro", True)[0]["content"]
    assert "EXEMPLO ERRADO — dependência entre VMs" in system
    assert "EXEMPLO CERTO — jornada atômica" in system
    assert "cpu2 abre outra VM e outro browser" in system
    assert "concluir todas as etapas na mesma sessão" in system
    assert "Um único fluxo de cadastro gera somente uma tarefa em cpu1" in system
