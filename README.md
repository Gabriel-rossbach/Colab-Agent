# Colab Agent Fleet

**Fleet distribuída de pesquisa web: planejador em GPU + lane de execução em CPU no Google Colab.**

## Visão geral

O Colab Agent Fleet orquestra uma **arquitetura de duas lanes** para pesquisa web em paralelo:

```
┌─────────────────────────────────────────────────────────────┐
│  PLANNER (cpu6, GPU)                                        │
│  - Ollama local (gpt-oss:20b)                               │
│  - Congela o plano, valida a estrutura, distribui tarefas   │
└─────────────────────────────────────────────────────────────┘
                            │
        ┌───────────────────┼───────────────────┐
        ▼                   ▼                   ▼
   ┌─────────┐         ┌─────────┐         ┌─────────┐
   │  cpu1   │         │  cpu2   │         │  cpu3   │  ...
   │ OpenClaw│         │ OpenClaw│         │ OpenClaw│
   │+web_search        │+web_search       │+web_search
   └────┬────┘         └────┬────┘         └────┬────┘
        │                   │                   │
        └───────────────────┼───────────────────┘
                            ▼
                   ┌─────────────────┐
                   │  Results JSONL  │
                   │  + Gates + MD   │
                   └─────────────────┘
```

## Funcionalidades

- **Lane de planejamento** (GPU): LLM local via Ollama — grátis, privado, sem chaves de API
- **Lane de execução** (fleet de CPU): 5 runtimes Colab com OpenClaw + plugin web_search
- **Humano no loop**: os painéis TUI e Web mostram o plano → o usuário confirma → a fleet dispara
- **Promotion gate implementado**: taxa mínima de sucesso das tarefas
- **Reprodutível**: plano da fleet em JSON, captura de contexto, saídas redactadas
- **Skill OpenClaw**: instalável via `openclaw skills install`

## Painel Web na Oracle

O painel HTML/CSS/JavaScript puro usa uma API Spring Boot same-origin e o motor Python existente. Ele preserva o fluxo de planejamento em cpu6, confirmação humana, execução em cpu1–cpu5, seis painéis de máquina, logs, browser opcional, cancelamento e resultados, sem exigir SDK ou build de frontend.

```bash
cp .env.example .env
# Preencha NVIDIA_API_KEY e FLEET_API_TOKEN somente no servidor.
docker compose -f deploy/compose.yaml --env-file .env build
docker compose -f deploy/compose.yaml --env-file .env run --rm --entrypoint colab backend login
docker compose -f deploy/compose.yaml --env-file .env up -d
```

