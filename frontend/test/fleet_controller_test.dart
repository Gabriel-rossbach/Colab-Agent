import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:fleet_panel/src/api_client.dart';
import 'package:fleet_panel/src/fleet_controller.dart';

Map<String, Object?> runJson(String state) => {
      'id': 'r1',
      'request': 'missão',
      'browserEnabled': false,
      'state': state,
      'plan': {
        'request': 'plano',
        'tasks': [
          {'cpu': 'cpu1', 'task': '1', 'prompt': 'buscar'},
        ],
      },
      if (state == 'COMPLETED')
        'result': {
          'totalTasks': 1,
          'completedTasks': 1,
          'successful': 1,
          'gatePass': true,
        },
    };

http.Response jsonResponse(Object? value, [int status = 200]) => http.Response(
      jsonEncode(value),
      status,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );

void main() {
  test('controller confirma, cancela, avança polling e carrega artefatos',
      () async {
    var state = 'WAITING_CONFIRMATION';
    final afterValues = <String>[];
    final api = FleetApiClient(
      baseUri: Uri.parse('http://localhost/'),
      client: MockClient((request) async {
        final path = request.url.path;
        if (path == '/api/health') return jsonResponse({'status': 'UP'});
        if (path == '/api/runs' && request.method == 'GET') {
          return jsonResponse([runJson(state)]);
        }
        if (path == '/api/runs' && request.method == 'POST') {
          state = 'WAITING_CONFIRMATION';
          return jsonResponse(runJson(state), 201);
        }
        if (path == '/api/runs/r1' && request.method == 'GET') {
          return jsonResponse(runJson(state));
        }
        if (path == '/api/runs/r1/confirm') {
          state = 'EXECUTING';
          return jsonResponse(runJson(state));
        }
        if (path == '/api/runs/r1/cancel') {
          state = 'CANCELLING';
          return jsonResponse(runJson(state));
        }
        if (path == '/api/runs/r1/events') {
          final after = request.url.queryParameters['after'] ?? '';
          afterValues.add(after);
          if (after != '0') return jsonResponse([]);
          return jsonResponse([
            {
              'seq': 1,
              'type': 'machine.state',
              'machine': 'cpu1',
              'state': 'RUNNING',
            },
            {
              'seq': 2,
              'type': 'log',
              'machine': 'cpu1',
              'message': 'linha de log',
            },
          ]);
        }
        if (path == '/api/runs/r1/artifacts') {
          return jsonResponse({
            'summary': 'Resumo final',
            'results': [
              {
                'maquina': 'cpu1',
                'task': '1',
                'sucesso': true,
                'saida_completa': 'saída integral',
              },
            ],
          });
        }
        return jsonResponse({'detail': 'not found'}, 404);
      }),
    );
    final controller = FleetController(api: api);

    expect(await controller.login('token'), isTrue);
    await controller.selectRun('r1');
    expect(controller.selectedRun!.canConfirm, isTrue);
    expect(controller.machines.first.state, 'RUNNING');
    expect(controller.machines.first.logs.single.message, 'linha de log');

    await controller.confirmSelected();
    expect(controller.selectedRun!.state, 'EXECUTING');
    await controller.cancelSelected();
    expect(controller.selectedRun!.state, 'CANCELLING');

    state = 'COMPLETED';
    await controller.selectRun('r1');
    expect(controller.artifacts!.summary, 'Resumo final');
    expect(controller.artifacts!.results.single.output, 'saída integral');
    expect(controller.selectedRun!.result!.gatePass, isTrue);

    controller.setDashboardOpen(true);
    for (var attempt = 0; attempt < 20 && afterValues.last != '2'; attempt++) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
      await controller.refresh();
    }
    controller.setDashboardOpen(false);
    expect(afterValues.last, '2');
    controller.dispose();
  });

  test('conflito ao criar run aparece sem apagar seleção', () async {
    final api = FleetApiClient(
      baseUri: Uri.parse('http://localhost/'),
      client: MockClient((request) async {
        if (request.url.path == '/api/health') {
          return jsonResponse({'status': 'UP'});
        }
        if (request.url.path == '/api/runs' && request.method == 'GET') {
          return jsonResponse([]);
        }
        return jsonResponse({'detail': 'Já existe uma run ativa.'}, 409);
      }),
    );
    final controller = FleetController(api: api);
    await controller.login('token');
    await controller.createRun('missão', false);
    expect(controller.actionError, contains('run ativa'));
    expect(controller.selectedRun, isNull);
    controller.dispose();
  });

  test('401 no login mantém usuário desconectado', () async {
    final api = FleetApiClient(
      baseUri: Uri.parse('http://localhost/'),
      client: MockClient((request) async {
        if (request.url.path == '/api/health') {
          return jsonResponse({'status': 'UP'});
        }
        return jsonResponse({'detail': 'não autorizado'}, 401);
      }),
    );
    final controller = FleetController(api: api);
    expect(await controller.login('token'), isFalse);
    expect(controller.isAuthenticated, isFalse);
    expect(controller.loginError, contains('401'));
    controller.dispose();
  });
}
