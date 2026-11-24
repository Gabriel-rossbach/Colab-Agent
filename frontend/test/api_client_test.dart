import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:fleet_panel/src/api_client.dart';

void main() {
  test('cliente usa same-origin, Bearer em memória e contrato REST', () async {
    final requests = <http.Request>[];
    final client = MockClient((request) async {
      requests.add(request);
      final path = request.url.path;
      if (path == '/api/health') {
        return http.Response('{"status":"UP"}', 200);
      }
      if (path == '/api/runs' && request.method == 'GET') {
        return http.Response('[]', 200);
      }
      if (path == '/api/runs' && request.method == 'POST') {
        expect(jsonDecode(request.body), {
          'request': 'missão',
          'browserEnabled': true,
        });
        return http.Response(
          '{"id":"r1","request":"missão","browserEnabled":true,"state":"PLANNING"}',
          201,
        );
      }
      if (path == '/api/runs/r1/events') {
        expect(request.url.queryParameters['after'], '7');
        return http.Response('[]', 200);
      }
      if (path == '/api/runs/r1/confirm' || path == '/api/runs/r1/cancel') {
        return http.Response('{"id":"r1","state":"EXECUTING"}', 200);
      }
      return http.Response('{"error":"not found"}', 404);
    });
    final api = FleetApiClient(
      client: client,
      baseUri: Uri.parse('http://localhost/'),
    );

    expect(api.hasToken, isFalse);
    await api.health();
    expect(requests.single.headers.containsKey('Authorization'), isFalse);

    api.setToken('token-de-teste');
    expect(api.hasToken, isTrue);
    expect(await api.listRuns(), isEmpty);
    final created = await api.createRun(
      request: 'missão',
      browserEnabled: true,
    );
    expect(created.id, 'r1');
    await api.confirmRun('r1');
    await api.cancelRun('r1');
    expect(await api.getEvents('r1', after: 7), isEmpty);

    expect(
      requests.where((request) => request.url.path != '/api/health').every(
            (request) =>
                request.headers['Authorization'] == 'Bearer token-de-teste',
          ),
      isTrue,
    );
    api.clearToken();
    expect(api.hasToken, isFalse);
    api.close();
  });

  test('erro 401 é traduzido sem vazar o token', () async {
    final api = FleetApiClient(
      client: MockClient(
        (request) async => http.Response(
          '{"detail":"Bearer token-de-teste\nToken inválido ou expirado (401)."}',
          401,
        ),
      ),
      baseUri: Uri.parse('http://localhost/'),
    )..setToken('token-de-teste');

    expect(
      () => api.listRuns(),
      throwsA(
        isA<ApiException>()
            .having((error) => error.isUnauthorized, '401', isTrue)
            .having(
              (error) => error.userMessage.contains('token-de-teste'),
              'token oculto',
              isFalse,
            ),
      ),
    );
    api.close();
  });
}
