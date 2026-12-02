#!/usr/bin/env python3
"""
Executa um fleet plan validado nas máquinas Colab.
- Pipeline staggered (60s entre máquinas) para evitar SQLite lock
- Health-check do gateway antes de disparar agente
- Agrega resultados JSONL + aplica promotion gates
- Gera markdown summary

Suporte a IA LOCAL:
- Modelo e recursos dos executores configuráveis por run via localConfig
- Padrão: cpu1/T4 e cpu2/T4; planner separado em cpu3/L4
- Aceita até 2 T4, 2 L4 e 3 TPU V6E1 somando planner e executores
- NÃO usa NVIDIA_API_KEY nos executores locais
"""

import argparse
import asyncio
import base64
import inspect
import json
import math
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:  # Suporta import pelo pacote e execução direta do script.
    from .fleet_public_safety import redact_text, sanitize_for_public
except ImportError:  # pragma: no cover - caminho usado por ``python arquivo.py``
    from fleet_public_safety import redact_text, sanitize_for_public


class FleetCancelled(Exception):
    """Execução cancelada cooperativamente pelo orquestrador."""


def _cancel_requested(cancel_path: str | Path | None) -> bool:
    return cancel_path is not None and Path(cancel_path).exists()


def _validar_nome_maquina(maquina: str) -> None:
    if not re.fullmatch(r"cpu[1-6]", maquina):
        raise ValueError(f"Nome de máquina inválido: {maquina!r}")


async def _emit_event(event_callback, **event) -> None:
    if event_callback is None:
        return
    resultado = event_callback(event)
    if inspect.isawaitable(resultado):
        await resultado


def _log(callback_log, message) -> None:
    """Redige na origem para proteger tanto o worker Web quanto a CLI."""
    callback_log(redact_text(str(message)))


async def _encerrar_processo(proc) -> None:
    if proc.returncode is not None:
        return
    try:
        proc.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=5)
    except (TimeoutError, ProcessLookupError):
        try:
            proc.kill()
        except ProcessLookupError:
            return
        await proc.wait()


async def _comunicar_com_timeout(
    proc,
    timeout: int,
    descricao: str,
    cancel_path: str | Path | None = None,
):
    communication = asyncio.create_task(proc.communicate())
    deadline = asyncio.get_running_loop().time() + timeout
    try:
        while True:
            if _cancel_requested(cancel_path):
                await _encerrar_processo(proc)
                await communication
                raise FleetCancelled(f"Cancelamento solicitado em {descricao}")
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                await _encerrar_processo(proc)
                await communication
                raise RuntimeError(f"Timeout de {timeout}s em {descricao}")
            try:
                return await asyncio.wait_for(
                    asyncio.shield(communication),
                    timeout=min(1, remaining),
                )
            except TimeoutError:
                pass
    except asyncio.CancelledError:
        await _encerrar_processo(proc)
        await communication
        raise


