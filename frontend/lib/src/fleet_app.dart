// Mantém o mesmo API Material usado pelo restante do handoff.
// ignore: deprecated_member_use
import 'package:flutter/material.dart';

import 'fleet_controller.dart';
import 'models.dart';

class FleetApp extends StatefulWidget {
  const FleetApp({super.key, this.controller});

  final FleetController? controller;

  @override
  State<FleetApp> createState() => _FleetAppState();
}

class _FleetAppState extends State<FleetApp> {
  late final FleetController _controller;
  late final bool _ownsController;

  @override
  void initState() {
    super.initState();
    _ownsController = widget.controller == null;
    _controller = widget.controller ?? FleetController();
  }

  @override
  void dispose() {
    if (_ownsController) _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Colab Agent Fleet',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        useMaterial3: true,
        colorScheme: ColorScheme.fromSeed(
          seedColor: Colors.tealAccent,
          brightness: Brightness.dark,
        ),
        scaffoldBackgroundColor: const Color(0xFF101418),
        cardTheme: const CardThemeData(
          margin: EdgeInsets.zero,
          clipBehavior: Clip.antiAlias,
        ),
      ),
      home: AnimatedBuilder(
        animation: _controller,
        builder: (context, _) => _controller.isAuthenticated
            ? FleetDashboard(controller: _controller)
            : FleetLoginPage(controller: _controller),
      ),
    );
  }
}

class FleetLoginPage extends StatefulWidget {
  const FleetLoginPage({required this.controller, super.key});

  final FleetController controller;

  @override
  State<FleetLoginPage> createState() => _FleetLoginPageState();
}

class _FleetLoginPageState extends State<FleetLoginPage> {
  final _tokenController = TextEditingController();
  bool _obscure = true;

  @override
  void dispose() {
    _tokenController.dispose();
    super.dispose();
  }

  Future<void> _login() async {
    await widget.controller.login(_tokenController.text);
    if (widget.controller.isAuthenticated) _tokenController.clear();
  }

