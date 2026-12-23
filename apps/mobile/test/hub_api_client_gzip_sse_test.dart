import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';

/// Gzip-compressed SSE bytes produced with Z_SYNC_FLUSH after each frame:
/// frame 1 (`seq:1`), frame 2 (`seq:2`), then the gzip trailer. Keeping the
/// bytes real (not a plain-text mock) proves dart:io/IOClient inflates chunked
/// gzip incrementally instead of buffering until the response closes.
const _frame1Gzip =
    'H4sIAAAAAAAAE0otS80rsVLITS0uTkxP5UpJLEm0UqhWKk4tVLIyrOXiAgAAAP//';
const _frame2Gzip = 'SsUjbwSUBwAAAP//';
const _trailerGzip = 'AwD2hGU3QAAAAA==';

void main() {
  test(
    'HubApiClient.connectSse sends Accept-Encoding gzip and emits both '
    'incremental Z_SYNC_FLUSH gzip SSE frames promptly',
    () async {
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      server.autoCompress = false;
      String? seenAcceptEncoding;
      final releaseSecondFrame = Completer<void>();

      server.listen((request) async {
        if (request.uri.path != '/api/stream') {
          request.response.statusCode = 404;
          await request.response.close();
          return;
        }
        seenAcceptEncoding = request.headers.value('accept-encoding');
        final response = request.response;
        response.statusCode = 200;
        response.headers.set('content-type', 'text/event-stream');
        response.headers.set('content-encoding', 'gzip');
        response.bufferOutput = false;
        response.add(base64Decode(_frame1Gzip));
        await response.flush();
        // Hold frame 2 until the client proves frame 1 arrived without waiting
        // for the HTTP response to finish.
        await releaseSecondFrame.future.timeout(
          const Duration(seconds: 2),
          onTimeout: () {},
        );
        response.add(base64Decode(_frame2Gzip));
        await response.flush();
        response.add(base64Decode(_trailerGzip));
        await response.flush();
        await response.close();
      });

      final client = HubApiClient(
        baseUrl: 'http://127.0.0.1:${server.port}',
        token: 'tok',
      );
      final first = Completer<SseEvent>();
      final second = Completer<SseEvent>();
      final received = <SseEvent>[];
      final sub = client.connectSse().listen(
        (event) {
          received.add(event);
          if (received.length == 1 && !first.isCompleted) {
            first.complete(event);
          } else if (received.length == 2 && !second.isCompleted) {
            second.complete(event);
          }
        },
        onError: (Object error, StackTrace stack) {
          if (!first.isCompleted) first.completeError(error, stack);
          if (!second.isCompleted) second.completeError(error, stack);
        },
      );
      addTearDown(() async {
        await sub.cancel();
        client.close();
        await server.close(force: true);
      });

      final frame1 = await first.future.timeout(const Duration(seconds: 1));
      expect(seenAcceptEncoding?.toLowerCase(), contains('gzip'));
      expect(frame1.data, contains('"seq":1'));

      releaseSecondFrame.complete();
      final frame2 = await second.future.timeout(const Duration(seconds: 1));
      expect(frame2.data, contains('"seq":2'));
      expect(received, hasLength(2));
    },
  );
}