Se `colab login` falhar por falta de D-Bus/keyring em um servidor Linux sem interface, configure `keyrings.alt.file.PlaintextKeyring` no mesmo `HOME` usado pela CLI antes de repetir o login. Consulte o [runbook headless](skill/colab_agent_fleet/references/colab-operations.md#oauth-em-servidor-headless). Esse backend grava o token OAuth em texto claro; proteja o diretório e o volume e não os compartilhe.

Esses comandos preparam a infraestrutura, mas não criam uma pesquisa. Consulte [implantação e operação do painel web](docs/codex/web-deployment.md) para TLS, autenticação, limites e Nginx alternativo. O Compose não publica a porta interna do backend, e a chave NVIDIA não é enviada ao navegador.

## Início rápido

### 1. Instalar como Skill do OpenClaw

```bash
mkdir -p "$CODEX_HOME/skills"
git clone https://github.com/Gabriel-rossbach/Colab-Agent.git
rsync -a Colab-Agent/skill/colab_agent_fleet/ "$CODEX_HOME/skills/colab-agent-fleet/"
```

### 2. Configurar o ambiente

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

cp .env.example .env
chmod 600 .env
# Edite o .env com suas chaves:
# NVIDIA_API_KEY=nvapi-xxx  # somente para execução com NVIDIA
# MODELO_PLANEJADOR=gpt-oss:20b
# MAQUINAS=cpu1,cpu2,cpu3,cpu4,cpu5
```

O pacote `google-colab-cli` 0.8+ exige Python 3.12+. Não instale o pacote não relacionado `colab-cli`.

### 3. Criar as sessões Colab

```bash
# Fleet de CPU (5 sessões)
for m in cpu1 cpu2 cpu3 cpu4 cpu5; do colab new -s $m; done

# Planejador em GPU (1 sessão)
colab new -s cpu6 --gpu t4
```

### 4. Rodar a pesquisa

**Interativo (Dashboard TUI):**
```bash
python3 dashboard.py
# Digite o pedido → revise o plano → digite "continuar" → acompanhe a fleet rodar
```

**Headless (CI/Automação):**
```bash
# Gerar plano
colab-fleet-plan \
  --out /tmp/plan.json \
  --request "pesquise 5 plugins de navegação para OpenClaw"

# Validar plano
colab-fleet-validate \
  --plan /tmp/plan.json \
  --request "pesquise 5 plugins de navegação para OpenClaw"

# Executar a fleet
colab-fleet-run \
  --plan /tmp/plan.json \
  --out /tmp/run \
  --auto-confirm

# Renderizar relatório
colab-fleet-summary \
  --results /tmp/run.jsonl \
  --gates /tmp/run_gates.json \
  --request "pesquise 5 plugins de navegação para OpenClaw" \
  --out /tmp/report.md
```

## Requisitos

- Python 3.12+ (exigido pela CLI Colab 0.8+)
- Java 21 para desenvolver/testar o backend; Node.js apenas para validar a sintaxe do painel
- Docker com Compose v2 para a implantação em containers
- CLI `colab` autenticada (`pip install google-colab-cli && colab login`)
- Chave de API da NVIDIA para execução com Nemotron (obtenha em https://integrate.api.nvidia.com); IA LOCAL não usa essa chave
- Ollama com `gpt-oss:20b` no planner (ou altere `MODELO_PLANEJADOR`/a configuração IA LOCAL)

## Estrutura do projeto

```
.
├── skill/colab_agent_fleet/          # Skill OpenClaw
│   ├── SKILL.md                      # Manifesto da skill
│   ├── agents/openai.yaml            # Config do agente (Nemotron + web_search)
│   ├── scripts/                      # Scripts executáveis
│   │   ├── init_fleet_plan.py        # LN → plano da fleet validado
│   │   ├── run_fleet.py              # Executa o plano na fleet Colab
│   │   ├── validate_fleet_plan.py    # Validador standalone
│   │   ├── render_fleet_summary.py   # JSONL → relatório markdown
│   │   ├── capture_fleet_context.py  # Contexto de reprodutibilidade
│   │   └── fleet_public_safety.py    # Helpers de redação (redaction)
│   └── references/                   # Docs detalhados
│       ├── fleet-architecture.md
│       ├── plan-spec.md
│       ├── colab-operations.md
│       ├── openclaw-integration.md
│       ├── promotion-gates.md
│       ├── dashboard-tui.md
│       └── public-safety.md
├── backend/                          # API Spring Boot e supervisor do worker
├── frontend/web/                     # Painel HTML/CSS/JavaScript sem build
├── deploy/                           # Docker, Compose, Caddy e Nginx
├── fleet_worker.py                   # Adaptador JSON Lines Java ↔ Python
├── docs/codex/                       # Orientação para agentes Codex
├── tests/                            # Testes unitários + integração opt-in
├── dashboard.py                      # Orquestrador TUI (raiz)
├── stop_all.py                       # Limpa todas as sessões Colab
├── pyproject.toml                    # Config do pacote
└── .env.example                      # Modelo de variáveis de ambiente
```

## Documentação

| Doc | Descrição |
|-----|-----------|
| `skill/colab_agent_fleet/references/fleet-architecture.md` | Arquitetura, modos de falha, fluxo de dados |
| `skill/colab_agent_fleet/references/plan-spec.md` | Schema JSON do plano da fleet, regras de distribuição |
| `skill/colab_agent_fleet/references/promotion-gates.md` | Gate de sucesso, customização e limites |
| `skill/colab_agent_fleet/references/public-safety.md` | Sanitização (redaction) e prevenção de vazamento |
| `docs/codex/overview.md` | Início rápido do Codex, arquivos-chave |
| `docs/codex/architecture.md` | Decisões de design, trade-offs |
| `docs/codex/workflow.md` | Workflow padrão, comandos, troubleshooting |
| `docs/codex/web-deployment.md` | Arquitetura e implantação do painel Web |
| `docs/codex/verification.md` | Testes locais, segurança, mock Web e limites das evidências |

## Verificação local

Com o ambiente de desenvolvimento instalado:

```bash
FLEET_RUN_INTEGRATION=0 python -m pytest -o addopts='' -q
python -m ruff check .
python skill/colab_agent_fleet/scripts/fleet_public_safety.py --scan .
for file in frontend/web/*.js; do node --check "$file" || exit 1; done
(cd backend && ./mvnw test && ./mvnw -DskipTests package)
git diff --check
```

Essas verificações não criam sessões nem executam uma fleet real. Consulte [verificação do sistema](docs/codex/verification.md) para build, Compose, teste do painel com backend simulado e limites das evidências.

## Licença

Apache-2.0 — veja `LICENSE` para detalhes.

## Segurança

Veja `SECURITY.md` para reporte de vulnerabilidades e práticas de segurança.