  @override
  Widget build(BuildContext context) {
    final controller = widget.controller;
    return Scaffold(
      body: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(24),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 460),
            child: Card(
              child: Padding(
                padding: const EdgeInsets.all(28),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const Icon(Icons.hub_outlined, size: 52),
                    const SizedBox(height: 16),
                    Text(
                      'Colab Agent Fleet',
                      textAlign: TextAlign.center,
                      style: Theme.of(context).textTheme.headlineSmall,
                    ),
                    const SizedBox(height: 8),
                    const Text(
                      'Informe o Bearer token configurado no servidor. '
                      'Ele fica somente na memória desta aba.',
                      textAlign: TextAlign.center,
                    ),
                    const SizedBox(height: 24),
                    TextField(
                      key: const Key('token-field'),
                      controller: _tokenController,
                      obscureText: _obscure,
                      autocorrect: false,
                      enableSuggestions: false,
                      autofillHints: const [],
                      decoration: InputDecoration(
                        labelText: 'Token de acesso',
                        border: const OutlineInputBorder(),
                        suffixIcon: IconButton(
                          tooltip: _obscure ? 'Mostrar token' : 'Ocultar token',
                          onPressed: () => setState(() => _obscure = !_obscure),
                          icon: Icon(
                            _obscure ? Icons.visibility : Icons.visibility_off,
                          ),
                        ),
                      ),
                      onSubmitted: (_) => _login(),
                    ),
                    if (controller.loginError != null) ...[
                      const SizedBox(height: 12),
                      ErrorBanner(message: controller.loginError!),
                    ],
                    const SizedBox(height: 20),
                    FilledButton.icon(
                      key: const Key('login-button'),
                      onPressed: controller.isAuthenticating ? null : _login,
                      icon: controller.isAuthenticating
                          ? const SmallProgress()
                          : const Icon(Icons.login),
                      label: Text(
                        controller.isAuthenticating ? 'Validando...' : 'Entrar',
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class FleetDashboard extends StatefulWidget {
  const FleetDashboard({required this.controller, super.key});

  final FleetController controller;

  @override
  State<FleetDashboard> createState() => _FleetDashboardState();
}

class _FleetDashboardState extends State<FleetDashboard> {
  final _missionController = TextEditingController();
  bool _browserEnabled = false;

  FleetController get controller => widget.controller;

  @override
  void initState() {
    super.initState();
    controller.setDashboardOpen(true);
  }

  @override
  void dispose() {
    controller.setDashboardOpen(false);
    _missionController.dispose();
    super.dispose();
  }

  Future<void> _createRun() async {
    final request = _missionController.text;
    await controller.createRun(request, _browserEnabled);
    if (controller.actionError == null && controller.selectedRun != null) {
      _missionController.clear();
    }
  }

  Future<void> _confirmRun() async {
    final run = controller.selectedRun;
    if (run == null) return;
    final approved = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Confirmar execução'),
        content: Text(
          'O plano contém ${run.plan?.tasks.length ?? 0} tarefa(s). '
          'A execução nas máquinas cpu1–cpu5 só começa após esta confirmação.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Voltar'),
          ),
          FilledButton(
            key: const Key('confirm-dialog-button'),
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Executar plano'),
          ),
        ],
      ),
    );
    if (approved == true) await controller.confirmSelected();
  }

  Future<void> _cancelRun() async {
    final approved = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Cancelar run?'),
        content: const Text(
          'O cancelamento será solicitado ao worker. A limpeza remota é de '
          'melhor esforço; verifique as sessões Colab depois.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Manter run'),
          ),
          FilledButton(
            key: const Key('cancel-dialog-button'),
            style: FilledButton.styleFrom(backgroundColor: Colors.redAccent),
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Cancelar run'),
          ),
        ],
      ),
    );
    if (approved == true) await controller.cancelSelected();
  }

  @override
  Widget build(BuildContext context) {
    final run = controller.selectedRun;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Colab Agent Fleet'),
        actions: [
          IconButton(
            key: const Key('refresh-button'),
            tooltip: 'Atualizar agora',
            onPressed: controller.refresh,
            icon: const Icon(Icons.refresh),
          ),
          IconButton(
            key: const Key('logout-button'),
            tooltip: 'Sair e apagar o token da memória',
            onPressed: controller.logout,
            icon: const Icon(Icons.logout),
          ),
        ],
      ),
      body: LayoutBuilder(
        builder: (context, constraints) {
          final columns = constraints.maxWidth >= 1250
              ? 3
              : constraints.maxWidth >= 760
                  ? 2
                  : 1;
          return SingleChildScrollView(
            padding: const EdgeInsets.all(16),
            child: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 1600),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    _buildMissionCard(),
                    const SizedBox(height: 16),
                    _buildRunsCard(),
                    if (controller.pollError != null) ...[
                      const SizedBox(height: 12),
                      ErrorBanner(
                        message: controller.pollError!,
                        actionLabel: 'Tentar novamente',
                        onAction: controller.refresh,
                      ),
                    ],
                    if (controller.runError != null && run != null) ...[
                      const SizedBox(height: 12),
                      ErrorBanner(
                        message: controller.runError!,
                        actionLabel: 'Recarregar run',
                        onAction: () => controller.selectRun(run.id),
                      ),
                    ],
                    if (controller.actionError != null) ...[
                      const SizedBox(height: 12),
                      ErrorBanner(message: controller.actionError!),
                    ],
                    const SizedBox(height: 16),
                    if (run != null) ...[
                      _buildRunCard(run),
                      const SizedBox(height: 16),
                    ],
                    const SectionTitle(
                      title: 'Máquinas',
                      subtitle:
                          'cpu6 planeja; cpu1–cpu5 executam após confirmação.',
                    ),
                    const SizedBox(height: 8),
                    GridView.builder(
                      shrinkWrap: true,
                      physics: const NeverScrollableScrollPhysics(),
                      itemCount: controller.machines.length,
                      gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                        crossAxisCount: columns,
                        mainAxisExtent: 320,
                        crossAxisSpacing: 12,
                        mainAxisSpacing: 12,
                      ),
                      itemBuilder: (context, index) => MachineCard(
                        machine: controller.machines[index],
                      ),
                    ),
                    if (controller.generalLogs.isNotEmpty) ...[
                      const SizedBox(height: 16),
                      GeneralLogsCard(logs: controller.generalLogs),
                    ],
                    if (run != null &&
                        (run.isTerminal ||
                            run.result != null ||
                            controller.artifactsAttempted)) ...[
                      const SizedBox(height: 16),
                      ArtifactsCard(controller: controller),
                    ],
                  ],
                ),
              ),
            ),
          );
        },
      ),
    );
  }

  Widget _buildMissionCard() {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const SectionTitle(
              title: 'Nova missão',
              subtitle:
                  'Primeiro o planner gera um plano; nada executa sem sua aprovação.',
            ),
            const SizedBox(height: 12),
            TextField(
              key: const Key('mission-field'),
              controller: _missionController,
              minLines: 3,
              maxLines: 6,
              maxLength: 10000,
              decoration: const InputDecoration(
                hintText: 'Descreva o objetivo da pesquisa ou automação...',
                border: OutlineInputBorder(),
              ),
            ),
            SwitchListTile(
              key: const Key('browser-switch'),
              contentPadding: EdgeInsets.zero,
              title: const Text('Permitir browser nas tarefas'),
              subtitle: const Text(
                'Ações de browser podem ter efeitos externos e não são repetidas automaticamente.',
              ),
              value: _browserEnabled,
              onChanged: (value) => setState(() => _browserEnabled = value),
            ),
            Align(
              alignment: Alignment.centerRight,
              child: FilledButton.icon(
                key: const Key('create-run-button'),
                onPressed: controller.actionInProgress ? null : _createRun,
                icon: controller.actionInProgress
                    ? const SmallProgress()
                    : const Icon(Icons.playlist_add),
                label: const Text('Gerar plano'),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildRunsCard() {
    final runs = controller.recentRuns;
    final selectedId = controller.selectedRun?.id;
    final hasSelection = runs.any((run) => run.id == selectedId);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const SectionTitle(title: 'Runs recentes'),
            const SizedBox(height: 12),
            if (runs.isEmpty)
              const Text('Nenhuma run neste processo do backend.')
            else
              DropdownButtonFormField<String>(
                key: const Key('runs-dropdown'),
                initialValue: hasSelection ? selectedId : null,
                decoration: const InputDecoration(
                  labelText: 'Selecionar run',
                  border: OutlineInputBorder(),
                ),
                items: runs
                    .map(
                      (run) => DropdownMenuItem(
                        value: run.id,
                        child: Text(
                          '${run.state} · ${_short(run.request)}',
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                    )
                    .toList(growable: false),
                onChanged: (id) {
                  if (id != null) controller.selectRun(id);
                },
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildRunCard(FleetRun run) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Wrap(
              spacing: 12,
              runSpacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                StateChip(state: run.state),
                Text(
                  'Run ${run.id}',
                  style: const TextStyle(fontFamily: 'monospace'),
                ),
                if (run.browserEnabled) const Chip(label: Text('Browser')),
                if (controller.loadingRun) const SmallProgress(),
              ],
            ),
            const SizedBox(height: 12),
            SelectableText(run.request),
            if (run.error != null) ...[
              const SizedBox(height: 12),
              ErrorBanner(message: run.error!),
            ],
            if (run.result != null) ...[
              const SizedBox(height: 12),
              Text(
                'Resultado: ${run.result!.completedTasks}/${run.result!.totalTasks} '
                'concluída(s), ${run.result!.successful} com sucesso. '
                'Gate: ${run.result!.gatePass == null ? '—' : (run.result!.gatePass! ? 'aprovado' : 'reprovado')}.',
              ),
            ],
            const SizedBox(height: 16),
            const SectionTitle(title: 'Plano'),
            const SizedBox(height: 8),
            if (run.plan == null)
              Text(
                run.state == 'PLANNING'
                    ? 'O planner ainda está trabalhando...'
                    : 'Nenhum plano disponível.',
              )
            else ...[
              SelectableText(run.plan!.request),
              const SizedBox(height: 8),
              ...run.plan!.tasks.map(
                (task) => ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  leading: CircleAvatar(child: Text(task.task)),
                  title: Text(task.cpu),
                  subtitle: SelectableText(task.prompt),
                ),
              ),
            ],
            if (run.canConfirm || run.canCancel) ...[
              const SizedBox(height: 12),
              Wrap(
                spacing: 12,
                runSpacing: 8,
                children: [
                  if (run.canConfirm)
                    FilledButton.icon(
                      key: const Key('confirm-run-button'),
                      onPressed: controller.actionInProgress || run.plan == null
                          ? null
                          : _confirmRun,
                      icon: const Icon(Icons.check),
                      label: const Text('Confirmar e executar'),
                    ),
                  if (run.canCancel)
                    OutlinedButton.icon(
                      key: const Key('cancel-run-button'),
                      onPressed:
                          controller.actionInProgress ? null : _cancelRun,
                      icon: const Icon(Icons.stop),
                      label: const Text('Cancelar'),
                    ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }

  static String _short(String value) {
    final normalized = value.replaceAll(RegExp(r'\s+'), ' ').trim();
    if (normalized.isEmpty) return 'sem descrição';
    return normalized.length <= 70
        ? normalized
        : '${normalized.substring(0, 67)}...';
  }
}

class MachineCard extends StatelessWidget {
  const MachineCard({required this.machine, super.key});

  final MachineSnapshot machine;

  @override
  Widget build(BuildContext context) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Icon(machine.isPlanner ? Icons.psychology : Icons.computer),
                const SizedBox(width: 8),
                Text(
                  machine.name,
                  style: Theme.of(context).textTheme.titleMedium,
                ),
                const Spacer(),
                StateChip(state: machine.state),
              ],
            ),
            const SizedBox(height: 8),
            Text('Tarefa: ${machine.task ?? '—'}'),
            Text('Estado da tarefa: ${machine.taskState ?? '—'}'),
            Text('Tentativa: ${machine.attempt ?? '—'}'),
            if (machine.lastMessage != null) ...[
              const SizedBox(height: 4),
              Text(
                machine.lastMessage!,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
              ),
            ],
            const Divider(),
            Expanded(
              child: machine.logs.isEmpty
                  ? const Center(child: Text('Sem logs.'))
                  : ListView.builder(
                      reverse: true,
                      itemCount: machine.logs.length,
                      itemBuilder: (context, index) {
                        final log =
                            machine.logs[machine.logs.length - 1 - index];
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 5),
                          child: SelectableText(
                            '#${log.seq} ${log.message}',
                            style: const TextStyle(
                              fontFamily: 'monospace',
                              fontSize: 12,
                            ),
                          ),
                        );
                      },
                    ),
            ),
          ],
        ),
      ),
    );
  }
}

