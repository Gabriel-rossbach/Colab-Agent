import asyncio
import base64
import json
import re

import pytest

from skill.colab_agent_fleet.scripts import run_fleet


class FakeStdin:
    def __init__(self):
        self.content = b""

    def write(self, content):
        self.content += content

    def close(self):
        pass


class FakeStdout:
    def __init__(self, lines):
        self.lines = list(lines)

    async def readline(self):
        if self.lines:
            return self.lines.pop(0)
        return b""


class FakeProcess:
    def __init__(self, lines, returncode=0):
        self.stdin = FakeStdin()
        self.stdout = FakeStdout(lines)
        self.returncode = None
        self.expected_returncode = returncode

    async def wait(self):
        if self.returncode is None:
            self.returncode = self.expected_returncode
        return self.returncode

    def terminate(self):
        self.returncode = -15

    def kill(self):
        self.returncode = -9


def task():
    return {"cpu": 1, "task": 1, "prompt": "Use web_search para testar. Traga em português."}


def config_do_script(script):
    match = re.search(
        r"cat > /root/\.openclaw/openclaw\.json << 'JSONEOF'\n(.*?)\nJSONEOF",
        script,
        re.DOTALL,
    )
    assert match is not None
    return json.loads(match.group(1))


def test_eventos_e_saida_completa(monkeypatch):
    async def sem_provisionamento(*args, **kwargs):
        return None

    process = FakeProcess([b"inicio\n", b"x" * 2500 + b"\n", b"MISSAO_OK\n"])
    monkeypatch.setattr(run_fleet, "garantir_maquina", sem_provisionamento)

    async def factory(*args, **kwargs):
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_shell", factory)
    events = []
    results = asyncio.run(
        run_fleet.rodar_maquina(
            "cpu1",
            [task()],
            "chave-sintetica",
            lambda message: None,
            event_callback=events.append,
        )
    )

    assert results[0]["sucesso"] is True
    assert results[0]["saida_completa"].startswith("inicio\n")
    assert len(results[0]["saida_bruta"]) == 2000
    assert any(
        event["type"] == "task.state" and event["state"] == "COMPLETED"
        for event in events
    )


@pytest.mark.parametrize("use_browser,chamadas_esperadas", [(True, 1), (False, 2)])
def test_retry_nao_repete_browser(monkeypatch, use_browser, chamadas_esperadas):
    async def sem_provisionamento(*args, **kwargs):
        return None

    monkeypatch.setattr(run_fleet, "garantir_maquina", sem_provisionamento)
    chamadas = 0

    async def factory(*args, **kwargs):
        nonlocal chamadas
        chamadas += 1
        return FakeProcess([b"falhou\n"], returncode=1)

    monkeypatch.setattr(asyncio, "create_subprocess_shell", factory)
    results = asyncio.run(
        run_fleet.rodar_maquina(
            "cpu1",
            [task()],
            "chave-sintetica",
            lambda message: None,
            use_browser=use_browser,
        )
    )

    assert chamadas == chamadas_esperadas
    assert results[0]["sucesso"] is False


def test_cancelamento_antes_de_iniciar(tmp_path):
    cancel = tmp_path / "cancel.requested"
    cancel.write_text("cancel", encoding="utf-8")
    with pytest.raises(run_fleet.FleetCancelled):
        asyncio.run(
            run_fleet.rodar_maquina(
                "cpu1",
                [task()],
                "chave-sintetica",
                lambda message: None,
                cancel_path=cancel,
            )
        )


def test_chave_nao_e_interpolada_no_shell():
    chave = "chave-com-'aspa'-sintetica"
    script = run_fleet.gerar_comando_bash("prompt de teste", chave)
    assert chave not in script
    assert base64.b64encode(chave.encode()).decode() in script


@pytest.mark.parametrize("maquina", ["cpu1", "cpu2"])
def test_trembolona_usa_modelo_local_t4_e_nao_injeta_nvidia(maquina):
    script = run_fleet.gerar_comando_bash(
        "prompt de teste", None, use_browser=False, trembolona=True, maquina=maquina
    )

    assert "--model ollama/qwen3.5:4b" in script
    assert "GPU: t4" in script
    assert "ollama serve" in script
    assert "NVIDIA_API_KEY" not in script
    assert "__NVIDIA_KEY_B64__" not in script


@pytest.mark.parametrize("use_browser", [False, True])
def test_trembolona_instala_zstd_antes_do_ollama_no_ubuntu(use_browser):
    script = run_fleet.gerar_comando_bash(
        "prompt de teste", None, use_browser=use_browser, trembolona=True, maquina="cpu1"
    )

    install_zstd = "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq zstd"
    install_ollama = "curl -fsSL https://ollama.com/install.sh | sh"
    assert script.count(install_zstd) == 1
    assert script.count(install_ollama) == 1
    assert script.index(install_zstd) < script.index(install_ollama)


