import json
import re
import subprocess
import sys

import pytest

from skill.colab_agent_fleet.scripts import run_fleet


@pytest.mark.parametrize("use_browser,trembolona", [
    (False, False),
    (True, False),
    (False, True),
    (True, True),
])
def test_scripts_gerados_tem_sintaxe_bash_valida(use_browser, trembolona):
    script = run_fleet.gerar_comando_bash(
        "prompt com {chaves} e texto livre",
        None if trembolona else "chave-sintetica",
        use_browser=use_browser,
        trembolona=trembolona,
        maquina="cpu1",
    )
    checked = subprocess.run(
        ["bash", "-n"],
        input=script,
        text=True,
        capture_output=True,
        check=False,
    )
    assert checked.returncode == 0, checked.stderr
    assert "--verbose on" not in script
    assert '--json > "$AGENT_JSON" 2> "$AGENT_ERROR"' in script
    assert "OPENCLAW_OUTPUT_EOF" in script


def parser_from_script(tmp_path):
    script = run_fleet.gerar_comando_bash("prompt", "chave-sintetica", use_browser=True)
    match = re.search(
        r"if python3 - \"\$AGENT_JSON\" \"\$AGENT_ERROR\" \"\$RC\" <<'OPENCLAW_OUTPUT_EOF'\n(.*?)\nOPENCLAW_OUTPUT_EOF",
        script,
        re.DOTALL,
    )
    assert match is not None
    path = tmp_path / "parse_agent_output.py"
    path.write_text(match.group(1), encoding="utf-8")
    return path


def test_parser_imprime_apenas_resposta_final_sem_ansi_nem_telemetria(tmp_path):
    parser = parser_from_script(tmp_path)
    payload = {
        "runId": "id-tecnico-que-nao-deve-aparecer",
        "systemPrompt": {"chars": 50037, "prompt": "prompt enorme que não deve aparecer"},
        "result": {
            "payloads": [{"text": "\u001b[32mResposta final útil.\u001b[0m\n\nSegundo parágrafo."}],
            "meta": {"systemPromptReport": {"tools": ["muita", "telemetria"]}},
        },
        "finalAssistantRawText": "texto duplicado que não deve aparecer",
    }
    source = tmp_path / "agent.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    errors = tmp_path / "agent-error.log"
    errors.write_text("progresso técnico escondido em caso de sucesso\n", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(parser), str(source), str(errors), "0"],
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "----- Resultado do agente -----" in result.stdout
    assert "Resposta final útil.\n\nSegundo parágrafo." in result.stdout
    assert "id-tecnico-que-nao-deve-aparecer" not in result.stdout
    assert "prompt enorme" not in result.stdout
    assert "texto duplicado" not in result.stdout
    assert "progresso técnico" not in result.stdout
    assert "\x1b" not in result.stdout
    assert len(result.stdout) < 300


def test_parser_usa_terminal_reply_como_fallback(tmp_path):
    parser = parser_from_script(tmp_path)
    source = tmp_path / "agent.json"
    source.write_text(json.dumps({"terminalReply": {"text": "Resposta de fallback."}}), encoding="utf-8")
    errors = tmp_path / "agent-error.log"
    errors.write_text("", encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(parser), str(source), str(errors), "0"],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0
    assert "Resposta de fallback." in result.stdout


def test_json_invalido_falha_sem_despejar_conteudo_bruto(tmp_path):
    parser = parser_from_script(tmp_path)
    source = tmp_path / "agent.json"
    source.write_text('{"telemetria": "conteúdo bruto que não deve ser despejado"', encoding="utf-8")
    errors = tmp_path / "agent-error.log"
    errors.write_text("\u001b[31merro remoto curto\u001b[0m\n" + "x" * 1000, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(parser), str(source), str(errors), "0"],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1
    assert "JSONDecodeError" in result.stdout
    assert "conteúdo bruto" not in result.stdout
    assert "erro remoto curto" in result.stdout
    assert "\x1b" not in result.stdout
    assert "x" * 301 not in result.stdout


def test_strip_ansi_remove_cores_do_stream():
    assert run_fleet._strip_ansi("\x1b[38;2;0;229;204mOK\x1b[0m") == "OK"