class ArtifactsCard extends StatelessWidget {
  const ArtifactsCard({required this.controller, super.key});

  final FleetController controller;

  @override
  Widget build(BuildContext context) {
    final artifacts = controller.artifacts;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const SectionTitle(
              title: 'Resultados e artefatos',
              subtitle: 'A saída completa é usada quando disponível.',
            ),
            const SizedBox(height: 12),
            if (controller.loadingArtifacts) const LinearProgressIndicator(),
            if (controller.artifactsError != null)
              ErrorBanner(
                message: controller.artifactsError!,
                actionLabel: 'Tentar novamente',
                onAction: controller.retryArtifacts,
              ),
            if (artifacts != null) ...[
              SelectableText(
                artifacts.summary.isEmpty
                    ? 'Resumo não disponível.'
                    : artifacts.summary,
              ),
              const SizedBox(height: 12),
              if (artifacts.results.isEmpty)
                const Text('Nenhum resultado individual disponível.')
              else
                ...artifacts.results.map(
                  (result) => ExpansionTile(
                    tilePadding: EdgeInsets.zero,
                    leading: Icon(
                      result.success == true
                          ? Icons.check_circle
                          : result.success == false
                              ? Icons.error
                              : Icons.help,
                    ),
                    title: Text('${result.machine} · tarefa ${result.task}'),
                    subtitle: Text(
                      'Tentativas: ${result.attempts ?? '—'}',
                    ),
                    children: [
                      Align(
                        alignment: Alignment.centerLeft,
                        child: SelectableText('Prompt:\n${result.prompt}'),
                      ),
                      if (result.error != null) ...[
                        const SizedBox(height: 8),
                        ErrorBanner(message: result.error!),
                      ],
                      const SizedBox(height: 8),
                      Container(
                        width: double.infinity,
                        color: const Color(0xFF0B0E11),
                        padding: const EdgeInsets.all(12),
                        child: SelectableText(
                          result.output ?? 'Saída não disponível.',
                          style: const TextStyle(fontFamily: 'monospace'),
                        ),
                      ),
                      const SizedBox(height: 12),
                    ],
                  ),
                ),
            ],
          ],
        ),
      ),
    );
  }
}

