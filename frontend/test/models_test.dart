import 'package:flutter_test/flutter_test.dart';
import 'package:fleet_panel/src/models.dart';

void main() {
  test('FleetRun preserva plano e resultado completo', () {
    final run = FleetRun.fromJson({
      'id': 'r1',
      'request': 'Pesquisar preços',
      'browserEnabled': true,
      'state': 'COMPLETED',
      'plan': {
        'request': 'Plano sanitizado',
        'tasks': [
          {'cpu': 'cpu1', 'task': '1', 'prompt': 'Buscar'},
        ],
      },
      'result': {
        'totalTasks': 4,
        'completedTasks': 3,
        'successful': 2,
        'gatePass': false,
      },
    });

    expect(run.id, 'r1');
    expect(run.plan!.tasks.single.cpu, 'cpu1');
    expect(run.result!.totalTasks, 4);
    expect(run.result!.completedTasks, 3);
    expect(run.result!.successful, 2);
    expect(run.result!.gatePass, isFalse);
    expect(run.isTerminal, isTrue);
  });

  test('reducer usa somente eventos estruturados para mudar estado', () {
    final reducer = FleetEventReducer();
    reducer.apply(
      RunEvent.fromJson({
        'seq': 1,
        'type': 'machine.state',
        'machine': 'cpu6',
        'state': 'PLANNING',
      }),
    );
    reducer.apply(
      RunEvent.fromJson({
        'seq': 2,
        'type': 'task.state',
        'machine': 'cpu6',
        'task': 'planner',
        'state': 'RUNNING',
        'attempt': 1,
      }),
    );
    reducer.apply(
      RunEvent.fromJson({
        'seq': 3,
        'type': 'log',
        'machine': 'cpu6',
        'message': 'FAILED não é um evento de estado',
      }),
    );

    final planner = reducer.machines.last;
    expect(planner.name, 'cpu6');
    expect(planner.state, 'PLANNING');
    expect(planner.taskState, 'RUNNING');
    expect(planner.attempt, 1);
    expect(planner.logs.single.message, contains('FAILED'));
    expect(reducer.machines, hasLength(6));
  });

  test('run terminal não regride por evento atrasado', () {
    final run = FleetRun.fromJson({
      'id': 'r1',
      'state': 'COMPLETED',
      'result': {'totalTasks': 1, 'successful': 1},
    });
    final updated = run.applyEvent(
      RunEvent.fromJson({
        'seq': 1,
        'type': 'run.state',
        'state': 'EXECUTING',
      }),
    );
    expect(updated.state, 'COMPLETED');
  });

  test('artefato prefere saída completa ao recorte', () {
    final result = ArtifactResult.fromJson({
      'maquina': 'cpu1',
      'task': '1',
      'saida_bruta': 'recorte',
      'saida_completa': 'conteúdo integral',
    });
    expect(result.output, 'conteúdo integral');
    expect(result.hasFullOutput, isTrue);
  });
}