async def _limpar_processos_remotos(maquina: str, callback_log) -> None:
    """Melhor esforço: encerra agente/gateway sem desligar a sessão Colab."""
    _log(callback_log, f"🧹 {maquina}: limpando processos remotos após cancelamento...")
    proc = await asyncio.create_subprocess_shell(
        f"colab ssh -s {maquina}",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    proc.stdin.write(
        b'pkill -f "openclaw agent" 2>/dev/null || true\n'
        b'pkill -f "openclaw[- ]gateway" 2>/dev/null || true\n'
        b'pkill -f "ollama serve" 2>/dev/null || true\n'
        b'pkill -f "llama-server" 2>/dev/null || true\n'
        b"exit\n"
    )
    proc.stdin.close()
    try:
        await asyncio.wait_for(proc.wait(), timeout=15)
    except TimeoutError:
        await _encerrar_processo(proc)
        _log(callback_log, f"⚠️ {maquina}: limpeza remota excedeu o tempo limite.")


BROWSER_CAPTURE_REMOTE_DIR = "/root/.openclaw/media/browser"
BROWSER_CAPTURE_MAX_BYTES = 15_000_000
BROWSER_CAPTURE_MAX_PER_MACHINE = 12
BROWSER_CAPTURE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\.(?:png|jpe?g|webp)", re.IGNORECASE)

_REMOTE_CAPTURE_LISTING = r"""python3 - <<'PY'
import json
import re
from pathlib import Path

root = Path('/root/.openclaw/media/browser')
name_pattern = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}\.(?:png|jpe?g|webp)', re.I)
items = []
if root.is_dir():
    for path in root.iterdir():
        if path.is_symlink() or not path.is_file() or not name_pattern.fullmatch(path.name):
            continue
        stat = path.stat()
        items.append({'name': path.name, 'size': stat.st_size, 'mtimeNs': stat.st_mtime_ns})
print('CAPTURES_JSON=' + json.dumps(items, separators=(',', ':')))
PY
exit
"""


def _capture_index(items: list[dict]) -> dict[str, dict]:
    """Valida os metadados remotos e impede que nomes virem comandos ou caminhos."""
    indexed = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        size = item.get("size")
        mtime_ns = item.get("mtimeNs")
        if (
            isinstance(name, str)
            and BROWSER_CAPTURE_NAME.fullmatch(name)
            and isinstance(size, int)
            and size >= 0
            and isinstance(mtime_ns, int)
        ):
            indexed[name] = {"name": name, "size": size, "mtimeNs": mtime_ns}
    return indexed


def _new_browser_captures(before: dict[str, dict], current: dict[str, dict]) -> list[dict]:
    """Somente arquivos criados ou alterados depois do inventário inicial da run."""
    new_items = [
        item
        for name, item in current.items()
        if name not in before
        or before[name]["size"] != item["size"]
        or before[name]["mtimeNs"] != item["mtimeNs"]
    ]
    return sorted(new_items, key=lambda item: (item["mtimeNs"], item["name"]))


async def _list_browser_captures(
    maquina: str,
    cancel_path: str | Path | None = None,
) -> dict[str, dict]:
    _validar_nome_maquina(maquina)
    proc = await asyncio.create_subprocess_shell(
        f"colab ssh -s {maquina}",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    assert proc.stdin is not None
    proc.stdin.write(_REMOTE_CAPTURE_LISTING.encode("utf-8"))
    proc.stdin.close()
    output, _ = await _comunicar_com_timeout(
        proc,
        45,
        f"inventário de capturas em {maquina}",
        cancel_path,
    )
    text = output.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"Falha ao listar capturas em {maquina}: {text[-200:]}")
    marker = next(
        (line for line in reversed(text.splitlines()) if line.startswith("CAPTURES_JSON=")),
        None,
    )
    if marker is None:
        raise RuntimeError(f"Inventário de capturas ausente em {maquina}")
    payload = json.loads(marker.removeprefix("CAPTURES_JSON="))
    if not isinstance(payload, list):
        raise RuntimeError(f"Inventário de capturas inválido em {maquina}")
    return _capture_index(payload)


def _valid_capture_content(path: Path) -> bool:
    suffix = path.suffix.lower()
    with path.open("rb") as handle:
        header = handle.read(12)
    if suffix == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if suffix == ".webp":
        return len(header) == 12 and header[:4] == b"RIFF" and header[8:] == b"WEBP"
    return False


async def _download_new_browser_captures(
    maquina: str,
    before: dict[str, dict],
    destination: str | Path,
    callback_log,
    cancel_path: str | Path | None = None,
) -> list[str]:
    """Baixa capturas novas sem transformar falha de mídia em falha da missão."""
    current = await _list_browser_captures(maquina, cancel_path)
    new_items = _new_browser_captures(before, current)
    if len(new_items) > BROWSER_CAPTURE_MAX_PER_MACHINE:
        _log(
            callback_log,
            f"⚠️ {maquina}: {len(new_items)} capturas novas; "
            f"baixando somente as {BROWSER_CAPTURE_MAX_PER_MACHINE} mais recentes."
        )
        new_items = new_items[-BROWSER_CAPTURE_MAX_PER_MACHINE:]
    if not new_items:
        _log(callback_log, f"📸 {maquina}: nenhuma captura nova do browser.")
        return []

    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination.chmod(0o700)
    downloaded = []
    for item in new_items:
        name = item["name"]
        if item["size"] > BROWSER_CAPTURE_MAX_BYTES:
            _log(callback_log, f"⚠️ {maquina}: captura {name} excede 15 MB e foi ignorada.")
            continue
        target = destination / name
        temporary = destination / f".part-{name}"
        temporary.unlink(missing_ok=True)
        try:
            proc = await asyncio.create_subprocess_exec(
                "colab",
                "download",
                "-s",
                maquina,
                f"{BROWSER_CAPTURE_REMOTE_DIR}/{name}",
                str(temporary),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            output, _ = await _comunicar_com_timeout(
                proc,
                90,
                f"download da captura {name} de {maquina}",
                cancel_path,
            )
            valid = (
                proc.returncode == 0
                and temporary.is_file()
                and temporary.stat().st_size == item["size"]
                and temporary.stat().st_size <= BROWSER_CAPTURE_MAX_BYTES
                and _valid_capture_content(temporary)
            )
            if not valid:
                detail = output.decode("utf-8", errors="replace")[-160:]
                raise RuntimeError(f"arquivo ausente, incompleto ou inválido: {detail}")
            temporary.chmod(0o600)
            temporary.replace(target)
            downloaded.append(name)
        except FleetCancelled:
            temporary.unlink(missing_ok=True)
            raise
        except Exception as exc:
            temporary.unlink(missing_ok=True)
            _log(callback_log, f"⚠️ {maquina}: falha ao baixar captura {name}: {exc}")

    _log(callback_log, f"📸 {maquina}: {len(downloaded)} captura(s) nova(s) anexada(s) à run.")
    return downloaded


# ─── CONFIG ────────────────────────────────────────────────────────
LOCAL_CONTEXT_TOKENS = 16384  # 32k causa OOM; 8k não comporta o gateway + ferramentas

TREMBOLONA_GPUS = {
    "cpu1": ("t4", "--gpu t4"),
    "cpu2": ("t4", "--gpu t4"),
}


def gpu_para_executor(
    maquina: str,
    trembolona: bool,
    resource_override: str | None = None,
) -> tuple[str, str]:
    """Resolve o recurso do executor, com flags customizadas já validadas."""
    if not trembolona:
        return "cpu", ""
    if resource_override is not None:
        labels = {"--gpu t4": "t4", "--gpu l4": "l4", "--tpu V6E1": "v6e1"}
        if resource_override not in labels:
            raise ValueError(f"Recurso inválido para {maquina}: {resource_override}")
        return labels[resource_override], resource_override
    if maquina not in TREMBOLONA_GPUS:
        raise ValueError("IA LOCAL usa somente cpu1 e cpu2 por padrão; informe localConfig para customizar")
    return TREMBOLONA_GPUS[maquina]


ANSI_ESCAPE = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")


def _strip_ansi(text: str) -> str:
    return ANSI_ESCAPE.sub("", text)


def _agent_response_from_payload(data: dict) -> str:
    """Extrai somente a resposta visível, descartando prompts, traces e telemetria."""
    if not isinstance(data, dict):
        return ""
    result = data.get("result")
    payloads = result.get("payloads") if isinstance(result, dict) else data.get("payloads")
    texts = []
    if isinstance(payloads, list):
        for payload in payloads:
            if isinstance(payload, dict) and isinstance(payload.get("text"), str):
                if payload["text"].strip():
                    texts.append(payload["text"].strip())
    if texts:
        return _strip_ansi("\n\n".join(texts))
    for key in ("terminalReply", "finalAssistantVisibleText", "finalAssistantRawText"):
        value = data.get(key)
        if isinstance(value, dict):
            value = value.get("text")
        if isinstance(value, str) and value.strip():
            return _strip_ansi(value.strip())
    return ""


_AGENT_OUTPUT_DRIVER = r"""
import json
import re
import sys
from pathlib import Path

__PARSER_DEFINITIONS__

json_path = Path(sys.argv[1])
error_path = Path(sys.argv[2])
return_code = int(sys.argv[3])


def print_error_log():
    try:
        lines = [_strip_ansi(line).strip() for line in error_path.read_text(encoding="utf-8", errors="replace").splitlines()]
        lines = [line for line in lines if line]
        for line in lines[-8:]:
            print(line[:300])
    except OSError:
        pass


try:
    raw = json_path.read_text(encoding="utf-8", errors="replace")
    if len(raw.encode("utf-8")) > 20_000_000:
        raise ValueError("resposta maior que 20 MB")
    payload = json.loads(raw)
    response_text = _agent_response_from_payload(payload)
except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
    print(f"[ERRO] Não foi possível interpretar a resposta do OpenClaw ({type(exc).__name__}).")
    print_error_log()
    sys.exit(1)

if not response_text:
    print("[ERRO] O OpenClaw não retornou texto final.")
    print_error_log()
    sys.exit(1)

print("----- Resultado do agente -----")
print(response_text)
if return_code != 0:
    print(f"[ERRO] OpenClaw retornou código {return_code}.")
    print_error_log()
"""


def build_script_agente(
    use_browser: bool,
    trembolona: bool = False,
    maquina: str = "cpu1",
    local_model: str | None = None,
    resource_override: str | None = None,
) -> str:
    """Gera o script do agente com ou sem browser tool. JSON gerado via json.dumps para ser válido."""
    import json as _json

    gpu_type, _ = gpu_para_executor(maquina, trembolona, resource_override)
    model_id = local_model or "qwen3.5:4b"

    browser_install = r"""
# Browser tool (Google Chrome)
if [ "{use_browser_str}" = "true" ]; then
    echo "[*] Instalando Google Chrome..."
    wget -q https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
    { apt-get update -qq && apt-get install -y -qq ./google-chrome-stable_current_amd64.deb; } > /tmp/browser-install.log 2>&1
    echo "[*] Browser pronto."
fi
""".replace("{use_browser_str}", "true" if use_browser else "false")

    # Build config based on trembolona mode
    if trembolona:
        # Local AI config (Ollama + Qwen3.5)
        config = {
            "gateway": {
                "port": 18789,
                "mode": "local",
                "bind": "loopback",
                "auth": {"mode": "token", "token": "opencrawl-fleet-token"}
            },
            "models": {
                "providers": {
                    "ollama": {
                        "baseUrl": "http://127.0.0.1:11434/v1",
                        "api": "openai-completions",
                        "apiKey": "ollama-local",
                        "models": [{
                            "id": "qwen3.5:4b",
                            "name": "qwen3.5:4b",
                            "reasoning": True,
                            "input": ["text", "image"],
                            "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
                            "contextWindow": 32768,
                            # No provider nativo, contextTokens/params.num_ctx são
                            # enviados ao Ollama; contextWindow sozinho não basta.
                            "contextTokens": 32768,
                            "maxTokens": 4096,
                            "params": {"num_ctx": 32768}
                        }]
                    }
                }
            },
            "agents": {
                "defaults": {
                    "model": {"primary": "ollama/qwen3.5:4b"},
                    "workspace": "/root/.openclaw/workspace",
                    "maxConcurrent": 1,
                    "timeoutSeconds": 1800
                }
            },
            "channels": {
                "telegram": {"enabled": False}
            },
            "tools": {
                "profile": "full",
                # Evita enviar dezenas de schemas ao modelo local de 32k.
                "allow": ["web_search", "browser"] if use_browser else ["web_search"],
                "web": {
                    "search": {
                        "enabled": True,
                        "provider": "duckduckgo",
                        "maxResults": 10,
                        "timeoutSeconds": 30,
                        "cacheTtlMinutes": 15
                    },
                    "fetch": {"enabled": True, "maxCharsCap": 30000}
                }
            },
            "plugins": {
                "enabled": True,
                "allow": ["duckduckgo", "browser"] if use_browser else ["duckduckgo"],
                "entries": {
                    "duckduckgo": {
                        "enabled": True,
                        "config": {"webSearch": {"region": "br-pt", "safeSearch": "moderate"}}
                    },
                    # Runs isoladas não usam memória persistente; evita >10k tokens de sistema.
                    "memory-core": {"enabled": False},
                    **({"browser": {"enabled": True, "config": {}}} if use_browser else {})
                }
            },
            "browser": {
                "enabled": use_browser,
                "defaultProfile": "openclaw"
            }
        }
    else:
        # Original NVIDIA API config
        config = {
            "models": {
                "providers": {
                    "nvidia": {
                        "baseUrl": "https://integrate.api.nvidia.com/v1",
                        "api": "openai-completions",
                        "apiKey": "$NVIDIA_API_KEY"
                    }
                }
            },
            "agents": {
                "defaults": {
                    "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
                    "timeoutSeconds": 1800
                },
                "entries": {
                    "main": {
                        "tools": {
                            "allow": ["group:web", "browser"]
                        }
                    }
                }
            },
            "gateway": {
                "mode": "local",
                "bind": "loopback",
                "port": 3456,
                "auth": {"mode": "token", "token": "opencrawl-fleet-token"}
            },
            "tools": {
                "allow": ["group:web"],
            },
            "plugins": {
                "enabled": True,
                "allow": ["duckduckgo"],
                "entries": {
                    "duckduckgo": {
                        "enabled": True,
                        "config": {
                            "webSearch": {
                                "region": "br-pt",
                                "safeSearch": "moderate"
                            }
                        }
                    }
                }
            }
        }

    if use_browser:
        if not trembolona:
            config["tools"]["allow"] = ["*"]  # allow all tools including browser plugin tools
            config["agents"]["entries"]["main"]["tools"]["allow"] = ["*"]
        config["tools"]["web"] = {
            "search": {
                "enabled": True,
                "provider": "duckduckgo",
                "maxResults": 10,
                "timeoutSeconds": 30,
                "cacheTtlMinutes": 15
            },
            "fetch": {
                "enabled": True,
                "maxCharsCap": 30000
            }
        }
        config["browser"] = {
            "enabled": True,
            "defaultProfile": "openclaw",
            "headless": True,
            "noSandbox": True,
            "profiles": {
                "openclaw": {
                    "driver": "openclaw",
                    "engine": "chromium",
                    "cdpPort": 9222
                }
            }
        }
        # Add browser plugin to config
        if not trembolona:
            config["plugins"]["allow"].append("browser")
            config["plugins"]["entries"]["browser"] = {
                "enabled": True,
                "config": {}
            }
    else:
        if not trembolona:
            config["tools"]["web"] = {
                "search": {
                    "enabled": True,
                    "provider": "duckduckgo",
                    "maxResults": 10,
                    "timeoutSeconds": 30,
                    "cacheTtlMinutes": 15
                }
            }

    config_json = _json.dumps(config, indent=2)

    use_browser_str = "true" if use_browser else "false"

    tool_rules = r"""
FERRAMENTAS DISPONÍVEIS:
1. web_search — pesquisa rápida, fatos públicos, múltiplas fontes (DuckDuckGo)
2. browser — navegação real com Chromium (ID exato: "browser")

USO DA FERRAMENTA BROWSER (fluxo obrigatório para interagir com páginas):
1. {"action": "navigate", "url": "https://..."} — navega para a página
2. {"action": "snapshot"} — tira um snapshot da página que retorna REFS (IDs) de cada elemento clicável (botões, inputs, links)
3. {"action": "act", "kind": "type"/"click", "ref": "e12", "text": "..."} — usa os REFS do snapshot para digitar em campos e clicar em botões
   - Para preencher um campo: snapshot → achar o ref do input → act kind=type ref=eXX text="valor"
   - Para clicar num botão: snapshot → achar o ref do botão → act kind=click ref=eXX
4. {"action": "screenshot"} — tira screenshot visual
5. {"action": "text"} — extrai texto visível da página

RECUPERAÇÃO DE ERROS DO BROWSER (MUITO IMPORTANTE):
- Os REFS ficam INVÁLIDOS toda vez que a página muda (após navigate, act, screenshot ou re-render).
  NUNCA reutilize um ref de snapshot antigo — sempre faça snapshot de novo antes do próximo act.
- Se uma ação falhar com "Unknown ref ..." ou "timed out ... unknown outcome":
  1. NÃO repita a mesma ação com o mesmo ref.
  2. Faça {"action": "snapshot"} (ou {"action": "text"}) para ver o estado ATUAL da página.
  3. Use os refs NOVOS do snapshot para continuar.
- Se navigate der timeout: tente 1 vez de novo; se falhar de novo, faça snapshot para ver em que página o browser está.
- Se a MESMA ação falhar 2 vezes seguidas, pare de tentar e descreva o que aconteceu no relatório final.

EXEMPLO DE LOGIN:
- navigate url=https://site.com/login
- snapshot (pega refs: e5=campo email, e6=campo senha, e7=botão entrar)
- act kind=type ref=e5 text="email@exemplo.com"
- act kind=type ref=e6 text="senha123"
- act kind=click ref=e7
- navigate ou snapshot para ver a home após login

REGRAS DE USO:
- Use web_search SEMPRE que possível (mais rápido, leve, múltiplas fontes)
- Use browser SÓ quando necessário: login, formulários, clicar, screenshot, sites com JS pesado
- NÃO use browser para pesquisa simples de fatos públicos""" if use_browser else r"""
REGRAS OBRIGATÓRIAS:
1. Sua ÚNICA ferramenta é web_search. Não tente usar nenhuma outra.
2. Ao chamar web_search, os argumentos DEVEM ser no formato exato: {"query": "texto da pesquisa", "count": 5}
   - Parâmetro obrigatório: query (string) — NUNCA use outro nome como 'args', 'limit', 'q', 'search'
   - Parâmetro opcional: count (número de 1 a 10) — NUNCA use 'limit'
3. Chame web_search pelo menos 2 vezes com ângulos diferentes antes de responder.
4. Baseie sua resposta EXCLUSIVAMENTE nos resultados retornados por web_search.
5. Se web_search retornar erro de argumentos, corrija para {"query": "..."} e tente de novo."""

    # Gateway startup script - different for trembolona vs non-trembolona
    if trembolona:
        browser_gateway_start = rf"""
# Inicia Ollama + modelo local
echo "[*] Parando Ollama anterior se houver..."
pkill -9 -f "ollama serve" 2>/dev/null || true
pkill -9 -f "llama-server" 2>/dev/null || true
sleep 2

echo "[*] Instalando Ollama se necessário..."
if ! command -v ollama &> /dev/null; then
    echo "[*] Instalando zstd (obrigatório para extrair o Ollama no Ubuntu)..."
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq zstd
    curl -fsSL https://ollama.com/install.sh | sh
fi

echo "[*] Subindo servidor Ollama..."
export OLLAMA_HOST=127.0.0.1
export OLLAMA_CONTEXT_LENGTH=32768
export OLLAMA_KEEP_ALIVE=24h
export OLLAMA_FLASH_ATTENTION=1
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_GPU_OVERHEAD=0
export OLLAMA_MAX_LOADED_MODELS=1
nohup ollama serve > /tmp/ollama.log 2>&1 &
OLLAMA_PID=$!

# Aguarda Ollama ficar pronto
echo "[*] Aguardando Ollama ficar pronto..."
OLLAMA_READY=false
for i in $(seq 1 30); do
    sleep 2
    if curl -s http://localhost:11434/api/tags > /dev/null; then
        echo "[*] Ollama pronto após $((i*2))s"
        OLLAMA_READY=true
        break
    fi
done
if [ "$OLLAMA_READY" != "true" ]; then
    echo "[ERRO] Ollama não ficou pronto."
    tail -20 /tmp/ollama.log
    exit 70
fi

# Pull modelo se necessário
echo "[*] Verificando modelo qwen3.5:4b..."
if ! ollama list | grep -q "qwen3.5:4b"; then
    echo "[*] Baixando qwen3.5:4b (pode levar alguns minutos)..."
    ollama pull qwen3.5:4b > /tmp/pull.log 2>&1 || echo "⚠️ Falha no download (veja /tmp/pull.log)"
fi

# Warm up
echo "[*] Warm up do modelo..."
curl -s -X POST http://localhost:11434/api/generate \
    -H "Content-Type: application/json" \
    -d '{{"model":"qwen3.5:4b","prompt":"Hi","stream":false,"options":{{"num_ctx":32768,"num_predict":20}}}}' > /dev/null
echo "[*] Modelo aquecido."

# Browser tool setup
{browser_install}

# Inicia gateway OpenClaw para browser tool
echo "[*] Parando gateway anterior se houver..."
pkill -9 -f "openclaw[- ]gateway" 2>/dev/null || true
sleep 3
echo "[*] Iniciando OpenClaw Gateway..."
export OPENCLAW_GATEWAY_TOKEN="opencrawl-fleet-token"
export OPENCLAW_CONFIG_PATH="/root/.openclaw/openclaw.json"
openclaw gateway --port 18789 --token "$OPENCLAW_GATEWAY_TOKEN" > /tmp/gateway.log 2>&1 &
GATEWAY_PID=$!

# Aguarda gateway ficar TOTALMENTE pronto
echo "[*] Aguardando gateway ficar totalmente pronto..."
GATEWAY_READY=false
for i in $(seq 1 25); do
    sleep 4
    if strings /tmp/gateway.log 2>/dev/null | grep -q "post-ready.startup-maintenance"; then
        echo "[*] Gateway totalmente pronto após $((i*4))s (post-ready)"
        GATEWAY_READY=true
        break
    fi
done
if [ "$GATEWAY_READY" != "true" ]; then
    echo "[ERRO] Gateway não ficou pronto dentro do tempo limite."
    strings /tmp/gateway.log 2>/dev/null | tail -20 || true
    pkill -9 -f "openclaw[- ]gateway" 2>/dev/null || true
    exit 70
fi
# Verifica porta e plugins
if ss -tln 2>/dev/null | grep -q ":18789 "; then
    echo "[*] Gateway OK (porta 18789 ativa)."
else
    echo "[AVISO] Porta 18789 não está escutando!"
    strings /tmp/gateway.log | tail -20
fi
""" if use_browser else """
# Inicia Ollama + modelo local (sem browser)
echo "[*] Parando Ollama anterior se houver..."
pkill -9 -f "ollama serve" 2>/dev/null || true
pkill -9 -f "llama-server" 2>/dev/null || true
sleep 2

echo "[*] Instalando Ollama se necessário..."
if ! command -v ollama &> /dev/null; then
    echo "[*] Instalando zstd (obrigatório para extrair o Ollama no Ubuntu)..."
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq zstd
    curl -fsSL https://ollama.com/install.sh | sh
fi

echo "[*] Subindo servidor Ollama..."
export OLLAMA_HOST=127.0.0.1
export OLLAMA_CONTEXT_LENGTH=32768
export OLLAMA_KEEP_ALIVE=24h
export OLLAMA_FLASH_ATTENTION=1
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_GPU_OVERHEAD=0
export OLLAMA_MAX_LOADED_MODELS=1
nohup ollama serve > /tmp/ollama.log 2>&1 &
OLLAMA_PID=$!

# Aguarda Ollama ficar pronto
echo "[*] Aguardando Ollama ficar pronto..."
OLLAMA_READY=false
for i in $(seq 1 30); do
    sleep 2
    if curl -s http://localhost:11434/api/tags > /dev/null; then
        echo "[*] Ollama pronto após $((i*2))s"
        OLLAMA_READY=true
        break
    fi
done
if [ "$OLLAMA_READY" != "true" ]; then
    echo "[ERRO] Ollama não ficou pronto."
    tail -20 /tmp/ollama.log
    exit 70
fi

# Pull modelo se necessário
echo "[*] Verificando modelo qwen3.5:4b..."
if ! ollama list | grep -q "qwen3.5:4b"; then
    echo "[*] Baixando qwen3.5:4b (pode levar alguns minutos)..."
    ollama pull qwen3.5:4b > /tmp/pull.log 2>&1 || echo "⚠️ Falha no download (veja /tmp/pull.log)"
fi

# Warm up
echo "[*] Warm up do modelo..."
curl -s -X POST http://localhost:11434/api/generate \
    -H "Content-Type: application/json" \
    -d '{"model":"qwen3.5:4b","prompt":"Hi","stream":false,"options":{"num_ctx":32768,"num_predict":20}}' > /dev/null
echo "[*] Modelo aquecido."

# Gateway também é necessário para o plugin web_search sem browser.
echo "[*] Parando gateway anterior se houver..."
pkill -9 -f "openclaw[- ]gateway" 2>/dev/null || true
sleep 3
echo "[*] Iniciando OpenClaw Gateway..."
export OPENCLAW_GATEWAY_TOKEN="opencrawl-fleet-token"
export OPENCLAW_CONFIG_PATH="/root/.openclaw/openclaw.json"
openclaw gateway --port 18789 --token "$OPENCLAW_GATEWAY_TOKEN" > /tmp/gateway.log 2>&1 &
GATEWAY_PID=$!
echo "[*] Aguardando gateway ficar totalmente pronto..."
GATEWAY_READY=false
for i in $(seq 1 25); do
    sleep 4
    if strings /tmp/gateway.log 2>/dev/null | grep -q "post-ready.startup-maintenance"; then
        echo "[*] Gateway totalmente pronto após $((i*4))s (post-ready)"
        GATEWAY_READY=true
        break
    fi
done
if [ "$GATEWAY_READY" != "true" ]; then
    echo "[ERRO] Gateway não ficou pronto dentro do tempo limite."
    strings /tmp/gateway.log 2>/dev/null | tail -20 || true
    pkill -9 -f "openclaw[- ]gateway" 2>/dev/null || true
    exit 70
fi
if ss -tln 2>/dev/null | grep -q ":18789 "; then
    echo "[*] Gateway OK (porta 18789 ativa)."
else
    echo "[AVISO] Porta 18789 não está escutando!"
    strings /tmp/gateway.log | tail -20
fi
"""
    else:
        browser_gateway_start = r"""
# Inicia gateway para browser tool (necessário para tool browser)
echo "[*] Parando gateway anterior se houver..."
pkill -9 -f "openclaw[- ]gateway" 2>/dev/null || true
sleep 3
echo "[*] Iniciando OpenClaw Gateway..."
export OPENCLAW_GATEWAY_TOKEN="opencrawl-fleet-token"
export OPENCLAW_CONFIG_PATH="/root/.openclaw/openclaw.json"
openclaw gateway --port 3456 --token "$OPENCLAW_GATEWAY_TOKEN" > /tmp/gateway.log 2>&1 &
GATEWAY_PID=$!
# Aguarda gateway ficar TOTALMENTE pronto (post-ready = todos os sidecars e plugins prontos)
# Em 53 logs de runs, o pós-ready levou 30-70s (mediana 50s); o timeout real é 100s.
# Se o agent rodar antes de "post-ready.startup-maintenance", o browser tool não aparece.
echo "[*] Aguardando gateway ficar totalmente pronto..."
GATEWAY_READY=false
for i in $(seq 1 20); do
    sleep 5
    if strings /tmp/gateway.log 2>/dev/null | grep -q "post-ready.startup-maintenance"; then
        echo "[*] Gateway totalmente pronto após $((i*5))s (post-ready)"
        GATEWAY_READY=true
        break
    fi
done
if [ "$GATEWAY_READY" != "true" ]; then
    echo "[ERRO] Gateway não ficou pronto dentro do tempo limite."
    strings /tmp/gateway.log 2>/dev/null | tail -20 || true
    pkill -9 -f "openclaw[- ]gateway" 2>/dev/null || true
    exit 70
fi
# Verifica porta e plugins
if ss -tln 2>/dev/null | grep -q ":3456 "; then
    echo "[*] Gateway OK (porta 3456 ativa)."
else
    echo "[AVISO] Porta 3456 não está escutando!"
    strings /tmp/gateway.log | tail -20
fi
# Verifica se browser plugin carregou
echo "[*] Verificando plugins no gateway log..."
strings /tmp/gateway.log | grep "http server listening" || echo "[AVISO] Linha de plugins não encontrada"
""" if use_browser else ""

    # Define template variables for substitution
    trembolona_str = "true" if trembolona else "false"
    trembolona_nvidia_key = "" if trembolona else 'export NVIDIA_API_KEY="$(echo \'__NVIDIA_KEY_B64__\' | base64 -d)"'
    agent_model = f"ollama/{model_id}" if trembolona else "nvidia/nemotron-3.5-lightning-30b-a3b"
    local_cleanup = (
        'pkill -9 -f "ollama serve" 2>/dev/null || true\n'
        'pkill -9 -f "llama-server" 2>/dev/null || true'
        if trembolona else ""
    )

    parser_definitions = (
        f"ANSI_ESCAPE = re.compile({ANSI_ESCAPE.pattern!r})\n\n"
        + inspect.getsource(_strip_ansi)
        + "\n"
        + inspect.getsource(_agent_response_from_payload)
    )
    agent_output_parser = _AGENT_OUTPUT_DRIVER.replace("__PARSER_DEFINITIONS__", parser_definitions)

    script = rf"""
set -euo pipefail
echo "===== [$(hostname)] Iniciando tarefa ====="
echo "[*] IA LOCAL: {trembolona_str}"
echo "[*] Máquina: {maquina} (GPU: {gpu_type})"

# 1. OpenClaw
if ! command -v openclaw &> /dev/null; then
    echo "[*] Instalando OpenClaw..."
    if ! {{ curl -fsSL https://openclaw.ai/install.sh | bash; }} > /tmp/openclaw-install.log 2>&1; then
        echo "[ERRO] Falha ao instalar OpenClaw. Últimas linhas do instalador:"
        tail -12 /tmp/openclaw-install.log
        exit 1
    fi
    export PATH="$HOME/.openclaw/bin:$PATH"
    echo "[*] OpenClaw instalado."
else
    echo "[*] OpenClaw já instalado."
fi

# 2. Plugin web-search (usa plugin oficial @openclaw/duckduckgo-plugin)
echo "[*] Preparando plugin duckduckgo..."
openclaw plugins install @openclaw/duckduckgo-plugin --force --accept-capabilities > /tmp/plugin-duckduckgo.log 2>&1 \
    || echo "[AVISO] Plugin duckduckgo não pôde ser reinstalado; tentando usar a versão existente."
openclaw plugins enable duckduckgo >> /tmp/plugin-duckduckgo.log 2>&1 || true

# 2b. Browser plugin (necessário para ferramenta browser)
{browser_install}
# Instalar plugin de browser se habilitado
if [ "{use_browser_str}" = "true" ]; then
    echo "[*] Preparando plugin browser..."
    openclaw plugins install @openclaw/browser-plugin --force --accept-capabilities > /tmp/plugin-browser.log 2>&1 \
        || echo "[AVISO] Pacote browser externo indisponível; usando o suporte integrado."
    openclaw plugins enable browser >> /tmp/plugin-browser.log 2>&1 || true
fi

# 3. Para gateway antes de configurar
pkill -9 -f "openclaw[- ]gateway" 2>/dev/null || true
sleep 2

# 4. Config completa
echo "[*] Escrevendo config..."
mkdir -p /root/.openclaw
{trembolona_nvidia_key}
cat > /root/.openclaw/openclaw.json << 'JSONEOF'
{config_json}
JSONEOF

# Valida config
echo "[*] Validando config..."
openclaw config validate > /tmp/openclaw-config-check.log 2>&1 \
    || echo "[AVISO] A validação da config retornou aviso; continuando com os valores gerados."

# 5. Executar agente
echo "[*] Disparando agente..."
echo '__PROMPT_B64__' | base64 -d > /tmp/missao.txt
# Regras + tarefa vão para arquivo via heredoc com delimitador quoted ('PROMPTEOF'):
# assim aspas, $ e crases no texto são 100% literais e o bash NÃO interpreta nada
cat > /tmp/prompt_final.txt << 'PROMPTEOF'
{tool_rules}

TAREFA:
PROMPTEOF
cat /tmp/missao.txt >> /tmp/prompt_final.txt
PROMPT_FINAL="$(cat /tmp/prompt_final.txt)"

# --code-mode direct = tool surface normal (não Code Mode)
# tools.allow=["group:web"] já está no openclaw.json
{browser_gateway_start}
# Mesmo com falha do agente, registra o código e executa a limpeza do gateway.
# O JSON completo fica somente em /tmp para diagnóstico; o console recebe o texto final.
AGENT_JSON="/tmp/openclaw-agent-result.json"
AGENT_ERROR="/tmp/openclaw-agent-error.log"
rm -f "$AGENT_JSON" "$AGENT_ERROR"
set +e
if [ "{trembolona_str}" = "true" ] || [ "{use_browser_str}" = "true" ]; then
    # IA LOCAL sempre usa o gateway; no modo normal, somente com browser.
    export OPENCLAW_GATEWAY_TOKEN="opencrawl-fleet-token"
    export OPENCLAW_CONFIG_PATH="/root/.openclaw/openclaw.json"
    # Verifica saúde do gateway antes de disparar agent
    echo "[*] Health check do gateway..."
    if openclaw health > /tmp/openclaw-health.log 2>&1; then
        echo "[*] Gateway saudável."
    else
        echo "[AVISO] Health check não respondeu; o agente ainda tentará executar."
        tail -5 /tmp/openclaw-health.log
    fi
    openclaw agent --message "$PROMPT_FINAL" \
        --model {agent_model} \
        --timeout 1800 \
        --json > "$AGENT_JSON" 2> "$AGENT_ERROR"
else
    # Sem browser: modo direto (embutido, mais rápido)
    OPENCLAW_CONFIG_PATH="/root/.openclaw/openclaw.json" openclaw agent exec "$PROMPT_FINAL" \
        --model {agent_model} \
        --code-mode direct \
        --timeout 1800 \
        --json > "$AGENT_JSON" 2> "$AGENT_ERROR"
fi
RC=$?
set -e
if python3 - "$AGENT_JSON" "$AGENT_ERROR" "$RC" <<'OPENCLAW_OUTPUT_EOF'
{agent_output_parser}
OPENCLAW_OUTPUT_EOF
then
    if [ "$RC" -eq 0 ]; then
        echo "MISSAO_OK"
    fi
else
    echo "[ERRO] Resposta do agente indisponível; detalhes técnicos permanecem em /tmp."
    if [ "$RC" -eq 0 ]; then
        RC=65
    fi
fi

# Para gateway/Ollama no final
pkill -9 -f "openclaw[- ]gateway" 2>/dev/null || true
{local_cleanup}

exit $RC
"""
    if trembolona:
        script = script.replace("32768", str(LOCAL_CONTEXT_TOKENS))
    return script.replace("qwen3.5:4b", model_id)


SCRIPT_AGENTE_NO_BROWSER = build_script_agente(False)
SCRIPT_AGENTE_WITH_BROWSER = build_script_agente(True)


PROMOTION_GATES_DEFAULTS = {
    # Somente gates realmente calculados ficam na configuração pública.
    "min_success_ratio": 0.7,
}


def gerar_comando_bash(
    prompt: str,
    chave_nvidia: str | None,
    use_browser: bool = False,
    trembolona: bool = False,
    maquina: str = "cpu1",
    local_model: str | None = None,
    resource_override: str | None = None,
) -> str:
    prompt_b64 = base64.b64encode(prompt.encode("utf-8")).decode("ascii")
    script = build_script_agente(
        use_browser, trembolona, maquina, local_model, resource_override
    )
    if not trembolona:
        assert chave_nvidia is not None, "NVIDIA_API_KEY required when trembolona=False"
        chave_b64 = base64.b64encode(chave_nvidia.encode("utf-8")).decode("ascii")
        script = script.replace("__NVIDIA_KEY_B64__", chave_b64)
    return script.replace("__PROMPT_B64__", prompt_b64)


async def garantir_maquina(
    maquina: str,
    callback_log,
    flags: str = "",
    event_callback=None,
    cancel_path: str | Path | None = None,
) -> None:
    """Garante que a sessão Colab existe, criando se necessário."""
    _validar_nome_maquina(maquina)
    if flags and not re.fullmatch(r"--gpu (t4|l4|a100)|--tpu (V5E1|V6E1)", flags):
        raise ValueError("Flags de recurso não permitidas")
    if _cancel_requested(cancel_path):
        raise FleetCancelled(f"Cancelamento solicitado antes de preparar {maquina}")

    await _emit_event(
        event_callback,
        type="machine.state",
        machine=maquina,
        state="PROVISIONING",
        message="Verificando sessão Colab",
    )
    _log(callback_log, f"🔍 Verificando sessão {maquina}...")
    proc = await asyncio.create_subprocess_shell(
        "colab sessions",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await _comunicar_com_timeout(
        proc,
        60,
        "colab sessions",
        cancel_path,
    )
    if proc.returncode != 0:
        detalhe = (stderr or stdout).decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Falha em colab sessions: {detalhe[-500:]}")
    saida = stdout.decode("utf-8", errors="replace")

    if f"[{maquina.lower()}]" in saida.lower():
        _log(callback_log, f"✅ {maquina} online.")
        return

    if _cancel_requested(cancel_path):
        raise FleetCancelled(f"Cancelamento solicitado antes de criar {maquina}")
    _log(callback_log, f"⚠️ {maquina} offline. Criando instância...")
    cmd = f"colab new -s {maquina} {flags}".strip()
    proc_new = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    saida, _ = await _comunicar_com_timeout(
        proc_new,
        240,
        f"criação de {maquina}",
        cancel_path,
    )
    texto_saida = saida.decode("utf-8", errors="replace")
    for linha in texto_saida.splitlines()[-5:]:
        _log(callback_log, linha)
    if proc_new.returncode != 0:
        raise RuntimeError(f"Falha ao criar {maquina}: {texto_saida[-500:]}")

    _log(callback_log, "⏳ Aguardando boot inicial da VM (15s)...")
    for _ in range(15):
        if _cancel_requested(cancel_path):
            raise FleetCancelled(f"Cancelamento solicitado durante boot de {maquina}")
        await asyncio.sleep(1)


async def rodar_maquina(
    maquina: str,
    tarefas: list[dict],
    chave_nvidia: str | None,
    callback_log,
    use_browser: bool = False,
    trembolona: bool = False,
    local_model: str | None = None,
    resource_override: str | None = None,
    event_callback=None,
    cancel_path: str | Path | None = None,
    max_tentativas: int | None = None,
    capture_dir: str | Path | None = None,
) -> list[dict]:
    """Roda tarefas sequencialmente e emite estados estruturados opcionais."""
    _validar_nome_maquina(maquina)
    if max_tentativas is None:
        # Browser pode executar ações irreversíveis; não repetir por padrão.
        max_tentativas = 1 if use_browser else 2
    if not 1 <= max_tentativas <= 3:
        raise ValueError("max_tentativas deve estar entre 1 e 3")
    if _cancel_requested(cancel_path):
        raise FleetCancelled(f"Cancelamento solicitado antes de iniciar {maquina}")

    _, flags = gpu_para_executor(maquina, trembolona, resource_override)

    await garantir_maquina(
        maquina,
        callback_log,
        flags=flags,
        event_callback=event_callback,
        cancel_path=cancel_path,
    )
    capture_baseline = None
    if use_browser and capture_dir is not None:
        try:
            capture_baseline = await _list_browser_captures(maquina, cancel_path)
            _log(callback_log, f"📸 {maquina}: {len(capture_baseline)} captura(s) antiga(s) serão ignoradas.")
        except FleetCancelled:
            raise
        except Exception as exc:
            _log(callback_log, f"⚠️ {maquina}: não foi possível inventariar capturas antigas: {exc}")

    resultados = []
    houve_falha = False

    for tarefa in tarefas:
        n = tarefa["task"]
        prompt = tarefa["prompt"]
        if _cancel_requested(cancel_path):
            raise FleetCancelled(f"Cancelamento solicitado antes de {maquina} tarefa{n}")

        _log(callback_log, f"  ▶ {maquina} tarefa{n} iniciada.")
        script = gerar_comando_bash(
            prompt,
            chave_nvidia,
            use_browser,
            trembolona,
            maquina,
            local_model,
            resource_override,
        )
        resultado = None

        for tentativa in range(1, max_tentativas + 1):
            proc = None
            estado = "RUNNING" if tentativa == 1 else "RETRYING"
            await _emit_event(
                event_callback,
                type="machine.state",
                machine=maquina,
                state=estado,
                task=n,
            )
            await _emit_event(
                event_callback,
                type="task.state",
                machine=maquina,
                task=n,
                attempt=tentativa,
                state=estado,
            )
            if tentativa > 1:
                _log(callback_log, f"     🔁 Nova tentativa {tentativa}/{max_tentativas} da tarefa{n}...")

            try:
                if _cancel_requested(cancel_path):
                    raise FleetCancelled(f"Cancelamento solicitado em {maquina} tarefa{n}")
                proc = await asyncio.create_subprocess_shell(
                    f"colab ssh -s {maquina}",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                proc.stdin.write(script.encode("utf-8"))
                proc.stdin.close()

                saida_lines = []
                while True:
                    if _cancel_requested(cancel_path):
                        raise FleetCancelled(f"Cancelamento solicitado em {maquina} tarefa{n}")
                    try:
                        linha = await asyncio.wait_for(proc.stdout.readline(), timeout=1)
                    except TimeoutError:
                        continue
                    if not linha:
                        break
                    texto = _strip_ansi(linha.decode("utf-8", errors="replace").rstrip())
                    saida_lines.append(texto)
                    _log(callback_log, f"     {texto}")

                await proc.wait()
                saida = "\n".join(saida_lines)
                sucesso = proc.returncode == 0 and "MISSAO_OK" in saida
                _log(callback_log, f"     {'✅' if sucesso else '❌'} {maquina} tarefa{n} {'ok' if sucesso else 'falhou'}")

                resultado = {
                    "maquina": maquina,
                    "task": n,
                    "prompt": prompt,
                    "sucesso": sucesso,
                    "saida_bruta": saida[-2000:],
                    "saida_completa": saida,
                    "timestamp": time.time(),
                    "tentativas": tentativa,
                }
                if sucesso:
                    break

            except FleetCancelled:
                await _emit_event(
                    event_callback,
                    type="machine.state",
                    machine=maquina,
                    state="CANCELLING",
                    task=n,
                )
                if proc is not None:
                    await _encerrar_processo(proc)
                try:
                    await _limpar_processos_remotos(maquina, callback_log)
                except Exception as exc:
                    _log(callback_log, f"⚠️ {maquina}: falha na limpeza remota: {exc}")
                await _emit_event(
                    event_callback,
                    type="task.state",
                    machine=maquina,
                    task=n,
                    attempt=tentativa,
                    state="CANCELLED",
                )
                await _emit_event(
                    event_callback,
                    type="machine.state",
                    machine=maquina,
                    state="CANCELLED",
                    task=n,
                )
                raise
            except Exception as e:
                if proc is not None:
                    await _encerrar_processo(proc)
                _log(callback_log, f"     ❌ {maquina} tarefa{n} erro: {e}")
                resultado = {
                    "maquina": maquina,
                    "task": n,
                    "prompt": prompt,
                    "sucesso": False,
                    "erro": str(e),
                    "timestamp": time.time(),
                    "tentativas": tentativa,
                }

        if resultado is not None:
            resultados.append(resultado)
            sucesso = bool(resultado.get("sucesso"))
            houve_falha = houve_falha or not sucesso
            await _emit_event(
                event_callback,
                type="task.state",
                machine=maquina,
                task=n,
                attempt=resultado.get("tentativas", max_tentativas),
                state="COMPLETED" if sucesso else "FAILED",
                message=resultado.get("erro"),
            )

    if capture_baseline is not None:
        assert capture_dir is not None
        try:
            await _download_new_browser_captures(
                maquina,
                capture_baseline,
                capture_dir,
                callback_log,
                cancel_path,
            )
        except FleetCancelled:
            raise
        except Exception as exc:
            _log(callback_log, f"⚠️ {maquina}: coleta de capturas concluída com falha: {exc}")

    await _emit_event(
        event_callback,
        type="machine.state",
        machine=maquina,
        state="FAILED" if houve_falha else "COMPLETED",
    )
    return resultados


def aplicar_gates(resultados: list[dict], gates: dict) -> dict:
    """Aplica promotion gates aos resultados agregados."""
    sucessos = [r for r in resultados if r.get("sucesso")]
    total = len(resultados)
    ok = len(sucessos)

    min_ratio = gates.get("min_success_ratio", 0.7)
    # Use ceil to ensure we meet the minimum ratio
    min_required = max(1, math.ceil(total * min_ratio))
    gate_pass = ok >= min_required

    return {
        "total_tasks": total,
        "successful": ok,
        "gate_pass": gate_pass,
        "gates_config": gates,
        "details": {
            "min_success_ratio": min_ratio,
            "actual_ratio": ok / total if total > 0 else 0,
            "min_required": min_required,
        },
    }


def render_summary(resultados: list[dict], gates_result: dict, request: str) -> str:
    """Gera markdown summary com redaction também para a CLI direta."""
    safe_results = sanitize_for_public(resultados)
    safe_request = redact_text(request)
    lines = [
        "# Fleet Run Summary",
        "",
        f"**Request:** {safe_request}",
        f"**Timestamp:** {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        f"## Gates: {'✅ PASS' if gates_result['gate_pass'] else '❌ FAIL'}",
        f"- Total tasks: {gates_result['total_tasks']}",
        f"- Successful: {gates_result['successful']}",
        f"- Success ratio: {gates_result['details']['actual_ratio']:.1%} "
        f"(min {gates_result['details']['min_success_ratio']:.0%})",
        "",
        "## Per-Machine Results",
    ]

    by_machine = {}
    for r in safe_results:
        by_machine.setdefault(r["maquina"], []).append(r)

    for maquina in sorted(by_machine):
        tasks = by_machine[maquina]
        ok = sum(1 for t in tasks if t.get("sucesso"))
        lines.append(f"### {maquina}: {ok}/{len(tasks)} ok")
        for t in tasks:
            status = "✅" if t.get("sucesso") else "❌"
            lines.append(f"  - {status} tarefa{t.get('task', '?')}: {t.get('prompt', '')[:60]}...")

    return "\n".join(lines)


async def main_async(args):
    # Carrega plan
    with Path(args.plan).open(encoding="utf-8") as f:
        plan = json.load(f)

    # Valida
    sys.path.insert(0, str(Path(__file__).parent))
    from local_config import (
        executor_cpus,
        executor_for_machine,
        normalize_local_config,
        resource_flags,
    )
    from validate_fleet_plan import validar_plano_json

    local_cfg = normalize_local_config(args.local_config) if args.trembolona else None
    executores_locais = executor_cpus(local_cfg) if local_cfg else None
    ok, erros = validar_plano_json(
        plan,
        plan.get("request", ""),
        args.browser,
        args.trembolona,
        executores_locais,
    )
    if not ok:
        sys.exit("❌ Plan inválido:\n" + "\n".join(f"  - {e}" for e in erros))

    # Agrupa por máquina
    by_cpu = {}
    for t in plan["tasks"]:
        by_cpu.setdefault(t["cpu"], []).append(t)

    maquinas = [f"cpu{cpu}" for cpu in sorted(by_cpu.keys())]
    tarefas_por_maquina = {f"cpu{cpu}": tarefas for cpu, tarefas in by_cpu.items()}

    # Chave NVIDIA (only needed when not trembolona)
    chave = os.getenv("NVIDIA_API_KEY")
    if not args.trembolona and not chave:
        sys.exit("❌ NVIDIA_API_KEY não definida no ambiente (necessário quando trembolona=false)")

    # Confirmação humana (se não --auto-confirm)
    if not args.auto_confirm:
        print("\n📋 Plano a executar:")
        for maquina in maquinas:
            for t in tarefas_por_maquina[maquina]:
                print(f"  [{maquina}] [tarefa{t['task']}] {t['prompt'][:80]}...")
        if args.trembolona:
            print(f"\n🧠 IA LOCAL ATIVA: Ollama + {local_cfg['agentModel']}")
            print(f"   Planner: {local_cfg['planner']['machine']}/{local_cfg['planner']['resource']} (já concluído)")
            print("   NÃO usa NVIDIA_API_KEY")
        resp = input(f"\nLançar {len(maquinas)} máquina(s)? [continuar/cancelar]: ").strip().lower()
        if resp not in ("continuar", "sim", "s", "y", "yes"):
            print("🛑 Cancelado pelo usuário")
            return

    # Execução com pipeline stagger
    print(f"\n🚀 Iniciando fleet em {len(maquinas)} máquina(s) com pipeline 60s...")
    if args.trembolona:
        print("🧠 Modo IA LOCAL nos executores")
    all_results = []

    with ThreadPoolExecutor(max_workers=len(maquinas)) as executor:
        loop = asyncio.get_event_loop()
        futures = {}

        for i, maquina in enumerate(maquinas):
            if i > 0:
                print(f"⏳ Aguardando 60s antes de {maquina} (pipeline stagger)...")
                await asyncio.sleep(60)

            tarefas = tarefas_por_maquina[maquina]
            futures[maquina] = loop.run_in_executor(
                executor,
                lambda m=maquina, t=tarefas: asyncio.run(
                    rodar_maquina(
                        m,
                        t,
                        chave,
                        print,
                        use_browser=args.browser,
                        trembolona=args.trembolona,
                        local_model=local_cfg["agentModel"] if local_cfg else None,
                        resource_override=(
                            resource_flags(executor_for_machine(local_cfg, m)["resource"])
                            if local_cfg
                            else None
                        ),
                    )
                ),
            )

        for maquina, fut in futures.items():
            try:
                resultados = await fut
                all_results.extend(resultados)
            except Exception as e:
                print(f"❌ {maquina} falhou: {e}")
                all_results.append({
                    "maquina": maquina,
                    "task": 0,
                    "prompt": "",
                    "sucesso": False,
                    "erro": str(e),
                    "timestamp": time.time(),
                })

    # Gates + Summary. Os artefatos da CLI também podem ser compartilhados.
    all_results = sanitize_for_public(all_results)
    gates = {**PROMOTION_GATES_DEFAULTS, **(args.gates or {})}
    gates_result = aplicar_gates(all_results, gates)
    summary_md = render_summary(all_results, gates_result, plan.get("request", ""))

    # Outputs
    out_base = Path(args.out).with_suffix("")
    out_base.parent.mkdir(parents=True, exist_ok=True)

    # JSONL results
    with out_base.with_suffix(".jsonl").open("w", encoding="utf-8") as f:
        for r in all_results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # Gates result
    with Path(f"{out_base}_gates.json").open("w", encoding="utf-8") as f:
        json.dump(gates_result, f, ensure_ascii=False, indent=2)

    # Markdown summary
    with Path(f"{out_base}_summary.md").open("w", encoding="utf-8") as f:
        f.write(summary_md)

    print("\n📊 Resultados salvos em:")
    print(f"  {out_base}.jsonl")
    print(f"  {out_base}_gates.json")
    print(f"  {out_base}_summary.md")
    print(f"\n{summary_md}")

    if not gates_result["gate_pass"]:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(description="Executa fleet plan no Colab")
    parser.add_argument("--plan", required=True, help="fleet-plan.json validado")
    parser.add_argument("--out", required=True, help="Base path para outputs (ex: /tmp/run)")
    parser.add_argument("--auto-confirm", action="store_true", help="Pula confirmação humana")
    parser.add_argument("--browser", action="store_true", help="Habilita browser tool nos executores")
    parser.add_argument("--trembolona", action="store_true", help="Ativa IA LOCAL com configuração padrão ou --local-config")
    parser.add_argument("--local-config", help="JSON com modelo e recursos dos agentes IA LOCAL")
    parser.add_argument("--gates", type=json.loads, default="{}", help="JSON com gates customizados")
    args = parser.parse_args()

    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()