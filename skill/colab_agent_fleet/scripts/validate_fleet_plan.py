#!/usr/bin/env python3
"""
Validador de fleet plan — standalone, usado em CI e por outros scripts.
Portado de plano.py validar_plano() com adaptações para fleet JSON.
"""

import difflib
import json
import re
from pathlib import Path
from typing import Any

# ─── CONSTANTES ────────────────────────────────────────────────────
MAX_MAQUINAS = 5
MAX_POR_MAQUINA = 2
MAX_TAREFAS = MAX_MAQUINAS * MAX_POR_MAQUINA  # 10
MIN_CARACTERES = 40
LIMIAR_QUASE_IGUAL = 0.985
PALAVRAS_EXTRAS = ("segurança", "seguranca", "seguro", "cuidado")

PADRAO_LINHA = re.compile(r"^\[cpu(\d+)\]\s*\[tarefa(\d+)\]\s*(\S.*)$", re.IGNORECASE)
PADRAO_ASPAS = re.compile(r'"([^"]{2,40})"')


def _rotulo(cpu: int, k: int) -> str:
    return f"[cpu{cpu}] [tarefa{k}]"


def _normalizar(texto: str) -> str:
    return re.sub(r"\s+", " ", texto.lower()).strip()


def etiquetas_esperadas(total: int, executores: list[int] | None = None) -> list[tuple[int, int]]:
    """Etiquetas certas para N tarefas na ordem de execução."""
    if total <= 0:
        return []
    disponiveis = executores or list(range(1, MAX_MAQUINAS + 1))
    if total == 1:
        quantidade = 1
    elif total <= 4:
        quantidade = 2
    else:
        quantidade = -(-total // MAX_POR_MAQUINA)
    quantidade = min(quantidade, len(disponiveis))
    selecionadas = disponiveis[:quantidade]
    base, sobra = divmod(total, quantidade)
    tamanhos = [base + 1] * sobra + [base] * (quantidade - sobra)
    return [
        (cpu, k)
        for cpu, tamanho in zip(selecionadas, tamanhos, strict=True)
        for k in range(1, tamanho + 1)
    ]


def validar_plano_json(
    plan: dict[str, Any],
    request: str = "",
    browser_enabled: bool = True,
    trembolona: bool = False,
    local_executors: list[int] | None = None,
) -> tuple[bool, list[str]]:
    """
    Valida um fleet plan JSON.
    Espera: {"tasks": [{"cpu": 1, "task": 1, "prompt": "..."}, ...], ...}
    """
    erros = []

    # Estrutura básica
    if not isinstance(plan, dict):
        return False, ["plan deve ser um objeto JSON"]
    if "tasks" not in plan:
        erros.append("campo 'tasks' ausente no plan")
        return False, erros

    tasks = plan["tasks"]
    if not isinstance(tasks, list):
        erros.append("'tasks' deve ser uma lista")
        return False, erros

    total = len(tasks)
    executores_locais = local_executors or [1, 2]
    if total == 0:
        erros.append("plan vazio: nenhuma tarefa")
        return False, erros
    if total > MAX_TAREFAS:
        erros.append(f"máximo {MAX_TAREFAS} tarefas; recebido {total}")
    if trembolona and total > len(executores_locais) * MAX_POR_MAQUINA:
        erros.append(
            f"no modo IA LOCAL o máximo é {len(executores_locais) * MAX_POR_MAQUINA} tarefas "
            f"({len(executores_locais)} executores × 2); recebido {total}"
        )

    # Validar cada tarefa
    recebidas = []
    for i, t in enumerate(tasks):
        if not isinstance(t, dict):
            erros.append(f"tarefa {i}: deve ser objeto")
            continue
        cpu = t.get("cpu")
        task_num = t.get("task")
        prompt_valor = t.get("prompt", "")
        if not isinstance(prompt_valor, str):
            erros.append(f"tarefa {i}: 'prompt' deve ser string")
            continue
        prompt = prompt_valor.strip()

        if type(cpu) is not int or not 1 <= cpu <= MAX_MAQUINAS:
            erros.append(f"{_rotulo(cpu, task_num)}: cpu{cpu} não existe; use só de cpu1 a cpu{MAX_MAQUINAS}")
            continue
        if trembolona and cpu not in executores_locais:
            permitidas = ", ".join(f"cpu{numero}" for numero in executores_locais)
            erros.append(
                f"{_rotulo(cpu, task_num)}: fora dos executores IA LOCAL configurados: {permitidas}"
            )
            continue
        if type(task_num) is not int or not 1 <= task_num <= MAX_POR_MAQUINA:
            erros.append(
                f"{_rotulo(cpu, task_num)}: a numeração recomeça em 1 em cada máquina; "
                f"cada máquina tem só tarefa1 e tarefa{MAX_POR_MAQUINA}"
            )
            continue
        if len(prompt) < MIN_CARACTERES:
            erros.append(f"{_rotulo(cpu, task_num)}: prompt curto demais ({len(prompt)} < {MIN_CARACTERES})")
        # "formulário" pode ser apenas o assunto de uma pesquisa web. Só ações
        # de interação ou uma menção explícita ao browser exigem a browser tool.
        is_browser = any(kw in prompt.lower() for kw in (
            "browser", "navegador", "chromium", "playwright", "screenshot",
            "login", "clicar", "clique", "preencher", "preenchimento", "submeter",
        ))
        if "web_search" not in prompt.lower() and not is_browser:
            erros.append(f"{_rotulo(cpu, task_num)}: o prompt não manda usar web_search nem browser")
        if is_browser and not browser_enabled:
            erros.append(f"{_rotulo(cpu, task_num)}: usa browser, mas o browser está desabilitado nesta run")
        # Also check for "Web_search" or "WEB_SEARCH" variants
        # (already covered by .lower())

        recebidas.append((cpu, task_num, prompt))

    if not recebidas:
        return False, erros

    # Duplicatas de etiqueta
    vistos = set()
    for cpu, k, _ in recebidas:
        if (cpu, k) in vistos:
            erros.append(f"{_rotulo(cpu, k)} aparece mais de uma vez")
        vistos.add((cpu, k))

    # Etiquetas esperadas para este total; acima da capacidade já há erro específico.
    if total <= MAX_TAREFAS and not (trembolona and total > len(executores_locais) * MAX_POR_MAQUINA):
        esperadas = etiquetas_esperadas(total, executores_locais if trembolona else None)
        if sorted(vistos) != sorted(esperadas):
            certas = ", ".join(_rotulo(c, k) for c, k in esperadas)
            erros.append(f"as etiquetas não batem com {total} tarefas. Use exatamente estas: {certas}")

    # Regras de prompt
    request_lower = request.lower() if isinstance(request, str) else ""
    request_sem_aspas = isinstance(request, str) and bool(request.strip()) and '"' not in request
    for cpu, k, prompt in recebidas:
        rot = _rotulo(cpu, k)
        if request_sem_aspas and PADRAO_ASPAS.search(prompt):
            erros.append(f"{rot}: colocou um nome entre aspas que o pedido não trouxe (nome inventado)")
        for palavra in PALAVRAS_EXTRAS:
            if palavra in prompt.lower() and palavra not in request_lower:
                erros.append(f"{rot}: acrescentou '{palavra}', que o pedido não trouxe")
                break

    # Quase-duplicatas
    for i in range(len(recebidas)):
        for j in range(i):
            cpu_a, k_a, prompt_a = recebidas[j]
            cpu_b, k_b, prompt_b = recebidas[i]
            a, b = _normalizar(prompt_a), _normalizar(prompt_b)
            if a == b:
                erros.append(f"{_rotulo(cpu_b, k_b)} repete exatamente {_rotulo(cpu_a, k_a)}")
            elif difflib.SequenceMatcher(None, a, b).ratio() >= LIMIAR_QUASE_IGUAL:
                erros.append(f"{_rotulo(cpu_b, k_b)} quase igual a {_rotulo(cpu_a, k_a)}; mude o ângulo")

    return len(erros) == 0, erros


def validar_arquivo(caminho: Path, request: str = "") -> tuple[bool, list[str]]:
    try:
        with caminho.open(encoding="utf-8") as f:
            plan = json.load(f)
    except Exception as e:
        return False, [f"falha ao ler JSON: {e}"]
    return validar_plano_json(plan, request)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Valida fleet plan JSON")
    parser.add_argument("--plan", required=True, help="Caminho do fleet-plan.json")
    parser.add_argument("--request", default="", help="Pedido original (para checar nomes inventados)")
    args = parser.parse_args(argv)

    ok, erros = validar_arquivo(Path(args.plan), args.request)
    if ok:
        print("✅ Plan válido")
        return 0
    print("❌ Plan inválido:")
    for erro in erros:
        print(f"  - {erro}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())