class GeneralLogsCard extends StatelessWidget {
  const GeneralLogsCard({required this.logs, super.key});

  final List<MachineLogEntry> logs;

  @override
  Widget build(BuildContext context) {
    final visible = logs.length > 100 ? logs.sublist(logs.length - 100) : logs;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const SectionTitle(title: 'Logs gerais'),
            const SizedBox(height: 8),
            ...visible.reversed.map(
              (log) => SelectableText(
                '#${log.seq} ${log.message}',
                style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class SectionTitle extends StatelessWidget {
  const SectionTitle({required this.title, this.subtitle, super.key});

  final String title;
  final String? subtitle;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(title, style: Theme.of(context).textTheme.titleLarge),
        if (subtitle != null) ...[
          const SizedBox(height: 4),
          Text(subtitle!, style: Theme.of(context).textTheme.bodySmall),
        ],
      ],
    );
  }
}

class StateChip extends StatelessWidget {
  const StateChip({required this.state, super.key});

  final String state;

  @override
  Widget build(BuildContext context) {
    final color = switch (state) {
      'COMPLETED' || 'SUCCESS' => Colors.greenAccent,
      'FAILED' || 'ERROR' || 'CANCELLED' => Colors.redAccent,
      'EXECUTING' || 'PLANNING' || 'RUNNING' => Colors.lightBlueAccent,
      'WAITING_CONFIRMATION' => Colors.amberAccent,
      _ => Colors.grey,
    };
    return Chip(
      visualDensity: VisualDensity.compact,
      label: Text(state, style: TextStyle(color: color, fontSize: 12)),
    );
  }
}

class ErrorBanner extends StatelessWidget {
  const ErrorBanner({
    required this.message,
    this.actionLabel,
    this.onAction,
    super.key,
  });

  final String message;
  final String? actionLabel;
  final VoidCallback? onAction;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Colors.red.withValues(alpha: 0.12),
      borderRadius: BorderRadius.circular(8),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Icon(Icons.error_outline, color: Colors.redAccent),
            const SizedBox(width: 8),
            Expanded(child: Text(message)),
            if (actionLabel != null && onAction != null)
              TextButton(onPressed: onAction, child: Text(actionLabel!)),
          ],
        ),
      ),
    );
  }
}

class SmallProgress extends StatelessWidget {
  const SmallProgress({super.key});

  @override
  Widget build(BuildContext context) {
    return const SizedBox(
      width: 18,
      height: 18,
      child: CircularProgressIndicator(strokeWidth: 2),
    );
  }
}