@pytest.mark.parametrize(
    "use_browser,ferramentas",
    [(False, ["web_search"]), (True, ["web_search", "browser"])],
)
def test_trembolona_configura_num_ctx_e_limita_schemas(use_browser, ferramentas):
    script = run_fleet.gerar_comando_bash(
        "prompt de teste", None, use_browser=use_browser, trembolona=True, maquina="cpu1"
    )
    config = config_do_script(script)
    model = config["models"]["providers"]["ollama"]["models"][0]

    assert config["models"]["providers"]["ollama"]["api"] == "openai-completions"
    assert config["models"]["providers"]["ollama"]["baseUrl"] == "http://127.0.0.1:11434/v1"
    assert model["reasoning"] is True
    assert model["contextWindow"] == 16384
    assert model["contextTokens"] == 16384
    assert model["params"]["num_ctx"] == 16384
    assert model["maxTokens"] == 4096
    assert config["plugins"]["entries"]["memory-core"]["enabled"] is False
    assert config["tools"]["allow"] == ferramentas
    assert "export OLLAMA_CONTEXT_LENGTH=16384" in script
    assert '"num_ctx":16384' in script
    assert 'pkill -9 -f "llama-server"' in script
    if not use_browser:
        assert "openclaw gateway --port 18789" in script
        assert "openclaw agent --message" in script
        assert "--json" in script


def test_ia_local_customiza_modelo_e_tpu_v6e1():
    script = run_fleet.gerar_comando_bash(
        "prompt de teste",
        None,
        use_browser=True,
        trembolona=True,
        maquina="cpu4",
        local_model="qwen3-vl:4b",
        resource_override="--tpu V6E1",
    )

    assert "--model ollama/qwen3-vl:4b" in script
    assert "GPU: v6e1" in script
    assert "ollama pull qwen3-vl:4b" in script
    assert "qwen3.5:4b" not in script


def test_modo_normal_nao_baixa_nem_executa_modelo_local():
    script = run_fleet.gerar_comando_bash(
        "prompt de teste", "chave-sintetica", use_browser=False, trembolona=False
    )

    assert "--model nvidia/nemotron-3.5-lightning-30b-a3b" in script
    assert "ollama serve" not in script
    assert "ollama pull" not in script
    assert "--model ollama/" not in script


def test_trembolona_mapeia_duas_t4_e_rejeita_planner_ou_maquinas_extras():
    assert run_fleet.gpu_para_executor("cpu1", True) == ("t4", "--gpu t4")
    assert run_fleet.gpu_para_executor("cpu2", True) == ("t4", "--gpu t4")
    assert run_fleet.gpu_para_executor("cpu4", False) == ("cpu", "")
    for maquina in ("cpu3", "cpu4", "cpu5", "cpu6"):
        with pytest.raises(ValueError, match="somente cpu1 e cpu2"):
            run_fleet.gpu_para_executor(maquina, True)


def test_comunicacao_de_provisionamento_aceita_cancelamento(tmp_path):
    cancel = tmp_path / "cancel.requested"
    cancel.write_text("cancel", encoding="utf-8")

    class FakeCommunicationProcess:
        def __init__(self):
            self.returncode = None
            self.finished = asyncio.Event()

        async def communicate(self):
            await self.finished.wait()
            return b"", b""

        def terminate(self):
            self.returncode = -15
            self.finished.set()

        def kill(self):
            self.returncode = -9
            self.finished.set()

        async def wait(self):
            return self.returncode

    process = FakeCommunicationProcess()
    with pytest.raises(run_fleet.FleetCancelled):
        asyncio.run(
            run_fleet._comunicar_com_timeout(
                process,
                60,
                "teste sintético",
                cancel,
            )
        )
    assert process.returncode == -15


def test_log_da_cli_redige_segredos_na_origem():
    messages = []
    secret = "valor-sintetico-sem-prefixo"

    run_fleet._log(messages.append, f"NVIDIA_API_KEY={secret}")

    assert len(messages) == 1
    assert secret not in messages[0]
    assert "REDACTED" in messages[0]


def test_summary_da_cli_redige_request_e_resultados():
    secret = "valor-sintetico-sem-prefixo"
    results = [{
        "maquina": "cpu1",
        "task": 1,
        "prompt": f"NVIDIA_API_KEY={secret}",
        "sucesso": True,
    }]
    gates = run_fleet.aplicar_gates(results, run_fleet.PROMOTION_GATES_DEFAULTS)

    summary = run_fleet.render_summary(results, gates, f"NVIDIA_API_KEY={secret}")

    assert secret not in summary
    assert "REDACTED" in summary


def test_ollama_remoto_permite_somente_loopback():
    script = run_fleet.gerar_comando_bash(
        "prompt de teste", None, use_browser=False, trembolona=True, maquina="cpu1"
    )

    assert "export OLLAMA_HOST=127.0.0.1" in script
    assert "export OLLAMA_HOST=0.0.0.0" not in script
