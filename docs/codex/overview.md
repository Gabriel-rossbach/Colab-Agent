# Colab Agent Fleet — Visão geral para o Codex

## O que este repo faz

O **Colab Agent Fleet** orquestra uma **lane de planejamento (GPU)** + **lane de execução (fleet de CPU)** para pesquisa web distribuída:

1. **Planejador** (cpu6, GPU): Ollama local (gpt-oss:20b) recebe linguagem natural → gera plano da fleet validado
2. **Fleet** (cpu1–5, CPU): cada uma roda OpenClaw com plugin web_search → pesquisas web em paralelo
3. **Gates** → Promotion gate implementado: taxa mínima de sucesso das tarefas
4. **Dashboards** → TUI e painel Web com humano no loop para aprovar o plano e monitorar

O painel Web usa HTML/CSS/JavaScript puro + proxy same-origin, sem etapa de build; o backend Spring Boot supervisiona `fleet_worker.py`, que emite JSON Lines e grava artefatos privados. A implantação Oracle, os limites de persistência e o fluxo de autenticação estão em [web-deployment.md](web-deployment.md).

## Início rápido para o Codex

```bash
# 1. Instalar a skill localmente
mkdir -p "$CODEX_HOME/skills"
rsync -a skill/colab_agent_fleet/ "$CODEX_HOME/skills/colab-agent-fleet/"

# 2. Configurar o ambiente (Python 3.12+)
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
cp .env.example .env
chmod 600 .env
# NVIDIA_API_KEY só é necessária para execução com NVIDIA

# 3. Rodar o dashboard (TUI)
python3 dashboard.py

# Ou rodar headless
colab-fleet-plan \
  --out /tmp/plan.json \
  --request "pesquise 5 plugins de navegação para OpenClaw"
colab-fleet-run \
  --plan /tmp/plan.json \
  --out /tmp/run \
  --auto-confirm
```

## Verificação padrão (rodar antes de commitar)

```bash
FLEET_RUN_INTEGRATION=0 python3 -m pytest -o addopts='' -q
python3 -m ruff check .
python3 -m py_compile fleet_worker.py dashboard.py run_fleet_cli.py stop_all.py skill/colab_agent_fleet/scripts/*.py
python3 skill/colab_agent_fleet/scripts/fleet_public_safety.py --scan .
for file in frontend/web/*.js; do node --check "$file" || exit 1; done
(cd backend && ./mvnw test && ./mvnw -DskipTests package)
colab-fleet-validate \
  --plan tests/fixtures/valid_plan.json \
  --request "pesquise 5 carros mais rápidos e 5 motos mais rápidas"
```

O fluxo completo, incluindo Compose e painel com backend simulado, está em [verification.md](verification.md).

## Arquivos-chave para agentes Codex

| Arquivo | Finalidade |
|---------|------------|
| `skill/colab_agent_fleet/SKILL.md` | Manifesto da skill, uso, regras, lista de scripts |
| `fleet_worker.py` | Worker JSON Lines usado pelo backend Web |
| `backend/` | API Spring Boot, autenticação e supervisão de subprocessos |
| `frontend/web/` | Painel HTML/CSS/JavaScript com polling e seis máquinas |
| `deploy/` | Docker Compose, Caddy e Nginx para Oracle |
| `skill/colab_agent_fleet/scripts/init_fleet_plan.py` | Planejador: LN → JSON de plano validado |
| `skill/colab_agent_fleet/scripts/run_fleet.py` | Executor: roda o plano na fleet Colab |
| `skill/colab_agent_fleet/scripts/validate_fleet_plan.py` | Validador: verificador de plano standalone |
| `skill/colab_agent_fleet/scripts/render_fleet_summary.py` | Relatórios: JSONL + gates → markdown |
| `skill/colab_agent_fleet/references/plan-spec.md` | Schema JSON do plano e regras de distribuição |
| `skill/colab_agent_fleet/references/fleet-architecture.md` | Arquitetura, modos de falha, fluxo de dados |
| `skill/colab_agent_fleet/references/openclaw-integration.md` | Plugin OpenClaw, gateway, config do agente |
| `skill/colab_agent_fleet/references/promotion-gates.md` | Gate de sucesso, customização e limites |

## Tarefas comuns para o Codex

### Adicionar novo gate de promoção
1. Edite `run_fleet.py` → `PROMOTION_GATES_DEFAULTS` + `aplicar_gates()`
2. Atualize `promotion-gates.md` com a lógica
3. Adicione teste em `tests/test_gates.py`

### Mudar o modelo do planejador
1. Edite `init_fleet_plan.py` → default de `MODELO_PLANEJADOR`
2. Atualize o Quick Start do `SKILL.md`
3. Teste com `gpt-oss:20b` e `llama3.1:8b`

### Adicionar novo doc de referência
1. Crie `references/novo-topico.md`
2. Adicione na seção References do `SKILL.md`
3. Linke a partir dos scripts relevantes

### Modificar o Dashboard
1. Edite `dashboard.py` (na raiz do repo, não na skill)
2. Atualize `dashboard-tui.md`
3. Teste com `python3 -m textual.testing` em modo headless

## Pegadinhas (gotchas) para o Codex

| Problema | Prevenção |
|----------|-----------|
| Lock do SQLite no lançamento paralelo | Pipeline escalonado (60s) no `run_fleet.py` |
| Gateway não está pronto | Aguarda `post-ready.startup-maintenance` no log até 100s; 53 medições ficaram entre 30–70s (mediana 50s) |
| Plugin não carregou | Instalação explícita + `--accept-capabilities` |
| colab ssh 429 | Serialize o SSH; não paralelize a mesma máquina |
| Segredos nos logs | Use `fleet_public_safety.py` em todas as saídas |
| Validação do plano falha | Veja `plan-spec.md` para as regras de distribuição |
