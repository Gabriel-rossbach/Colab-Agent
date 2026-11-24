import 'dart:convert';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:fleet_panel/src/fleet_app.dart';
import 'package:fleet_panel/src/api_client.dart';
import 'package:fleet_panel/src/fleet_controller.dart';

void main() {
  testWidgets('login, seis máquinas, plano, confirmação e cancelamento',
      (tester) async {
    var exists = false;
    var state = 'WAITING_CONFIRMATION';

    Map<String, Object?> run() => {
          'id': 'r1',
          'request': 'missão de teste',
          'browserEnabled': true,
          'state': state,
          'plan': {
            'request': 'plano de teste',
            'tasks': [
              {'cpu': 'cpu1', 'task': '1', 'prompt': 'buscar'},
            ],
          },
        };

    final api = FleetApiClient(
      baseUri: Uri.parse('http://localhost/'),
      client: MockClient((request) async {
        final path = request.url.path;
        Object? body;
        var status = 200;
        if (path == '/api/health') {
          body = {'status': 'UP'};
        } else if (path == '/api/runs' && request.method == 'GET') {
          body = exists ? [run()] : [];
        } else if (path == '/api/runs' && request.method == 'POST') {
          exists = true;
          state = 'WAITING_CONFIRMATION';
          body = run();
          status = 201;
        } else if (path == '/api/runs/r1' && request.method == 'GET') {
          body = run();
        } else if (path == '/api/runs/r1/events') {
          body = [];
        } else if (path == '/api/runs/r1/confirm') {
          state = 'EXECUTING';
          body = run();
        } else if (path == '/api/runs/r1/cancel') {
          state = 'CANCELLING';
          body = run();
        } else {
          body = {'detail': 'not found'};
          status = 404;
        }
        return http.Response(
          jsonEncode(body),
          status,
          headers: {'content-type': 'application/json; charset=utf-8'},
        );
      }),
    );
    final controller = FleetController(api: api);

    await tester.pumpWidget(FleetApp(controller: controller));
    expect(find.byKey(const Key('token-field')), findsOneWidget);

    await tester.enterText(find.byKey(const Key('token-field')), 'token');
    await tester.tap(find.byKey(const Key('login-button')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    expect(find.text('Nova missão'), findsOneWidget);
    expect(find.text('cpu1'), findsOneWidget);
    expect(find.text('cpu6'), findsOneWidget);

    await tester.enterText(
        find.byKey(const Key('mission-field')), 'missão de teste');
    await tester.tap(find.byKey(const Key('browser-switch')));
    await tester.tap(find.byKey(const Key('create-run-button')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    final confirm = find.byKey(const Key('confirm-run-button'));
    await Scrollable.ensureVisible(tester.element(confirm), alignment: 0.5);
    await tester.pump();
    await tester.tap(confirm);
    await tester.pump();
    expect(find.text('Confirmar execução'), findsOneWidget);
    await tester.tap(find.byKey(const Key('confirm-dialog-button')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(state, 'EXECUTING');

    final cancel = find.byKey(const Key('cancel-run-button'));
    await Scrollable.ensureVisible(tester.element(cancel), alignment: 0.5);
    await tester.pump();
    await tester.tap(cancel);
    await tester.pump();
    expect(find.text('Cancelar run?'), findsOneWidget);
    await tester.tap(find.byKey(const Key('cancel-dialog-button')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(state, 'CANCELLING');

    await tester.pumpWidget(const SizedBox.shrink());
    controller.dispose();
  });
}
