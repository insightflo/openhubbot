import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';
import 'package:http/http.dart' as http;
import 'package:http_parser/http_parser.dart';

import '../models/hub_models.dart';
import '../models/hubbot_provider_logic.dart';

class HubApiException implements Exception {
  HubApiException(
    this.message, {
    this.statusCode,
    this.isAuthGate = false,
    this.authGate = AuthGateType.none,
  });
  final String message;
  final int? statusCode;
  final bool isAuthGate;
  final AuthGateType authGate;

  @override
  String toString() =>
      statusCode != null ? 'HTTP $statusCode: $message' : message;
}

class ConnectionTestResult {
  const ConnectionTestResult({
    required this.ok,
    required this.message,
    this.peerCount = 0,
    this.unauthorized = false,
    this.authGate = AuthGateType.none,
  });

  final bool ok;
  final String message;
  final int peerCount;
  final bool unauthorized;
  final AuthGateType authGate;
}

/// Outcome of `DELETE /api/messages/<id>` from the hub.
enum CancelPendingResult { cancelled, alreadyDelivered, notFound }

/// Server/local snapshot of completed task rooms hidden from the chat list.
class HiddenTaskRoomPrefs {
  const HiddenTaskRoomPrefs({
    this.hiddenRoomIds = const <String>{},
    this.autoHideCompleted = false,
  });

  final Set<String> hiddenRoomIds;
  final bool autoHideCompleted;

  factory HiddenTaskRoomPrefs.fromJson(Map<String, dynamic> json) {
    final rawIds = json['hidden_room_ids'];
    final ids = <String>{};
    if (rawIds is List) {
      for (final raw in rawIds) {
        final id = raw?.toString().trim() ?? '';
        if (id.isNotEmpty) ids.add(id);
      }
    }
    return HiddenTaskRoomPrefs(
      hiddenRoomIds: Set<String>.unmodifiable(ids),
      autoHideCompleted: json['auto_hide_completed'] == true,
    );
  }

  Map<String, dynamic> toJson() => <String, dynamic>{
    'hidden_room_ids': (hiddenRoomIds.toList()..sort()),
    'auto_hide_completed': autoHideCompleted,
  };
}

String normalizeHubUrl(String raw) {
  var value = raw.trim();
  if (value.isEmpty) return '';
  if (!value.startsWith('http://') && !value.startsWith('https://')) {
    final isLocal =
        value.startsWith('127.') ||
        value.startsWith('localhost') ||
        value.startsWith('10.') ||
        value.startsWith('192.168.');
    value = '${isLocal ? 'http' : 'https'}://$value';
  }
  value = value.replaceAll(RegExp(r'/+$'), '');
  for (final suffix in ['/dashboard', '/board', '/mcp', '/health']) {
    if (value.endsWith(suffix)) {
      value = value.substring(0, value.length - suffix.length);
    }
  }
  return value.replaceAll(RegExp(r'/+$'), '');
}

String deriveHubName(String url) {
  try {
    final uri = Uri.parse(normalizeHubUrl(url));
    if (uri.host.isNotEmpty) return uri.host;
  } catch (_) {}
  return 'peers-bridge';
}

const _attachmentMimeTypes = {
  'png': 'image/png',
  'jpg': 'image/jpeg',
  'jpeg': 'image/jpeg',
  'gif': 'image/gif',
  'webp': 'image/webp',
  'heic': 'image/heic',
  'heif': 'image/heif',
  'svg': 'image/svg+xml',
  'pdf': 'application/pdf',
  'txt': 'text/plain',
  'md': 'text/plain',
  'csv': 'text/csv',
  'html': 'text/html',
  'htm': 'text/html',
  'json': 'application/json',
  'zip': 'application/zip',
  'docx':
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'pptx':
      'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  'mp3': 'audio/mpeg',
  'wav': 'audio/wav',
  'm4a': 'audio/mp4',
  'mp4': 'video/mp4',
  'mov': 'video/quicktime',
  'webm': 'video/webm',
};

MediaType? _mediaTypeForFilename(String filename) {
  final dotIndex = filename.lastIndexOf('.');
  if (dotIndex < 0 || dotIndex == filename.length - 1) return null;
  final mime =
      _attachmentMimeTypes[filename.substring(dotIndex + 1).toLowerCase()];
  return mime == null ? null : MediaType.parse(mime);
}

class HubApiClient {
  HubApiClient({
    required String baseUrl,
    required this.token,
    this.extraHeaders = const {},
    http.Client? httpClient,
    this.sseIdleTimeout = const Duration(seconds: 45),
  }) : baseUrl = normalizeHubUrl(baseUrl),
       _client = httpClient ?? http.Client();

  static const _updateTimeout = Duration(seconds: 60);

  final String baseUrl;
  final String token;
  final Map<String, String> extraHeaders;
  final Duration sseIdleTimeout;
  final http.Client _client;

  Map<String, String> _headers({bool jsonBody = false}) {
    final headers = <String, String>{'Accept': 'application/json'};
    for (final entry in extraHeaders.entries) {
      final k = entry.key.trim();
      final v = entry.value.trim();
      if (k.isNotEmpty && v.isNotEmpty) {
        headers[k] = v;
      }
    }
    if (token.trim().isNotEmpty) {
      headers['Authorization'] = token.startsWith('Bearer ')
          ? token.trim()
          : 'Bearer ${token.trim()}';
    }
    if (jsonBody) {
      headers['Content-Type'] = 'application/json';
    }
    return headers;
  }

  /// Headers attached to inline image / media requests (`Image.network`).
  Map<String, String> get imageHeaders => _headers();

  Uri _uri(String path, [Map<String, String>? query]) {
    final parsed = Uri.parse('$baseUrl$path');
    return query == null ? parsed : parsed.replace(queryParameters: query);
  }

  /// Never carries credentials: callers must authenticate with [imageHeaders]
  /// (or native request headers), not the URL.
  String attachmentUrl(String attachmentId, {bool inline = true}) {
    return _uri(
      '/attachments/${Uri.encodeComponent(attachmentId)}',
      inline ? const {'inline': '1'} : null,
    ).toString();
  }

  String _authDiagnosticTag(int statusCode, {String? location}) {
    String cookieVal = '';
    var hasServiceToken = false;
    for (final e in extraHeaders.entries) {
      final k = e.key.trim().toLowerCase();
      final v = e.value.trim();
      if (k == 'cookie' && v.isNotEmpty) {
        cookieVal = v;
      } else if ((k == 'cf-access-client-id' ||
              k == 'cf-access-client-secret') &&
          v.isNotEmpty) {
        hasServiceToken = true;
      }
    }
    var hasCfJwt = false;
    for (final part in cookieVal.split(';')) {
      final idx = part.indexOf('=');
      if (idx <= 0) continue;
      final name = part.substring(0, idx).trim();
      final val = part.substring(idx + 1).trim();
      if (name == 'CF_Authorization' && val.isNotEmpty) {
        hasCfJwt = true;
        break;
      }
    }
    final parts = <String>[
      'HTTP $statusCode',
      'CF쿠키:${hasCfJwt ? '있음' : '없음'}',
      if (hasServiceToken) 'ST헤더:있음',
    ];
    if (location != null && location.contains('meta=')) {
      try {
        final meta = Uri.parse(location).queryParameters['meta'] ?? '';
        final segs = meta.split('.');
        if (segs.length == 3) {
          final norm = base64Url.normalize(segs[1]);
          final decoded = jsonDecode(utf8.decode(base64Url.decode(norm)));
          if (decoded is Map) {
            final authStatus = decoded['auth_status']?.toString().trim() ?? '';
            if (authStatus.isNotEmpty) parts.add('auth=$authStatus');
          }
        }
      } catch (_) {}
    }
    return '[${parts.join(' · ')}]';
  }

  Future<http.StreamedResponse> _sendPreservingAuthRedirects(
    http.Request Function(Uri target) buildRequest,
    Uri initialUri, {
    required Duration timeout,
  }) async {
    var currentUri = initialUri;
    for (var hop = 0; hop < 2; hop++) {
      final req = buildRequest(currentUri)..followRedirects = false;
      final streamed = await _client.send(req).timeout(timeout);
      final code = streamed.statusCode;
      if (code == 301 ||
          code == 302 ||
          code == 303 ||
          code == 307 ||
          code == 308) {
        final loc = (streamed.headers['location'] ?? '').trim();
        final resolved = loc.isNotEmpty ? currentUri.resolve(loc) : null;
        final lowerLoc = loc.toLowerCase();
        final isAuthRedirect =
            lowerLoc.contains('cloudflareaccess') ||
            lowerLoc.contains('/cdn-cgi/access') ||
            lowerLoc.contains('/login');
        if (hop == 0 &&
            resolved != null &&
            !isAuthRedirect &&
            resolved.host.toLowerCase() == currentUri.host.toLowerCase() &&
            resolved.toString() != currentUri.toString()) {
          await streamed.stream.drain<void>();
          currentUri = resolved;
          continue;
        }
      }
      return streamed;
    }
    final req = buildRequest(currentUri)..followRedirects = false;
    return _client.send(req).timeout(timeout);
  }

  Future<Map<String, dynamic>> _requestJson(
    String method,
    String path, {
    Map<String, String>? query,
    Map<String, dynamic>? body,
    Map<String, String>? extraHeaders,
    Duration timeout = const Duration(seconds: 15),
  }) async {
    final uri = _uri(path, query);
    final streamed = await _sendPreservingAuthRedirects(
      (target) {
        final req = http.Request(method, target);
        req.headers.addAll(_headers(jsonBody: body != null));
        if (extraHeaders != null) {
          for (final entry in extraHeaders.entries) {
            final k = entry.key.trim();
            final v = entry.value.trim();
            if (k.isNotEmpty && v.isNotEmpty) req.headers[k] = v;
          }
        }
        if (body != null) {
          req.body = jsonEncode(body);
        }
        return req;
      },
      uri,
      timeout: timeout,
    );
    final resp = await http.Response.fromStream(streamed);
    final location = (resp.headers['location'] ?? '').trim();
    final lowerLoc = location.toLowerCase();
    if (resp.statusCode >= 300 &&
        resp.statusCode < 400 &&
        location.isNotEmpty) {
      final isCfLoc =
          lowerLoc.contains('cloudflareaccess') ||
          lowerLoc.contains('/cdn-cgi/access');
      final diag = _authDiagnosticTag(resp.statusCode, location: location);
      throw HubApiException(
        isCfLoc
            ? 'Cloudflare Access 인증이 만료되었거나 필요합니다. [Cloudflare 로그인] 버튼을 눌러 다시 로그인해 주세요. $diag'
            : '외부 로그인 페이지로 리다이렉트되었습니다. 인증 설정을 확인해 주세요. $diag',
        statusCode: resp.statusCode,
        isAuthGate: true,
        authGate: isCfLoc
            ? AuthGateType.cloudflareAccess
            : AuthGateType.customProxy,
      );
    }
    final contentType = (resp.headers['content-type'] ?? '').toLowerCase();
    final wwwAuth = (resp.headers['www-authenticate'] ?? '').toLowerCase();
    final rawText = utf8
        .decode(resp.bodyBytes, allowMalformed: true)
        .trimLeft();
    final isJsonResponse =
        contentType.contains('application/json') ||
        rawText.startsWith('{') ||
        rawText.startsWith('[');
    final looksLikeHtml =
        contentType.contains('text/html') ||
        rawText.startsWith('<!doctype') ||
        rawText.startsWith('<!DOCTYPE') ||
        rawText.startsWith('<html');
    final cfMitigated = (resp.headers['cf-mitigated'] ?? '').isNotEmpty;
    final cfWwwAuth = wwwAuth.contains('cloudflare-access');
    final isCfAccess =
        cfMitigated ||
        cfWwwAuth ||
        ((looksLikeHtml || !isJsonResponse) &&
            (rawText.contains('cloudflareaccess') ||
                rawText.contains('Cloudflare Access') ||
                rawText.contains('cdn-cgi/access')));
    if (looksLikeHtml || isCfAccess) {
      final gate = isCfAccess
          ? AuthGateType.cloudflareAccess
          : AuthGateType.customProxy;
      final diag = _authDiagnosticTag(resp.statusCode);
      throw HubApiException(
        isCfAccess
            ? 'Cloudflare Access 인증이 만료되었거나 필요합니다. [Cloudflare 로그인] 버튼을 눌러 다시 로그인해 주세요. $diag'
            : '이 서버 앞에 외부 로그인/프록시 인증이 감지되었습니다. 인증 헤더를 입력하거나 접근 설정을 확인해 주세요. $diag',
        statusCode: resp.statusCode,
        isAuthGate: true,
        authGate: gate,
      );
    }
    if (resp.statusCode == 401 && wwwAuth.startsWith('basic')) {
      throw HubApiException(
        'HTTP Basic 인증이 필요합니다. 아래에 프록시 인증 정보를 입력해 주세요.',
        statusCode: 401,
        isAuthGate: true,
        authGate: AuthGateType.basicAuth,
      );
    }
    Map<String, dynamic> decoded = const {};
    var validJson = false;
    try {
      if (rawText.isNotEmpty) {
        decoded = _decodeJsonBody(resp.bodyBytes);
        validJson = true;
      }
    } catch (_) {}
    if (resp.statusCode >= 400) {
      final err =
          (decoded['message'] ??
                  decoded['error'] ??
                  (resp.statusCode == 401
                      ? '인증 실패: 허브 토큰을 확인하세요.'
                      : resp.reasonPhrase ?? 'Request failed'))
              .toString();
      throw HubApiException(
        err,
        statusCode: resp.statusCode,
        isAuthGate: resp.statusCode == 401 || resp.statusCode == 403,
        authGate: AuthGateType.none,
      );
    }
    if (rawText.isNotEmpty && !validJson) {
      throw HubApiException(
        '허브 응답이 올바른 JSON 형식이 아닙니다.',
        statusCode: resp.statusCode,
      );
    }
    return decoded;
  }

  /// Lightweight liveness probe against `GET /health` with a short timeout.
  Future<Map<String, dynamic>> probeHealth({
    Duration timeout = const Duration(seconds: 6),
  }) async {
    final health = await _requestJson('GET', '/health', timeout: timeout);
    final status = (health['status'] ?? '').toString().toLowerCase();
    final ok = health['ok'] == true || status == 'ok';
    if (!ok) {
      throw HubApiException('허브 /health 응답이 올바르지 않습니다.');
    }
    return health;
  }

  Future<ConnectionTestResult> testConnection() async {
    try {
      final health = await _requestJson(
        'GET',
        '/health',
        timeout: const Duration(seconds: 8),
      );
      if (health['status'] != 'ok') {
        return const ConnectionTestResult(
          ok: false,
          message: '허브 /health 응답이 올바르지 않습니다.',
        );
      }
      final peersResp = await _requestJson(
        'GET',
        '/api/peers',
        timeout: const Duration(seconds: 8),
      );
      final count = (peersResp['peers'] as List?)?.length ?? 0;
      return ConnectionTestResult(
        ok: true,
        message: '연결 성공! 등록된 피어 $count개',
        peerCount: count,
      );
    } on HubApiException catch (e) {
      return ConnectionTestResult(
        ok: false,
        message: e.authGate != AuthGateType.none
            ? e.message
            : (e.statusCode == 401
                  ? '허브는 응답했지만 토큰이 일치하지 않습니다 (401).'
                  : e.message),
        unauthorized: e.statusCode == 401 || e.isAuthGate,
        authGate: e.authGate,
      );
    } catch (e) {
      return ConnectionTestResult(ok: false, message: '서버에 연결할 수 없습니다: $e');
    }
  }

  Future<HubSnapshot> fetchSnapshot() async {
    final data = await _requestJson('GET', '/api/snapshot');
    return HubSnapshot.fromJson(data);
  }

  Future<CeoInboxSnapshot> fetchInbox({
    int limit = 50,
    String? viewerId,
  }) async {
    final trimmedViewerId = viewerId?.trim() ?? '';
    final data = await _requestJson(
      'GET',
      '/api/inbox',
      query: {
        'limit': '$limit',
        if (trimmedViewerId.isNotEmpty) 'viewer_id': trimmedViewerId,
      },
    );
    return CeoInboxSnapshot.fromJson(data);
  }

  Future<List<HumanApproval>> fetchApprovals({String status = 'all'}) async {
    final data = await _requestJson(
      'GET',
      '/api/approvals',
      query: {'status': status},
    );
    return (data['approvals'] as List? ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(HumanApproval.fromJson)
        .toList();
  }

  Future<HumanApproval> decideApproval(
    int approvalId, {
    required String decision,
    String? note,
    String? decidedBy,
    String? selectedOption,
    List<String>? selectedOptions,
    String? otherText,
    Map<String, dynamic>? answers,
    String? vaultAdminToken,
    bool secretCapable = false,
  }) async {
    final normalizedOptions = selectedOptions
        ?.map((option) => option.trim())
        .where((option) => option.isNotEmpty)
        .toList();
    final trimmedOther = otherText?.trim() ?? '';
    final trimmedVaultToken = vaultAdminToken?.trim() ?? '';
    final data = await _requestJson(
      'POST',
      '/api/approvals/$approvalId/decide',
      extraHeaders: {
        if (trimmedVaultToken.isNotEmpty)
          'X-Vault-Admin-Token': trimmedVaultToken,
      },
      body: {
        'decision': decision,
        if (note != null && note.trim().isNotEmpty) 'note': note.trim(),
        if (decidedBy != null && decidedBy.trim().isNotEmpty)
          'decided_by': decidedBy.trim(),
        if (selectedOption != null && selectedOption.trim().isNotEmpty)
          'selected_option': selectedOption.trim(),
        if (normalizedOptions != null && normalizedOptions.isNotEmpty)
          'selected_options': normalizedOptions,
        if (trimmedOther.isNotEmpty) 'other_text': trimmedOther,
        if (secretCapable) 'secret_capable': true,
        'answers': ?answers,
      },
    );
    final rawApproval = data['approval'];
    if (rawApproval is Map<String, dynamic>) {
      return HumanApproval.fromJson(rawApproval);
    }
    return HumanApproval.fromJson(data);
  }

  Map<String, String> _vaultHeaders(String? vaultAdminToken) {
    final token = vaultAdminToken?.trim() ?? '';
    return <String, String>{
      if (token.isNotEmpty) 'X-Vault-Admin-Token': token,
    };
  }

  List<Map<String, dynamic>> _vaultList(Object? raw) {
    if (raw is! List) return const <Map<String, dynamic>>[];
    final items = <Map<String, dynamic>>[];
    for (final entry in raw) {
      if (entry is Map) {
        items.add(Map<String, dynamic>.from(entry));
      }
    }
    return items;
  }

  /// `GET /api/vault/status` — vault key configuration state.
  Future<VaultStatus> fetchVaultStatus() async {
    final data = await _requestJson('GET', '/api/vault/status');
    final status = data['status'];
    if (status is Map) {
      return VaultStatus.fromJson(Map<String, dynamic>.from(status));
    }
    return VaultStatus.fromJson(data);
  }

  /// `POST /api/vault/unlock` — exchanges the admin key for a short-lived
  /// in-memory admin token.
  Future<VaultUnlockSession> unlockVault(String adminKey) async {
    final data = await _requestJson(
      'POST',
      '/api/vault/unlock',
      body: {'admin_key': adminKey.trim()},
    );
    final session = data['session'];
    final map = session is Map
        ? Map<String, dynamic>.from(session)
        : data;
    final merged = <String, dynamic>{...map};
    if (merged['token'] == null && data['token'] != null) {
      merged['token'] = data['token'];
    }
    if (merged['admin_token'] == null && data['admin_token'] != null) {
      merged['admin_token'] = data['admin_token'];
    }
    return VaultUnlockSession.fromJson(merged);
  }

  Future<List<VaultEntry>> fetchVaultEntries({String? vaultAdminToken}) async {
    final data = await _requestJson(
      'GET',
      '/api/vault/entries',
      extraHeaders: _vaultHeaders(vaultAdminToken),
    );
    final raw = data['entries'] ?? data['items'] ?? data['vault_entries'];
    return List<VaultEntry>.unmodifiable(
      _vaultList(raw).map(VaultEntry.fromJson),
    );
  }

  Future<VaultEntry> createVaultEntry({
    required String name,
    required String value,
    String label = '',
    String kind = '',
    String serviceHint = '',
    bool allowSubdomains = false,
    String injectHeader = '',
    String injectPrefix = '',
    String? username,
    List<String> allowedBots = const <String>[],
    bool allowProxy = false,
    bool allowLease = false,
    String? vaultAdminToken,
  }) async {
    final trimmedName = name.trim();
    final trimmedLabel = label.trim();
    final trimmedKind = kind.trim();
    final trimmedHeader = injectHeader.trim();
    final data = await _requestJson(
      'POST',
      '/api/vault/entries',
      extraHeaders: _vaultHeaders(vaultAdminToken),
      body: <String, dynamic>{
        'name': trimmedName,
        'label': trimmedLabel.isEmpty ? trimmedName : trimmedLabel,
        'kind': trimmedKind.isEmpty ? 'generic' : trimmedKind,
        'service_hint': serviceHint.trim(),
        if (allowSubdomains) 'allow_subdomains': true,
        if (trimmedHeader.isNotEmpty) 'inject_header': trimmedHeader,
        if (injectPrefix.isNotEmpty) 'inject_prefix': injectPrefix,
        'username': ?username?.trim(),
        'value': value,
        'allowed_bots': allowedBots,
        'allow_proxy': allowProxy,
        'allow_lease': allowLease,
      },
    );
    final entry = data['entry'];
    return VaultEntry.fromJson(
      entry is Map ? Map<String, dynamic>.from(entry) : data,
    );
  }

  Future<VaultEntry> updateVaultEntry(
    String id, {
    String? value,
    String? label,
    String? kind,
    String? serviceHint,
    bool? allowSubdomains,
    String? injectHeader,
    String? injectPrefix,
    String? username,
    List<String>? allowedBots,
    bool? allowProxy,
    bool? allowLease,
    String? vaultAdminToken,
  }) async {
    final data = await _requestJson(
      'PATCH',
      '/api/vault/entries/${Uri.encodeComponent(id)}',
      extraHeaders: _vaultHeaders(vaultAdminToken),
      body: <String, dynamic>{
        if (value != null && value.isNotEmpty) 'value': value,
        if (label != null) 'label': label.trim(),
        if (kind != null) 'kind': kind.trim(),
        if (serviceHint != null) 'service_hint': serviceHint.trim(),
        'allow_subdomains': ?allowSubdomains,
        if (injectHeader != null) 'inject_header': injectHeader.trim(),
        'inject_prefix': ?injectPrefix,
        'username': ?username?.trim(),
        'allowed_bots': ?allowedBots,
        'allow_proxy': ?allowProxy,
        'allow_lease': ?allowLease,
      },
    );
    final entry = data['entry'];
    return VaultEntry.fromJson(
      entry is Map ? Map<String, dynamic>.from(entry) : data,
    );
  }

  Future<void> deleteVaultEntry(
    String id, {
    String? vaultAdminToken,
  }) async {
    await _requestJson(
      'DELETE',
      '/api/vault/entries/${Uri.encodeComponent(id)}',
      extraHeaders: _vaultHeaders(vaultAdminToken),
    );
  }

  Future<List<VaultBotKey>> fetchVaultBotKeys({
    String? vaultAdminToken,
  }) async {
    final data = await _requestJson(
      'GET',
      '/api/vault/bot-keys',
      extraHeaders: _vaultHeaders(vaultAdminToken),
    );
    final raw =
        data['bot_keys'] ?? data['keys'] ?? data['items'] ?? data['botKeys'];
    return List<VaultBotKey>.unmodifiable(
      _vaultList(raw).map(VaultBotKey.fromJson),
    );
  }

  Future<VaultBotKey> createVaultBotKey({
    String label = '',
    String botId = '',
    String? vaultAdminToken,
  }) async {
    final data = await _requestJson(
      'POST',
      '/api/vault/bot-keys',
      extraHeaders: _vaultHeaders(vaultAdminToken),
      body: <String, dynamic>{
        if (label.trim().isNotEmpty) 'label': label.trim(),
        if (botId.trim().isNotEmpty) 'bot_id': botId.trim(),
      },
    );
    final rawKey = data['bot_key'] ?? data['botKey'];
    final merged = rawKey is Map
        ? Map<String, dynamic>.from(rawKey)
        : Map<String, dynamic>.from(data);
    for (final field in const ['key', 'raw_key', 'rawKey', 'token']) {
      final value = data[field];
      if (value is String &&
          value.trim().isNotEmpty &&
          merged[field] == null) {
        merged[field] = value;
      }
    }
    return VaultBotKey.fromJson(merged);
  }

  Future<void> revokeVaultBotKey(
    String keyId, {
    String? vaultAdminToken,
  }) async {
    await _requestJson(
      'DELETE',
      '/api/vault/bot-keys/${Uri.encodeComponent(keyId)}',
      extraHeaders: _vaultHeaders(vaultAdminToken),
    );
  }

  Future<List<VaultLease>> fetchVaultLeases({String? vaultAdminToken}) async {
    final data = await _requestJson(
      'GET',
      '/api/vault/leases',
      extraHeaders: _vaultHeaders(vaultAdminToken),
    );
    final raw =
        data['leases'] ?? data['items'] ?? data['vault_leases'];
    return List<VaultLease>.unmodifiable(
      _vaultList(raw).map(VaultLease.fromJson),
    );
  }

  Future<void> revokeVaultLease(
    String leaseId, {
    String? vaultAdminToken,
  }) async {
    await _requestJson(
      'POST',
      '/api/vault/leases/${Uri.encodeComponent(leaseId)}/revoke',
      extraHeaders: _vaultHeaders(vaultAdminToken),
      body: const <String, dynamic>{},
    );
  }

  Future<List<VaultAuditEntry>> fetchVaultAudit({
    int? limit,
    String? vaultAdminToken,
  }) async {
    final data = await _requestJson(
      'GET',
      '/api/vault/audit',
      query: {if (limit != null) 'limit': '$limit'},
      extraHeaders: _vaultHeaders(vaultAdminToken),
    );
    final raw =
        data['audit'] ??
        data['audit_log'] ??
        data['entries'] ??
        data['items'];
    return List<VaultAuditEntry>.unmodifiable(
      _vaultList(raw).map(VaultAuditEntry.fromJson),
    );
  }

  Future<LinkSafetyResult> checkLinkSafety(String url, {String? label}) async {
    final data = await _requestJson(
      'GET',
      '/api/link-safety',
      query: {
        'url': url,
        if (label != null && label.trim().isNotEmpty) 'label': label.trim(),
      },
      timeout: const Duration(seconds: 10),
    );
    final rawResult = data['result'];
    if (rawResult is Map<String, dynamic>) {
      return LinkSafetyResult.fromJson(rawResult);
    }
    return LinkSafetyResult.fromJson(data);
  }

  /// Fetches the hub's version/update status (`GET /api/version`).
  ///
  /// [appVersion] is sent as `app_version` so the hub can decide
  /// `app_update_available` server-side; it defaults to the shipped
  /// [kAppVersion]. Pass [refresh] to ask the hub to re-query GitHub instead
  /// of serving its cached release lookup (`&refresh=1`).
  /// Compares two semantic version strings (`v0.3.2`, `0.3.2+5`, etc.).
  /// Returns `> 0` if [a] > [b], `< 0` if [a] < [b], `0` if equal or unparseable.
  static int compareSemver(String a, String b) {
    List<int>? parse(String raw) {
      final cleaned = raw
          .trim()
          .replaceFirst(RegExp(r'^[vV]'), '')
          .split('+')
          .first
          .split('-')
          .first;
      final parts = cleaned.split('.');
      if (parts.isEmpty || parts.length > 3) return null;
      final nums = <int>[];
      for (final p in parts) {
        final v = int.tryParse(p);
        if (v == null) return null;
        nums.add(v);
      }
      while (nums.length < 3) {
        nums.add(0);
      }
      return nums;
    }

    final pa = parse(a);
    final pb = parse(b);
    if (pa == null || pb == null) return 0;
    for (var i = 0; i < 3; i++) {
      if (pa[i] != pb[i]) return pa[i] > pb[i] ? 1 : -1;
    }
    return 0;
  }

  /// Queries GitHub Releases directly when no hub is connected (or when the
  /// hub's `/api/version` is unreachable / blocked by an external auth gate).
  /// Fail-open: returns `null` on any transport, rate-limit, or parse failure.
  static Future<VersionInfo?> fetchLatestReleaseFromGitHub({
    String appVersion = kAppVersion,
    String repo = 'insightflo/peers-bridge',
    http.Client? httpClient,
    Uri? endpoint,
  }) async {
    final ownsClient = httpClient == null;
    final client = httpClient ?? http.Client();
    try {
      final uri =
          endpoint ??
          Uri.parse('https://api.github.com/repos/$repo/releases/latest');
      final req = http.Request('GET', uri);
      req.headers['Accept'] = 'application/vnd.github+json';
      req.headers['User-Agent'] = 'peers-bridge-mobile/$appVersion';
      final streamed = await client
          .send(req)
          .timeout(const Duration(seconds: 8));
      final resp = await http.Response.fromStream(streamed);
      if (resp.statusCode != 200) {
        if (endpoint != null) return null;
        // Fallback to github.com/releases/latest redirect (no 60/hr API rate limit).
        final webReq = http.Request(
          'HEAD',
          Uri.parse('https://github.com/$repo/releases/latest'),
        )..followRedirects = false;
        webReq.headers['User-Agent'] = 'peers-bridge-mobile/$appVersion';
        final webStreamed = await client
            .send(webReq)
            .timeout(const Duration(seconds: 8));
        final loc = (webStreamed.headers['location'] ?? '').trim();
        await webStreamed.stream.drain<void>();
        final match = RegExp(
          r'/releases/tag/([^/?#]+)',
          caseSensitive: false,
        ).firstMatch(loc);
        if (match == null) return null;
        final tag = Uri.decodeComponent(match.group(1)!).trim();
        final ver = tag.replaceFirst(RegExp(r'^[vV]'), '');
        if (ver.isEmpty) return null;
        final release = ReleaseInfo(
          version: ver,
          tag: tag,
          htmlUrl:
              'https://github.com/$repo/releases/tag/${Uri.encodeComponent(tag)}',
          apkUrl:
              'https://github.com/$repo/releases/download/${Uri.encodeComponent(tag)}/peers-bridge-android.apk',
        );
        final appUpdate = compareSemver(ver, appVersion) > 0;
        return VersionInfo(
          serverVersion: '',
          appVersion: appVersion,
          repo: repo,
          latestRelease: release,
          checkedAt: DateTime.now().toUtc().toIso8601String(),
          serverUpdateAvailable: false,
          appUpdateAvailable: appUpdate,
          versionMismatch: false,
          updateAvailable: appUpdate,
        );
      }
      final raw = jsonDecode(utf8.decode(resp.bodyBytes, allowMalformed: true));
      if (raw is! Map<String, dynamic>) return null;
      final tag = (raw['tag_name'] ?? '').toString().trim();
      final ver = tag.replaceFirst(RegExp(r'^[vV]'), '');
      if (ver.isEmpty) return null;
      String? apkUrl;
      final assets = raw['assets'];
      if (assets is List) {
        for (final item in assets.whereType<Map<String, dynamic>>()) {
          final name = (item['name'] ?? '').toString().toLowerCase();
          if (name.endsWith('.apk')) {
            final dl = (item['browser_download_url'] ?? '').toString().trim();
            if (dl.isNotEmpty) {
              apkUrl = dl;
              break;
            }
          }
        }
      }
      apkUrl ??=
          'https://github.com/$repo/releases/download/${Uri.encodeComponent(tag)}/peers-bridge-android.apk';
      final htmlUrl =
          (raw['html_url'] ?? 'https://github.com/$repo/releases/latest')
              .toString();
      final release = ReleaseInfo(
        version: ver,
        tag: tag,
        htmlUrl: htmlUrl,
        apkUrl: apkUrl,
        publishedAt: raw['published_at']?.toString(),
        notes: (raw['body'] ?? '').toString().trim(),
      );
      final appUpdate = compareSemver(ver, appVersion) > 0;
      return VersionInfo(
        serverVersion: '',
        appVersion: appVersion,
        repo: repo,
        latestRelease: release,
        checkedAt: DateTime.now().toUtc().toIso8601String(),
        serverUpdateAvailable: false,
        appUpdateAvailable: appUpdate,
        versionMismatch: false,
        updateAvailable: appUpdate,
      );
    } catch (_) {
      return null;
    } finally {
      if (ownsClient) client.close();
    }
  }

  Future<VersionInfo> fetchVersionInfo({
    String appVersion = kAppVersion,
    bool refresh = false,
  }) async {
    final data = await _requestJson(
      'GET',
      '/api/version',
      query: {'app_version': appVersion, if (refresh) 'refresh': '1'},
    );
    return VersionInfo.fromJson(data);
  }

  /// Triggers the hub's self-update (`POST /api/system/update`).
  ///
  /// A 2xx response is returned as-is. A 4xx JSON error (e.g. 403
  /// `self_update_disabled`, 409 already-updating) is converted into a
  /// `ServerUpdateResult(ok: false, ...)` carrying `error`, `message` and
  /// `update_command` so callers can render the manual fallback instead of
  /// catching an opaque exception. Network/transport failures still throw.
  Future<ServerUpdateResult> triggerServerUpdate() async {
    final uri = _uri('/api/system/update');
    final req = http.Request('POST', uri);
    req.headers.addAll(_headers(jsonBody: true));
    req.body = '{}';

    final streamed = await _client.send(req).timeout(_updateTimeout);
    final resp = await http.Response.fromStream(streamed);
    Map<String, dynamic> decoded = const {};
    try {
      decoded = _decodeJsonBody(resp.bodyBytes);
    } catch (_) {}

    if (resp.statusCode >= 200 && resp.statusCode < 300) {
      return ServerUpdateResult.fromJson(decoded, ok: true);
    }
    // 4xx with a JSON body is an *expected* business outcome (self-update
    // disabled, busy, forbidden): surface it, don't throw.
    if (resp.statusCode >= 400 && resp.statusCode < 500 && decoded.isNotEmpty) {
      return ServerUpdateResult.fromJson(decoded, ok: false);
    }
    final err =
        (decoded['message'] ??
                decoded['error'] ??
                resp.reasonPhrase ??
                'Server update failed')
            .toString();
    throw HubApiException(err, statusCode: resp.statusCode);
  }

  /// Triggers a peer adapter update (`POST /api/peers/<id>/update`).
  ///
  /// Remote-bridge peers are queued for an in-place bridge update; chat-only
  /// bots receive an update request message instead. Expected 4xx business
  /// failures (unknown peer, already updating, unsupported mode) are returned
  /// as `ok: false` results so the mobile sheet can show friendly feedback.
  Future<PeerUpdateResult> triggerPeerUpdate(String peerId) async {
    final uri = _uri('/api/peers/${Uri.encodeComponent(peerId)}/update');
    final req = http.Request('POST', uri);
    req.headers.addAll(_headers(jsonBody: true));
    req.body = '{}';

    final streamed = await _client.send(req).timeout(_updateTimeout);
    final resp = await http.Response.fromStream(streamed);
    Map<String, dynamic> decoded = const {};
    try {
      decoded = _decodeJsonBody(resp.bodyBytes);
    } catch (_) {}

    if (resp.statusCode >= 200 && resp.statusCode < 300) {
      return PeerUpdateResult.fromJson(decoded, ok: true);
    }
    if (resp.statusCode >= 400 && resp.statusCode < 500 && decoded.isNotEmpty) {
      return PeerUpdateResult.fromJson(decoded, ok: false);
    }
    final err =
        (decoded['message'] ??
                decoded['detail'] ??
                decoded['error'] ??
                resp.reasonPhrase ??
                'Peer update failed')
            .toString();
    throw HubApiException(err, statusCode: resp.statusCode);
  }

  /// Requests a backend connection probe (`mode: 'probe'`) or bridge process
  /// restart (`mode: 'restart'`) for [peerId].
  ///
  /// Posts to the non-`/api` route (`POST /peers/<id>/reconnect`) first so
  /// hubs behind Cloudflare Access / reverse proxies route cleanly, and falls
  /// back to `POST /api/peers/<id>/reconnect` ONLY on HTTP 404 or 405 when
  /// not intercepted by an auth gate.
  Future<PeerReconnectResult> reconnectPeer(
    String peerId, {
    String mode = 'probe',
  }) async {
    final cleanId = peerId.trim();
    final reqMode = mode == 'restart' ? 'restart' : 'probe';
    final encodedId = Uri.encodeComponent(cleanId);
    final body = <String, dynamic>{'mode': reqMode};

    Map<String, dynamic> data;
    try {
      data = await _requestJson(
        'POST',
        '/peers/$encodedId/reconnect',
        body: body,
      );
    } on HubApiException catch (e) {
      if ((e.statusCode == 404 || e.statusCode == 405) && !e.isAuthGate) {
        data = await _requestJson(
          'POST',
          '/api/peers/$encodedId/reconnect',
          body: body,
        );
      } else {
        rethrow;
      }
    }

    final ok = data['ok'] is bool ? data['ok'] as bool : true;
    return PeerReconnectResult.fromJson(
      data,
      ok: ok,
      fallbackTargetId: cleanId,
      fallbackMode: reqMode,
    );
  }

  /// Calls a HubBot endpoint on the non-`/api` route first (Cloudflare
  /// Access/reverse-proxy safe) and falls back to `/api/...` ONLY on HTTP
  /// 404/405 that is not an auth gate. A 401/403 or HTML login page NEVER
  /// triggers a fallback retry, so expired sessions surface immediately.
  Future<Map<String, dynamic>> _requestHubBot(
    String method,
    String path, {
    Map<String, dynamic>? body,
    Map<String, String>? query,
    Duration timeout = const Duration(seconds: 20),
  }) async {
    try {
      return await _requestJson(
        method,
        path,
        body: body,
        query: query,
        timeout: timeout,
      );
    } on HubApiException catch (e) {
      final isPathMiss = e.statusCode == 404 || e.statusCode == 405;
      if (isPathMiss && !e.isAuthGate) {
        return _requestJson(
          method,
          '/api$path',
          body: body,
          query: query,
          timeout: timeout,
        );
      }
      rethrow;
    }
  }

  /// Fetches the HubBot AI-brain config (`GET /hubbot/config`).
  Future<HubBotConfig> fetchHubBotConfig() async {
    final data = await _requestHubBot('GET', '/hubbot/config');
    return HubBotConfig.fromJson(data);
  }

  /// Persists a partial HubBot config (`PUT /hubbot/config`).
  Future<HubBotConfig> saveHubBotConfig(Map<String, dynamic> body) async {
    final data = await _requestHubBot('PUT', '/hubbot/config', body: body);
    return HubBotConfig.fromJson(data);
  }

  /// Resets HubBot back to the keyless built-in mode (`DELETE /hubbot/config`).
  Future<HubBotConfig> resetHubBotConfig() async {
    final data = await _requestHubBot('DELETE', '/hubbot/config');
    return HubBotConfig.fromJson(data);
  }

  /// Fetches the model list for one provider
  /// (`GET /hubbot/models?provider=...&slot=...`).
  ///
  /// Older hubs without the route fail soft to the static provider catalog
  /// instead of surfacing an error or hiding the editable model field.
  Future<HubBotProviderModelsResponse> fetchHubBotProviderModels(
    String provider, {
    String? slot,
    bool refresh = false,
  }) async {
    final normalized = provider.trim();
    if (normalized.isEmpty || normalized == 'none') {
      return HubBotProviderModelsResponse(
        provider: normalized,
        source: 'catalog',
        models: const <HubBotProviderModelOption>[],
      );
    }
    final query = <String, String>{
      'provider': normalized,
      if (slot != null && slot.trim().isNotEmpty) 'slot': slot.trim(),
      'refresh': refresh ? '1' : '0',
    };
    try {
      final data = await _requestHubBot(
        'GET',
        '/hubbot/models',
        query: query,
      );
      return HubBotProviderModelsResponse.fromJson(
        data,
        provider: normalized,
      );
    } catch (e) {
      return HubBotProviderModelsResponse.catalog(
        provider: normalized,
        models: _catalogModelsFor(normalized),
        liveError: e.toString(),
      );
    }
  }

  List<HubBotProviderModelOption> _catalogModelsFor(String provider) {
    final spec = hubBotFallbackProvider(provider);
    final out = <HubBotProviderModelOption>[];
    void add(String raw) {
      final id = raw.trim();
      if (id.isEmpty) return;
      if (out.any((m) => m.id == id)) return;
      out.add(HubBotProviderModelOption(id: id, label: id));
    }

    if (spec != null) add(spec.defaultModel);
    if (provider == 'openai') add('gpt-5.2');
    return List<HubBotProviderModelOption>.unmodifiable(out);
  }

  /// Saves a vault API key / base URL for one provider without changing the
  /// active primary provider or requiring a model
  /// (`PUT /hubbot/providers/:id/credential`).
  Future<HubBotConfig> saveHubBotProviderCredential(
    String provider, {
    String? apiKey,
    String? baseUrl,
  }) async {
    final id = provider.trim();
    final body = <String, dynamic>{};
    final key = apiKey?.trim() ?? '';
    final base = baseUrl?.trim() ?? '';
    if (key.isNotEmpty) body['api_key'] = key;
    if (base.isNotEmpty) body['base_url'] = base;
    final data = await _requestHubBot(
      'PUT',
      '/hubbot/providers/${Uri.encodeComponent(id)}/credential',
      body: body,
    );
    return HubBotConfig.fromJson(data);
  }

  /// Deletes a provider's vault credential (active or inactive)
  /// (`DELETE /hubbot/providers/:id/credential`).
  Future<HubBotConfig> deleteHubBotProviderCredential(String provider) async {
    final id = provider.trim();
    final data = await _requestHubBot(
      'DELETE',
      '/hubbot/providers/${Uri.encodeComponent(id)}/credential',
    );
    return HubBotConfig.fromJson(data);
  }

  /// Fetches the Telegram bot connection config
  /// (`GET /hubbot/telegram/config`).
  ///
  /// Older hubs without the route (404/405/501) fail open with `null` so the
  /// settings sheet can hide the Telegram card instead of surfacing an error.
  Future<Map<String, dynamic>?> fetchHubBotTelegramConfig() async {
    try {
      return await _requestHubBot('GET', '/hubbot/telegram/config');
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return null;
      rethrow;
    }
  }

  /// Persists the Telegram bot connection (`PUT /hubbot/telegram/config`).
  ///
  /// [body] carries `bot_token` (only when a new token was typed),
  /// `allowed_chat_ids` and `enabled`. The response echoes the stored config
  /// with the token masked as `token_hint`.
  Future<Map<String, dynamic>> saveHubBotTelegramConfig(
    Map<String, dynamic> body,
  ) async {
    return _requestHubBot('PUT', '/hubbot/telegram/config', body: body);
  }

  /// Clears the stored Telegram bot token and chat allow list
  /// (`DELETE /hubbot/telegram/config`).
  Future<Map<String, dynamic>> deleteHubBotTelegramConfig() async {
    return _requestHubBot('DELETE', '/hubbot/telegram/config');
  }

  /// Probes the Telegram bot token (`POST /hubbot/telegram/test`).
  ///
  /// [botToken] lets the settings sheet test the *unsaved* token field; when
  /// null the persisted token is probed. Always sends a JSON object body so
  /// hubs behind reverse proxies never receive a bodyless POST. Older hubs
  /// without the route fail open with a structured not-ok result (never an
  /// exception) so the button stays safe on every hub.
  Future<Map<String, dynamic>> testHubBotTelegramConnection({
    String? botToken,
  }) async {
    final body = <String, dynamic>{};
    final token = botToken?.trim() ?? '';
    if (token.isNotEmpty) body['bot_token'] = token;
    try {
      return await _requestHubBot(
        'POST',
        '/hubbot/telegram/test',
        body: body,
        timeout: const Duration(seconds: 20),
      );
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) {
        return <String, dynamic>{
          'ok': false,
          'message': '이 허브는 텔레그램 연결 테스트를 지원하지 않습니다.',
        };
      }
      rethrow;
    }
  }

  /// Runs a one-shot HubBot brain connectivity check (`POST /hubbot/test`).
  ///
  /// [override] lets the settings sheet probe the *unsaved* form values
  /// (`provider`, `base_url`, `model`, `api_key` / `oauth_token`) instead of the
  /// persisted config, matching the broker's `overrideConfig` support.
  ///
  /// Always sends a JSON object body (`{}` when [override] is null) so older
  /// hubs behind `cloudflared` never receive a bodyless/chunked POST that
  /// crashes `req.json()`. The 25s timeout exceeds the broker's 20s LLM probe
  /// so the structured error result always arrives before the client aborts.
  Future<HubBotTestResult> testHubBotConnection({
    Map<String, dynamic>? override,
  }) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/test',
      body: override ?? const <String, dynamic>{},
      timeout: const Duration(seconds: 25),
    );
    return HubBotTestResult.fromJson(data);
  }

  /// Runs a one-shot decision-model probe (`POST /hubbot/decision/test`).
  ///
  /// [override] forwards the unsaved settings-sheet values
  /// (`decision_provider`, `decision_model`, `decision_base_url`,
  /// `decision_api_key`, `decision_confidence_threshold`). Always sends a JSON
  /// object body (`{}` when [override] is null) so older hubs behind
  /// `cloudflared` never receive a bodyless/chunked POST.
  Future<HubBotDecisionTestResult> testHubBotDecision({
    Map<String, dynamic>? override,
  }) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/decision/test',
      body: override ?? const <String, dynamic>{},
      timeout: const Duration(seconds: 20),
    );
    return HubBotDecisionTestResult.fromJson(data);
  }

  /// Probes a local System-1 decision runtime
  /// (`GET /hubbot/decision/local-status?provider=...`).
  ///
  /// [provider] is `local-ollama` (Ollama `/v1/systemone`) or `local-ollaya`
  /// (Ollaya `/v1/systemone`); the default keeps zero-argument callers working.
  /// Older hubs without the route return an unavailable status so the local
  /// model card hides instead of surfacing a SnackBar.
  Future<HubBotLocalDecisionStatus> fetchHubBotLocalDecisionStatus({
    String provider = 'local-ollama',
  }) async {
    final target = provider.trim().isEmpty ? 'local-ollama' : provider.trim();
    try {
      final data = await _requestHubBot(
        'GET',
        '/hubbot/decision/local-status',
        query: {'provider': target},
        timeout: const Duration(seconds: 20),
      );
      return HubBotLocalDecisionStatus.fromJson(data);
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) {
        return HubBotLocalDecisionStatus.unavailable(provider: target);
      }
      rethrow;
    }
  }

  /// Pulls an allowlisted local decision model
  /// (`POST /hubbot/decision/local-install`).
  ///
  /// The broker fails closed unless `confirmed: true` is sent, so the caller must
  /// get explicit user approval first. The provider routes the request to the
  /// matching frozen allowlist (Ollaya vs Ollama).
  Future<HubBotLocalDecisionStatus> installHubBotLocalDecisionModel(
    String model, {
    required bool confirmed,
    String provider = 'local-ollama',
  }) async {
    final target = provider.trim().isEmpty ? 'local-ollama' : provider.trim();
    final data = await _requestHubBot(
      'POST',
      '/hubbot/decision/local-install',
      body: {'provider': target, 'model': model.trim(), 'confirmed': confirmed},
      timeout: const Duration(seconds: 30),
    );
    return HubBotLocalDecisionStatus.fromJson(data);
  }

  /// Starts a dual-auth flow for [provider] (`POST /hubbot/auth/start`).
  Future<HubBotAuthFlow> startHubBotAuth(String provider) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/auth/start',
      body: {'provider': provider.trim()},
    );
    return HubBotAuthFlow.fromJson(data);
  }

  /// Polls an in-flight auth flow (`GET /hubbot/auth/status`).
  Future<HubBotAuthFlow> fetchHubBotAuthStatus({String? flowId}) async {
    final data = await _requestHubBot(
      'GET',
      '/hubbot/auth/status',
      query: flowId != null && flowId.trim().isNotEmpty
          ? {'flow_id': flowId.trim()}
          : null,
    );
    return HubBotAuthFlow.fromJson(data);
  }

  /// Submits a pasted authorization code (`POST /hubbot/auth/submit-code`).
  Future<HubBotAuthFlow> submitHubBotAuthCode(
    String flowId,
    String code,
  ) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/auth/submit-code',
      body: {'flow_id': flowId.trim(), 'code': code.trim()},
    );
    return HubBotAuthFlow.fromJson(data);
  }

  /// Cancels an in-flight auth flow (`POST /hubbot/auth/cancel`).
  Future<HubBotAuthFlow> cancelHubBotAuth(String flowId) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/auth/cancel',
      body: {'flow_id': flowId.trim()},
    );
    return HubBotAuthFlow.fromJson(data);
  }

  /// Signs the provider CLI/account out (`POST /hubbot/auth/signout`).
  Future<HubBotAuthFlow> signOutHubBotAuth(String provider) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/auth/signout',
      body: {'provider': provider.trim()},
    );
    return HubBotAuthFlow.fromJson(data);
  }

  /// Seeds the HubBot welcome onboarding choices (`POST /hubbot/welcome`).
  Future<Map<String, dynamic>> triggerHubBotWelcome() async {
    return _requestHubBot('POST', '/hubbot/welcome');
  }

  Map<String, dynamic> _firstMapPayload(
    Map<String, dynamic> data,
    List<String> keys,
  ) {
    for (final key in keys) {
      final raw = data[key];
      if (raw is Map) return Map<String, dynamic>.from(raw);
    }
    return data;
  }

  /// Proactive watchdog briefing (`GET /hubbot/briefing`).
  ///
  /// Older hubs that do not implement the route fail closed into an empty
  /// briefing so no mobile surface breaks.
  Future<HubBotBriefing> fetchHubBotBriefing() async {
    try {
      final data = await _requestHubBot('GET', '/hubbot/briefing');
      return HubBotBriefing.fromJson(
        _firstMapPayload(data, const ['briefing']),
      );
    } on HubApiException catch (e) {
      if (e.statusCode == 404 || e.statusCode == 405) {
        return const HubBotBriefing.empty();
      }
      rethrow;
    }
  }

  /// Runs the proactive watchdog scan (`POST /hubbot/watchdog/scan`).
  Future<HubBotBriefing> triggerHubBotWatchdogScan({
    bool postToChat = true,
    bool force = true,
  }) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/watchdog/scan',
      body: {'post_to_chat': postToChat, 'force': force},
    );
    return HubBotBriefing.fromJson(_firstMapPayload(data, const ['briefing']));
  }

  /// Lists shared decision-memory rules (`GET /hubbot/memories`).
  Future<List<HubBotMemory>> fetchHubBotMemories() async {
    try {
      final data = await _requestHubBot('GET', '/hubbot/memories');
      return HubBotMemory.parseAll(
        data['memories'] ?? data['items'] ?? data['rules'],
      );
    } on HubApiException catch (e) {
      if (e.statusCode == 404 || e.statusCode == 405) {
        return const <HubBotMemory>[];
      }
      rethrow;
    }
  }

  /// Creates a shared decision-memory rule (`POST /hubbot/memories`).
  Future<HubBotMemory> createHubBotMemory({
    required String title,
    required String content,
    String scope = '',
  }) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/memories',
      body: {
        'title': title.trim(),
        'content': content.trim(),
        if (scope.trim().isNotEmpty) 'scope': scope.trim(),
      },
    );
    return HubBotMemory.fromJson(
      _firstMapPayload(data, const ['memory', 'rule', 'item']),
    );
  }

  /// Updates one shared rule (`PATCH /hubbot/memories/:id`).
  Future<HubBotMemory> updateHubBotMemory(
    int id, {
    String? title,
    String? content,
    bool? active,
    String? scope,
  }) async {
    final data = await _requestHubBot(
      'PATCH',
      '/hubbot/memories/$id',
      body: {
        if (title != null) 'title': title.trim(),
        if (content != null) 'content': content.trim(),
        if (scope != null && scope.trim().isNotEmpty) 'scope': scope.trim(),
        'active': ?active,
      },
    );
    return HubBotMemory.fromJson(
      _firstMapPayload(data, const ['memory', 'rule', 'item']),
    );
  }

  /// Deletes one shared rule (`DELETE /hubbot/memories/:id`).
  Future<void> deleteHubBotMemory(int id) async {
    await _requestHubBot('DELETE', '/hubbot/memories/$id');
  }

  /// Seeds the hub's public portable default operating guidelines into shared
  /// decision memory (`POST /hubbot/memories/seed-defaults`).
  ///
  /// Returns `null` on hubs that predate the route (404/405/501) so callers
  /// can degrade quietly without a SnackBar.
  Future<HubBotSeedGuidelinesResult?> seedHubBotDefaultGuidelines() async {
    try {
      final data = await _requestHubBot(
        'POST',
        '/hubbot/memories/seed-defaults',
        body: const <String, dynamic>{},
      );
      return HubBotSeedGuidelinesResult.fromJson(data);
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return null;
      rethrow;
    }
  }

  /// Fetches hidden completed task-room preferences (`GET /rooms/hidden`).
  ///
  /// Older hubs that predate the route (404/405/501) return `null` so callers
  /// keep their local [SharedPreferences] cache without a SnackBar.
  Future<HiddenTaskRoomPrefs?> fetchHiddenTaskRooms() async {
    try {
      final data = await _requestHubBot('GET', '/rooms/hidden');
      return HiddenTaskRoomPrefs.fromJson(data);
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return null;
      rethrow;
    }
  }

  /// Saves hidden completed task-room preferences (`PUT /rooms/hidden`).
  ///
  /// Only the supplied fields are sent. Older hubs (404/405/501) return
  /// `null` so local state remains the source of truth.
  Future<HiddenTaskRoomPrefs?> saveHiddenTaskRooms({
    Set<String>? hiddenRoomIds,
    bool? autoHideCompleted,
  }) async {
    final sortedIds = switch (hiddenRoomIds) {
      null => null,
      final ids => ids.toList()..sort(),
    };
    final body = <String, dynamic>{
      'hidden_room_ids': ?sortedIds,
      'auto_hide_completed': ?autoHideCompleted,
    };
    try {
      final data = await _requestHubBot('PUT', '/rooms/hidden', body: body);
      return HiddenTaskRoomPrefs.fromJson(data);
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return null;
      rethrow;
    }
  }

  /// Bulk-hides every completed task room (`POST /rooms/hide-completed`).
  ///
  /// Older hubs (404/405/501) return `null` so callers degrade silently.
  Future<HiddenTaskRoomPrefs?> hideAllCompletedTaskRooms() async {
    try {
      final data = await _requestHubBot(
        'POST',
        '/rooms/hide-completed',
        body: const <String, dynamic>{},
      );
      return HiddenTaskRoomPrefs.fromJson(data);
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return null;
      rethrow;
    }
  }

  /// Lists HubBot missions (`GET /hubbot/missions`).
  Future<List<HubBotMission>> fetchHubBotMissions() async {
    try {
      final data = await _requestHubBot('GET', '/hubbot/missions');
      return HubBotMission.parseAll(
        data['missions'] ?? data['items'] ?? data['plans'],
      );
    } on HubApiException catch (e) {
      if (e.statusCode == 404 || e.statusCode == 405) {
        return const <HubBotMission>[];
      }
      rethrow;
    }
  }

  /// Plans one mission from a natural-language goal
  /// (`POST /hubbot/missions`).
  Future<HubBotMission> createHubBotMission(String goal) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/missions',
      body: {'goal': goal.trim()},
    );
    return HubBotMission.fromJson(
      _firstMapPayload(data, const ['mission', 'plan', 'item']),
    );
  }

  /// Launches a planned mission (`POST /hubbot/missions/:id/launch`).
  Future<HubBotMission> launchHubBotMission(int id) async {
    final data = await _requestHubBot('POST', '/hubbot/missions/$id/launch');
    return HubBotMission.fromJson(
      _firstMapPayload(data, const ['mission', 'plan', 'item']),
    );
  }

  /// Cancels a mission (`POST /hubbot/missions/:id/cancel`).
  Future<HubBotMission> cancelHubBotMission(int id) async {
    final data = await _requestHubBot('POST', '/hubbot/missions/$id/cancel');
    return HubBotMission.fromJson(
      _firstMapPayload(data, const ['mission', 'plan', 'item']),
    );
  }

  /// Lists HubBot routines (`GET /hubbot/routines`).
  ///
  /// Older hubs without the route return an empty list, so the 4th ops tab
  /// degrades to its empty state instead of surfacing a SnackBar.
  Future<List<HubBotRoutine>> fetchHubBotRoutines() async {
    try {
      final data = await _requestHubBot('GET', '/hubbot/routines');
      return HubBotRoutine.parseAll(data['routines'] ?? data['items']);
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return const <HubBotRoutine>[];
      rethrow;
    }
  }

  /// Creates a scheduled routine (`POST /hubbot/routines`).
  Future<HubBotRoutine> createHubBotRoutine(
    Map<String, dynamic> payload,
  ) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/routines',
      body: payload,
    );
    return HubBotRoutine.fromJson(
      _firstMapPayload(data, const ['routine', 'item']),
    );
  }

  /// Applies a partial routine patch (`PATCH /hubbot/routines/:id`).
  ///
  /// Used for pause/resume (`{'enabled': false}`) and for editing the schedule,
  /// prompt, notify policy or bot-outreach pre-approval.
  Future<HubBotRoutine> updateHubBotRoutine(
    int id,
    Map<String, dynamic> patch,
  ) async {
    final data = await _requestHubBot(
      'PATCH',
      '/hubbot/routines/$id',
      body: patch,
    );
    return HubBotRoutine.fromJson(
      _firstMapPayload(data, const ['routine', 'item']),
    );
  }

  /// Deletes a routine (`DELETE /hubbot/routines/:id`).
  Future<void> deleteHubBotRoutine(int id) async {
    await _requestHubBot('DELETE', '/hubbot/routines/$id');
  }

  /// Runs one routine immediately (`POST /hubbot/routines/:id/run`).
  ///
  /// Always sends an explicit `{}` JSON body: the broker accepts an optional
  /// body, but a bodyless/chunked POST crashes `req.json()` behind
  /// `cloudflared`, so the empty object keeps the manual trigger reliable. The
  /// 30s timeout covers a full autonomous routine turn.
  Future<HubBotRoutine> runHubBotRoutineNow(int id) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/routines/$id/run',
      body: const <String, dynamic>{},
      timeout: const Duration(seconds: 30),
    );
    return HubBotRoutine.fromJson(
      _firstMapPayload(data, const ['routine', 'item']),
    );
  }

  /// `true` when an optional HubBot route is simply absent on an older hub.
  ///
  /// [HubApiClient._requestHubBot] rethrows after its `/api` fallback, so every
  /// optional read below swallows 404/405/501 instead of surfacing a SnackBar.
  static bool _isMissingRoute(HubApiException e) =>
      e.statusCode == 404 || e.statusCode == 405 || e.statusCode == 501;

  /// Probes the active HubBot runtime (`GET /hubbot/runtime`).
  ///
  /// Older hubs without the route degrade quietly to `null`.
  Future<HubBotRuntimeStatus?> fetchHubBotRuntime() async {
    try {
      final data = await _requestHubBot('GET', '/hubbot/runtime');
      return HubBotRuntimeStatus.fromJson(data);
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return null;
      rethrow;
    }
  }

  /// Lists durable HubBot background jobs (`GET /hubbot/jobs`).
  ///
  /// Older hubs without the route degrade cleanly to an empty list and `'bun'`
  /// runtime. With [cards] the hub returns the rows behind the chat job cards.
  Future<HubBotJobsResult> fetchHubBotJobs({
    String? status,
    int limit = 50,
    bool cards = false,
  }) async {
    final cleanStatus = status?.trim();
    final query = <String, String>{
      'limit': '${limit.clamp(1, 500)}',
      if (cleanStatus != null && cleanStatus.isNotEmpty) 'status': cleanStatus,
      if (cards) 'view': 'card',
    };
    try {
      final data = await _requestHubBot('GET', '/hubbot/jobs', query: query);
      return HubBotJobsResult.fromJson(data);
    } on HubApiException catch (e) {
      if (!_isMissingRoute(e)) rethrow;
      return const HubBotJobsResult();
    }
  }

  /// Sends a mid-flight steering note (`POST /hubbot/jobs/:id/message`).
  /// [acceptDirection] says the part flagged as off the request is fine.
  Future<HubBotJob> messageHubBotJob(
    int jobId,
    String message, {
    bool acceptDirection = false,
  }) async {
    final data = await _requestHubBot(
      'POST',
      '/hubbot/jobs/$jobId/message',
      body: <String, dynamic>{
        'message': message.trim(),
        if (acceptDirection) 'accept_direction': true,
      },
    );
    return HubBotJob.fromJson(_firstMapPayload(data, const ['job', 'item']));
  }

  /// Cancels an active background job (`POST /hubbot/jobs/:id/cancel`).
  ///
  /// Always sends an explicit JSON map body (`{'reason': ...}` or `{}`): a
  /// bodyless/chunked POST fails `req.json()` behind `cloudflared`.
  Future<HubBotJob> cancelHubBotJob(int jobId, {String? reason}) async {
    final cleanReason = reason?.trim() ?? '';
    final data = await _requestHubBot(
      'POST',
      '/hubbot/jobs/$jobId/cancel',
      body: <String, dynamic>{if (cleanReason.isNotEmpty) 'reason': cleanReason},
    );
    return HubBotJob.fromJson(_firstMapPayload(data, const ['job', 'item']));
  }

  /// Lists the built-in 5-skill operating pack (`GET /hubbot/skills`).
  ///
  /// Older hubs without the route return an empty list so the settings sheet
  /// simply hides the section.
  Future<List<HubBotSkill>> fetchHubBotSkills() async {
    try {
      final data = await _requestHubBot('GET', '/hubbot/skills');
      return HubBotSkill.parseAll(
        data['skills'] ?? data['items'],
        enabledSkills: _stringListOrNull(data['enabled_skills']),
      );
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return const <HubBotSkill>[];
      rethrow;
    }
  }

  /// Enables/disables built-in skills (`PUT /hubbot/skills`).
  ///
  /// Returns the refreshed skill list; an older hub that lacks the route
  /// degrades to an empty list instead of throwing.
  Future<List<HubBotSkill>> updateHubBotSkills(
    List<String> enabledSkills,
  ) async {
    final clean = <String>[
      for (final id in enabledSkills)
        if (id.trim().isNotEmpty) id.trim(),
    ];
    try {
      final data = await _requestHubBot(
        'PUT',
        '/hubbot/skills',
        body: {'enabled_skills': clean},
      );
      return HubBotSkill.parseAll(
        data['skills'] ?? data['items'],
        enabledSkills: _stringListOrNull(data['enabled_skills']) ?? clean,
      );
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return const <HubBotSkill>[];
      rethrow;
    }
  }

  /// Runs a Dreaming consolidation (`POST /hubbot/dream`).
  ///
  /// `dry_run` is always sent explicitly: the broker treats a missing flag as
  /// a dry run, so a real consolidation needs `dry_run: false`.
  Future<HubBotDreamResult?> runHubBotDream({bool dryRun = false}) async {
    try {
      final data = await _requestHubBot(
        'POST',
        '/hubbot/dream',
        body: {'dry_run': dryRun},
        timeout: const Duration(seconds: 45),
      );
      return HubBotDreamResult.fromJson(
        _firstMapPayload(data, const ['dream', 'result']),
      );
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return null;
      rethrow;
    }
  }

  /// Lists RRSI self-improvement proposals (`GET /hubbot/evolutions`).
  Future<List<HubBotEvolution>> fetchHubBotEvolutions({int limit = 30}) async {
    try {
      final data = await _requestHubBot(
        'GET',
        '/hubbot/evolutions',
        query: {'limit': '$limit'},
      );
      return HubBotEvolution.parseAll(data['evolutions'] ?? data['items']);
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return const <HubBotEvolution>[];
      rethrow;
    }
  }

  /// Accepts/rejects/prunes one proposal (`POST /hubbot/evolutions/:id/decide`).
  Future<HubBotEvolution?> decideHubBotEvolution(
    int id,
    String decision, {
    String? note,
  }) async {
    final cleanDecision = decision.trim().toLowerCase();
    try {
      final data = await _requestHubBot(
        'POST',
        '/hubbot/evolutions/$id/decide',
        body: {
          'decision': cleanDecision,
          if (note != null && note.trim().isNotEmpty) 'note': note.trim(),
        },
      );
      final map = _firstMapPayload(data, const ['evolution', 'item']);
      if (map.isEmpty) return null;
      return HubBotEvolution.fromJson(map);
    } on HubApiException catch (e) {
      if (_isMissingRoute(e)) return null;
      rethrow;
    }
  }

  static List<String>? _stringListOrNull(dynamic raw) {
    if (raw is List) {
      final out = <String>[
        for (final item in raw)
          if (item != null && item.toString().trim().isNotEmpty)
            item.toString().trim(),
      ];
      return out;
    }
    return null;
  }

  Map<String, dynamic> _decodeJsonBody(Uint8List bytes) {
    final text = utf8.decode(bytes, allowMalformed: true);
    if (text.trim().isEmpty) return const {};
    final raw = jsonDecode(text);
    return raw is Map<String, dynamic> ? raw : const {};
  }

  Future<MessagePage> fetchRoomMessages(
    String roomId, {
    int limit = 50,
    int? beforeId,
  }) async {
    final query = <String, String>{
      'limit': '$limit',
      if (roomId != 'all' && roomId != 'history') 'room_id': roomId,
      if (beforeId != null) 'before_id': '$beforeId',
    };
    final data = await _requestJson('GET', '/api/messages', query: query);
    final msgs = (data['messages'] as List? ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(ChatMessage.fromJson)
        .toList();
    return MessagePage(
      messages: msgs,
      hasMore: data['has_more'] == true,
      nextBeforeId: (data['next_before_id'] as num?)?.toInt(),
    );
  }

  Future<MessageAttachment> uploadAttachment({
    required List<int> bytes,
    required String filename,
    String? fromId,
  }) async {
    final req = http.MultipartRequest('POST', _uri('/attachments'));
    req.headers.addAll(_headers());
    if (fromId != null && fromId.isNotEmpty) {
      req.fields['from_id'] = fromId;
    }
    req.files.add(
      http.MultipartFile.fromBytes(
        'file',
        bytes,
        filename: filename,
        contentType: _mediaTypeForFilename(filename),
      ),
    );

    final streamed = await _client
        .send(req)
        .timeout(const Duration(minutes: 2));
    final resp = await http.Response.fromStream(streamed);
    Map<String, dynamic> decoded = const {};
    try {
      decoded = _decodeJsonBody(resp.bodyBytes);
    } catch (_) {}
    if (resp.statusCode == 201) {
      return MessageAttachment.fromJson(decoded);
    }
    final err =
        (decoded['message'] ??
                decoded['error'] ??
                resp.reasonPhrase ??
                'Attachment upload failed')
            .toString();
    throw HubApiException(err, statusCode: resp.statusCode);
  }

  Future<void> sendMessage({
    String? fromId,
    String? toId,
    List<String>? toIds,
    required String text,
    String? roomId,
    int? replyToId,
    bool createTask = false,
    List<String>? attachments,
  }) async {
    final body = <String, dynamic>{
      'text': text,
      if (fromId != null && fromId.isNotEmpty) 'from_id': fromId,
      if (toIds != null && toIds.isNotEmpty)
        'to_ids': toIds
      else if (toId != null && toId.isNotEmpty)
        'to_id': toId,
      if (roomId != null && roomId.isNotEmpty) 'room_id': roomId,
      'reply_to_id': ?replyToId,
      if (createTask) 'create_task': true,
      if (attachments != null && attachments.isNotEmpty)
        'attachments': attachments,
    };
    await _requestJson('POST', '/api/messages', body: body);
  }

  /// Marks incoming messages as read/delivered on the hub (`POST /api/messages/read`).
  ///
  /// Matches the web dashboard's `markIncomingRead` so read state stays synced
  /// across mobile, web dashboard, and bots. Silently ignores errors when
  /// talking to older hubs that do not expose this endpoint.
  Future<void> markMessagesRead(List<int> ids) async {
    final valid = ids.where((id) => id > 0).toSet().toList();
    if (valid.isEmpty) return;
    for (var i = 0; i < valid.length; i += 100) {
      final chunk = valid.sublist(
        i,
        i + 100 > valid.length ? valid.length : i + 100,
      );
      await _requestJson('POST', '/api/messages/read', body: {'ids': chunk});
    }
  }

  /// Permanently clears unanswered bot-reply tracking on the hub
  /// (`POST /messages/clear-unanswered`, falling back to
  /// `POST /api/messages/clear-unanswered` on 404/405 for compatibility).
  ///
  /// Returns the number of cleared message rows reported by the server.
  Future<int> clearUnanswered({
    List<int>? ids,
    String? peerId,
    String? roomId,
    bool all = false,
  }) async {
    final validIds = ids == null
        ? const <int>[]
        : ids.where((id) => id > 0).toSet().toList();
    final cleanPeerId = peerId?.trim() ?? '';
    final cleanRoomId = roomId?.trim() ?? '';
    final body = <String, dynamic>{
      if (validIds.isNotEmpty) 'ids': validIds,
      if (cleanPeerId.isNotEmpty) 'peer_id': cleanPeerId,
      if (cleanRoomId.isNotEmpty) 'room_id': cleanRoomId,
      if (all) 'all': true,
    };
    if (body.isEmpty) return 0;

    try {
      final data = await _requestJson(
        'POST',
        '/messages/clear-unanswered',
        body: body,
      );
      return (data['cleared'] as num?)?.toInt() ?? 0;
    } on HubApiException catch (e) {
      if ((e.statusCode == 404 || e.statusCode == 405) && !e.isAuthGate) {
        final data = await _requestJson(
          'POST',
          '/api/messages/clear-unanswered',
          body: body,
        );
        return (data['cleared'] as num?)?.toInt() ?? 0;
      }
      rethrow;
    }
  }

  /// Cancels an undelivered queued message (`DELETE /api/messages/<id>`),
  /// distinguishing the hub's outcomes so callers can reconcile local state:
  /// 2xx -> [CancelPendingResult.cancelled], 409 (`already_delivered`) ->
  /// [CancelPendingResult.alreadyDelivered], 404 (`not_found`) ->
  /// [CancelPendingResult.notFound]. Other errors are rethrown.
  Future<CancelPendingResult> cancelPendingMessageDetailed(
    int messageId,
  ) async {
    try {
      await _requestJson('DELETE', '/api/messages/$messageId');
      return CancelPendingResult.cancelled;
    } on HubApiException catch (e) {
      if (e.statusCode == 409) return CancelPendingResult.alreadyDelivered;
      if (e.statusCode == 404) return CancelPendingResult.notFound;
      rethrow;
    }
  }

  /// Backward-compatible boolean wrapper around
  /// [cancelPendingMessageDetailed]: `true` only on a successful cancel.
  Future<bool> cancelPendingMessage(int messageId) async =>
      (await cancelPendingMessageDetailed(messageId)) ==
      CancelPendingResult.cancelled;

  /// Queries whether LiveKit Inference Deepgram Nova-3 STT is configured on
  /// this hub (`GET /api/voice/config`). Tolerates older hubs cleanly.
  Future<VoiceSttConfig> fetchVoiceConfig() async {
    try {
      final data = await _requestJson(
        'GET',
        '/api/voice/config',
        timeout: const Duration(seconds: 6),
      );
      return VoiceSttConfig.fromJson(data);
    } catch (_) {
      return const VoiceSttConfig();
    }
  }

  Future<VoiceSttConfig> saveVoiceConfig({
    String provider = '',
    String directApiKey = '',
    String directModel = '',
    String ttsProvider = '',
    String ttsApiKey = '',
    String ttsModel = '',
    String ttsVoice = '',
    String url = '',
    String apiKey = '',
    String apiSecret = '',
    String model = 'deepgram/nova-3',
    String language = 'ko',
  }) async {
    final data = await _requestJson(
      'PUT',
      '/api/voice/config',
      body: {
        if (provider.trim().isNotEmpty) 'provider': provider.trim(),
        if (directApiKey.trim().isNotEmpty)
          'direct_api_key': directApiKey.trim(),
        if (directModel.trim().isNotEmpty) 'direct_model': directModel.trim(),
        if (ttsProvider.trim().isNotEmpty) 'tts_provider': ttsProvider.trim(),
        if (ttsApiKey.trim().isNotEmpty) 'tts_api_key': ttsApiKey.trim(),
        if (ttsModel.trim().isNotEmpty) 'tts_model': ttsModel.trim(),
        if (ttsVoice.trim().isNotEmpty) 'tts_voice': ttsVoice.trim(),
        if (url.trim().isNotEmpty) 'url': url.trim(),
        if (apiKey.trim().isNotEmpty) 'api_key': apiKey.trim(),
        if (apiSecret.trim().isNotEmpty) 'api_secret': apiSecret.trim(),
        if (model.trim().isNotEmpty) 'model': model.trim(),
        if (language.trim().isNotEmpty) 'language': language.trim(),
      },
      timeout: const Duration(seconds: 10),
    );
    return VoiceSttConfig.fromJson(data);
  }

  Future<VoiceSttConfig> clearVoiceConfig() async {
    final data = await _requestJson(
      'DELETE',
      '/api/voice/config',
      timeout: const Duration(seconds: 10),
    );
    return VoiceSttConfig.fromJson(data);
  }

  /// Fetches the 010 telephony bridge configuration.
  ///
  /// Fail-open: hubs older than the telephony settings API return 404, and
  /// those hubs must never break mobile connect/refresh. Transport or parse
  /// failures likewise produce the empty/disabled configuration.
  Future<TelephonyConfig> fetchTelephonyConfig() async {
    try {
      final data = await _requestJson(
        'GET',
        '/api/telephony/config',
        timeout: const Duration(seconds: 6),
      );
      return TelephonyConfig.fromJson(data);
    } catch (_) {
      return const TelephonyConfig.empty();
    }
  }

  Future<TelephonyConfig> saveTelephonyConfig({
    bool? enabled,
    String? defaultPeerId,
    int? maxPerHour,
    List<String>? allowedNumbers,
    bool rotateSecret = false,
  }) async {
    final data = await _requestJson(
      'PUT',
      '/api/telephony/config',
      body: {
        'enabled': ?enabled,
        'default_peer_id': ?defaultPeerId?.trim(),
        'max_per_hour': ?maxPerHour,
        'allowed_numbers': ?allowedNumbers,
        if (rotateSecret) 'rotate_secret': true,
      },
      timeout: const Duration(seconds: 10),
    );
    return TelephonyConfig.fromJson(data);
  }

  Future<TelephonyConfig> clearTelephonyConfig() async {
    final data = await _requestJson(
      'DELETE',
      '/api/telephony/config',
      timeout: const Duration(seconds: 10),
    );
    return TelephonyConfig.fromJson(data);
  }

  /// Reveals the telephony webhook secret. The empty JSON object is required
  /// so `_requestJson` always sends `Content-Type: application/json` (some
  /// hubs reject bodyless POSTs with 415).
  Future<String> revealTelephonySecret() async {
    final data = await _requestJson(
      'POST',
      '/api/telephony/config/reveal',
      body: const <String, dynamic>{},
      timeout: const Duration(seconds: 10),
    );
    return (data['webhook_secret'] ?? '').toString();
  }

  /// Sends a live telephony test alert. As with [revealTelephonySecret], the
  /// explicit empty object guarantees a JSON content type and a `{}` body.
  Future<Map<String, dynamic>> sendTelephonyTestAlert() async {
    return _requestJson(
      'POST',
      '/api/telephony/test',
      body: const <String, dynamic>{},
      timeout: const Duration(seconds: 12),
    );
  }

  /// Tests STT provider authentication (Direct Deepgram/OpenAI/Groq or LiveKit
  /// + worker) via `POST /api/voice/test`. Any non-empty fields override saved
  /// values so users can test credentials before saving.
  Future<VoiceTestResult> testVoiceConfig({
    String provider = '',
    String directApiKey = '',
    String directModel = '',
    String url = '',
    String apiKey = '',
    String apiSecret = '',
    String model = '',
    String language = '',
  }) async {
    final data = await _requestJson(
      'POST',
      '/api/voice/test',
      body: {
        if (provider.trim().isNotEmpty) 'provider': provider.trim(),
        if (directApiKey.trim().isNotEmpty)
          'direct_api_key': directApiKey.trim(),
        if (directModel.trim().isNotEmpty) 'direct_model': directModel.trim(),
        if (url.trim().isNotEmpty) 'url': url.trim(),
        if (apiKey.trim().isNotEmpty) 'api_key': apiKey.trim(),
        if (apiSecret.trim().isNotEmpty) 'api_secret': apiSecret.trim(),
        if (model.trim().isNotEmpty) 'model': model.trim(),
        if (language.trim().isNotEmpty) 'language': language.trim(),
      },
      timeout: const Duration(seconds: 12),
    );
    return VoiceTestResult.fromJson(data);
  }

  /// Tests Cloud TTS provider authentication (OpenAI / ElevenLabs / Google /
  /// Deepgram Aura) via `POST /api/voice/tts/test`.
  Future<VoiceTestResult> testTtsConfig({
    String ttsProvider = '',
    String ttsApiKey = '',
    String ttsModel = '',
    String ttsVoice = '',
    String sttProvider = '',
    String directApiKey = '',
  }) async {
    final data = await _requestJson(
      'POST',
      '/api/voice/tts/test',
      body: {
        if (ttsProvider.trim().isNotEmpty) 'tts_provider': ttsProvider.trim(),
        if (ttsApiKey.trim().isNotEmpty) 'tts_api_key': ttsApiKey.trim(),
        if (ttsModel.trim().isNotEmpty) 'tts_model': ttsModel.trim(),
        if (ttsVoice.trim().isNotEmpty) 'tts_voice': ttsVoice.trim(),
        if (sttProvider.trim().isNotEmpty) 'provider': sttProvider.trim(),
        if (directApiKey.trim().isNotEmpty)
          'direct_api_key': directApiKey.trim(),
      },
      timeout: const Duration(seconds: 12),
    );
    return VoiceTestResult.fromJson(data);
  }

  /// Synthesizes MP3 audio bytes via the hub's Cloud TTS proxy
  /// (`POST /api/voice/tts`).
  Future<Uint8List> synthesizeSpeechBytes(
    String text, {
    String language = 'ko-KR',
    String? peerId,
    String? voice,
  }) async {
    final payload = <String, dynamic>{
      'text': text,
      'language': language,
      'stream': true,
      if (peerId != null && peerId.trim().isNotEmpty) 'peer_id': peerId.trim(),
      if (voice != null && voice.trim().isNotEmpty) 'voice': voice.trim(),
    };
    final streamed = await _sendPreservingAuthRedirects(
      (target) {
        final req = http.Request('POST', target);
        req.headers.addAll(_headers(jsonBody: true));
        req.body = jsonEncode(payload);
        return req;
      },
      _uri('/api/voice/tts'),
      timeout: const Duration(seconds: 30),
    );
    final resp = await http.Response.fromStream(streamed);
    if (resp.statusCode >= 400) {
      final raw = utf8.decode(resp.bodyBytes, allowMalformed: true);
      String msg = 'TTS 음성 생성 실패 (HTTP ${resp.statusCode})';
      try {
        final decoded = jsonDecode(raw);
        if (decoded is Map && decoded['message'] != null) {
          msg = decoded['message'].toString();
        }
      } catch (_) {}
      throw HubApiException(msg, statusCode: resp.statusCode);
    }
    return resp.bodyBytes;
  }

  /// Lists available TTS / voice-call presets and custom ElevenLabs voices
  /// (`GET /api/voice/voices`). Tolerates older hubs cleanly.
  Future<VoiceCatalog> fetchVoiceCatalog() async {
    try {
      final data = await _requestJson(
        'GET',
        '/api/voice/voices',
        timeout: const Duration(seconds: 10),
      );
      return VoiceCatalog.fromJson(data);
    } catch (_) {
      return const VoiceCatalog();
    }
  }

  /// Requests a full-duplex LiveKit call token or turn-based fallback session
  /// for a 1:1 bot call (`POST /api/voice/call/token`).
  Future<VoiceCallToken> requestVoiceCallToken(
    String peerId, {
    String? roomId,
    String? language,
  }) async {
    final data = await _requestJson(
      'POST',
      '/api/voice/call/token',
      body: {
        'peer_id': peerId.trim(),
        if (roomId != null && roomId.trim().isNotEmpty)
          'room_id': roomId.trim(),
        if (language != null && language.trim().isNotEmpty)
          'language': language.trim(),
      },
      timeout: const Duration(seconds: 10),
    );
    return VoiceCallToken.fromJson(data);
  }

  /// Sends recorded audio bytes directly to the hub's worker-free STT proxy
  /// (`POST /api/voice/transcribe`) and returns the transcribed text.
  Future<String> transcribeAudioBytes(
    Uint8List bytes, {
    String mimeType = 'audio/mp4',
    String language = 'ko',
  }) async {
    final uri = _uri('/api/voice/transcribe', {
      if (language.trim().isNotEmpty) 'language': language.trim(),
    });
    final streamed = await _sendPreservingAuthRedirects(
      (target) {
        final req = http.Request('POST', target);
        req.headers.addAll(_headers(jsonBody: false));
        req.headers['Content-Type'] = mimeType;
        req.bodyBytes = bytes;
        return req;
      },
      uri,
      timeout: const Duration(seconds: 30),
    );
    final resp = await http.Response.fromStream(streamed);
    final raw = utf8.decode(resp.bodyBytes, allowMalformed: true);
    Map<String, dynamic> data = const {};
    try {
      final decoded = jsonDecode(raw);
      if (decoded is Map<String, dynamic>) data = decoded;
    } catch (_) {}
    if (resp.statusCode >= 400 || data['ok'] != true) {
      throw HubApiException(
        (data['message'] ?? '음성 변환 실패 (HTTP ${resp.statusCode})').toString(),
        statusCode: resp.statusCode,
      );
    }
    return (data['text'] ?? '').toString().trim();
  }

  /// Requests a short-lived LiveKit room JWT for streaming mic audio to the
  /// Deepgram Nova-3 STT worker (`POST /api/voice/token`).
  Future<LiveKitVoiceToken> fetchLiveKitVoiceToken({
    String language = 'ko',
    String? roomId,
  }) async {
    final data = await _requestJson(
      'POST',
      '/api/voice/token',
      body: {
        'language': language,
        if (roomId != null && roomId.isNotEmpty) 'room_id': roomId,
      },
      timeout: const Duration(seconds: 10),
    );
    final tok = LiveKitVoiceToken.fromJson(data);
    if (tok.url.isEmpty || tok.token.isEmpty) {
      throw HubApiException(
        (data['message'] ?? 'LiveKit 음성 토큰을 발급받지 못했습니다.').toString(),
      );
    }
    return tok;
  }

  Future<ChatRoomInfo> createRoom({
    required String name,
    required List<String> members,
    bool botRelay = false,
  }) async {
    final data = await _requestJson(
      'POST',
      '/api/rooms',
      body: {'name': name, 'members': members, 'bot_relay': botRelay},
    );
    return ChatRoomInfo.fromJson(data);
  }

  Future<ChatRoomInfo> updateRoom({
    required String roomId,
    String? name,
    List<String>? members,
    bool? botRelay,
  }) async {
    final body = <String, dynamic>{
      'name': ?name,
      'members': ?members,
      'bot_relay': ?botRelay,
    };
    final data = await _requestJson(
      'PATCH',
      '/api/rooms/${Uri.encodeComponent(roomId)}',
      body: body,
    );
    return ChatRoomInfo.fromJson(data);
  }

  Future<void> deleteRoom(String roomId) async {
    await _requestJson('DELETE', '/api/rooms/${Uri.encodeComponent(roomId)}');
  }

  Future<TaskItem> createTask({
    required String title,
    String description = '',
    String status = 'queued',
    String priority = 'normal',
    List<String> assignees = const [],
    bool dispatch = false,
    String? fromId,
    String? roomId,
    int? sourceMessageId,
  }) async {
    final trimmedRoomId = roomId?.trim();
    final data = await _requestJson(
      'POST',
      '/api/tasks',
      body: {
        'title': title,
        'description': description,
        'status': status,
        'priority': priority,
        'assignees': assignees,
        'dispatch': dispatch,
        if (fromId != null && fromId.isNotEmpty) 'from_id': fromId,
        if (trimmedRoomId != null && trimmedRoomId.isNotEmpty)
          'room_id': trimmedRoomId,
        'source_message_id': ?sourceMessageId,
      },
    );
    final taskJson = (data['task'] is Map<String, dynamic>)
        ? data['task'] as Map<String, dynamic>
        : data;
    return TaskItem.fromJson(taskJson);
  }

  /// Fetches one task directly via `GET /api/tasks/:id` for deep links that
  /// point outside the currently cached snapshot window.
  Future<TaskItem> fetchTask(int taskId) async {
    final data = await _requestJson('GET', '/api/tasks/$taskId');
    final raw = data['task'];
    return TaskItem.fromJson(raw is Map<String, dynamic> ? raw : data);
  }

  Future<TaskItem> updateTask(
    int taskId, {
    String? status,
    String? title,
    String? description,
    String? priority,
    List<String>? assignees,
    String? latestUpdate,
  }) async {
    final body = <String, dynamic>{
      'status': ?status,
      'title': ?title,
      'description': ?description,
      'priority': ?priority,
      'assignees': ?assignees,
      'latest_update': ?latestUpdate,
    };
    final data = await _requestJson('PATCH', '/api/tasks/$taskId', body: body);
    final taskJson = (data['task'] is Map<String, dynamic>)
        ? data['task'] as Map<String, dynamic>
        : data;
    return TaskItem.fromJson(taskJson);
  }

  Future<void> followupTask(
    int taskId, {
    required String text,
    String? fromId,
  }) async {
    await _requestJson(
      'POST',
      '/api/tasks/$taskId/followup',
      body: {
        'text': text,
        if (fromId != null && fromId.isNotEmpty) 'from_id': fromId,
      },
    );
  }

  Future<void> deleteTask(int taskId) async {
    await _requestJson('DELETE', '/api/tasks/$taskId');
  }

  /// Queries `GET /api/schedules` with optional date range and facet filters.
  Future<BotSchedulesResponse> fetchBotSchedules({
    String? from,
    String? to,
    String? botId,
    String? status,
    String? theme,
    String? query,
    int? limit,
  }) async {
    final params = <String, String>{};
    if (from != null && from.trim().isNotEmpty) params['from'] = from.trim();
    if (to != null && to.trim().isNotEmpty) params['to'] = to.trim();
    if (botId != null && botId.trim().isNotEmpty) {
      params['bot_id'] = botId.trim();
    }
    if (status != null &&
        status.trim().isNotEmpty &&
        status.trim().toLowerCase() != 'all') {
      params['status'] = status.trim().toLowerCase();
    }
    if (theme != null && theme.trim().isNotEmpty) {
      params['theme'] = theme.trim();
    }
    if (query != null && query.trim().isNotEmpty) params['q'] = query.trim();
    if (limit != null && limit > 0) params['limit'] = limit.toString();

    final data = await _requestJson(
      'GET',
      '/api/schedules',
      query: params.isEmpty ? null : params,
    );
    return BotSchedulesResponse.fromJson(data);
  }

  /// Creates (or upserts when [id] is provided) a bot schedule via
  /// `POST /api/schedules`.
  Future<BotScheduleItem> createBotSchedule({
    int? id,
    required String botId,
    required String theme,
    required String title,
    required String why,
    required String scheduledAt,
    int durationMin = 60,
    String status = 'pending',
    String details = '',
    String? deferredFrom,
    String deferReason = '',
    int? taskId,
    String? roomId,
    String source = 'human',
    String createdBy = 'human',
    String updatedBy = 'human',
  }) async {
    final trimmedRoomId = roomId?.trim();
    final trimmedDeferredFrom = deferredFrom?.trim();
    final body = <String, dynamic>{
      'id': ?id,
      'bot_id': botId.trim(),
      'theme': theme.trim(),
      'title': title.trim(),
      'why': why.trim(),
      'scheduled_at': scheduledAt.trim(),
      'duration_min': durationMin.clamp(15, 1440),
      'status': normalizeBotScheduleStatus(status),
      if (details.trim().isNotEmpty) 'details': details.trim(),
      if (trimmedDeferredFrom != null && trimmedDeferredFrom.isNotEmpty)
        'deferred_from': trimmedDeferredFrom,
      if (deferReason.trim().isNotEmpty) 'defer_reason': deferReason.trim(),
      'task_id': ?taskId,
      if (trimmedRoomId != null && trimmedRoomId.isNotEmpty)
        'room_id': trimmedRoomId,
      'source': source,
      'created_by': createdBy,
      'updated_by': updatedBy,
    };
    final data = await _requestJson('POST', '/api/schedules', body: body);
    final raw = data['schedule'];
    return BotScheduleItem.fromJson(raw is Map<String, dynamic> ? raw : data);
  }

  /// Fetches one bot schedule directly via `GET /api/schedules/:id` for
  /// deep links outside the currently loaded seven-day window.
  Future<BotScheduleItem> fetchBotSchedule(int scheduleId) async {
    final data = await _requestJson('GET', '/api/schedules/$scheduleId');
    final raw = data['schedule'];
    return BotScheduleItem.fromJson(raw is Map<String, dynamic> ? raw : data);
  }

  /// Updates an existing bot schedule via `PATCH /api/schedules/:id`.
  Future<BotScheduleItem> updateBotSchedule(
    int scheduleId, {
    String? botId,
    String? theme,
    String? title,
    String? why,
    String? details,
    String? scheduledAt,
    int? durationMin,
    String? status,
    String? deferredFrom,
    bool clearDeferredFrom = false,
    String? deferReason,
    int? taskId,
    String? roomId,
    String updatedBy = 'human',
  }) async {
    final body = <String, dynamic>{
      if (botId != null) 'bot_id': botId.trim(),
      if (theme != null) 'theme': theme.trim(),
      if (title != null) 'title': title.trim(),
      if (why != null) 'why': why.trim(),
      'details': ?details,
      if (scheduledAt != null) 'scheduled_at': scheduledAt.trim(),
      if (durationMin != null) 'duration_min': durationMin.clamp(15, 1440),
      if (status != null) 'status': normalizeBotScheduleStatus(status),
      if (clearDeferredFrom)
        'deferred_from': null
      else if (deferredFrom != null)
        'deferred_from': deferredFrom.trim(),
      'defer_reason': ?deferReason,
      'task_id': ?taskId,
      if (roomId != null) 'room_id': roomId.trim(),
      'updated_by': updatedBy,
    };
    final data = await _requestJson(
      'PATCH',
      '/api/schedules/$scheduleId',
      body: body,
    );
    final raw = data['schedule'];
    return BotScheduleItem.fromJson(raw is Map<String, dynamic> ? raw : data);
  }

  /// Deletes a bot schedule via `DELETE /api/schedules/:id`.
  Future<void> deleteBotSchedule(int scheduleId) async {
    await _requestJson('DELETE', '/api/schedules/$scheduleId');
  }

  /// Ensures a dedicated task topic room (`task:<id>`) exists for [taskId]
  /// via `POST /api/tasks/<id>/room`. Returns `null` on 404/405 when talking
  /// to older hubs that do not yet expose this endpoint.
  Future<ChatRoomInfo?> ensureTaskTopicRoom(int taskId) async {
    try {
      final data = await _requestJson(
        'POST',
        '/api/tasks/$taskId/room',
        body: const {},
      );
      final rawRoom = data['room'];
      if (rawRoom is Map<String, dynamic>) {
        return ChatRoomInfo.fromJson(rawRoom);
      }
      if (data['id'] != null && data['id'].toString().trim().isNotEmpty) {
        return ChatRoomInfo.fromJson(data);
      }
      return null;
    } on HubApiException catch (e) {
      if (e.statusCode == 404 || e.statusCode == 405) {
        return null;
      }
      rethrow;
    }
  }

  /// Splits an existing chat room conversation into a new task card and
  /// dedicated topic room (`task:<id>`).
  ///
  /// Posts to the non-`/api` route (`POST /tasks/split-from-room`) first for
  /// Cloudflare Access / reverse-proxy compatibility, and falls back to
  /// `POST /api/tasks/split-from-room` ONLY on HTTP 404 or 405 when NOT
  /// intercepted by an auth gate (401/403/CF-Access HTML).
  Future<TaskSplitResult> splitRoomToTask({
    required String sourceRoomId,
    String? title,
    List<String>? assignees,
    String priority = 'normal',
    String contextMode = 'recent',
    int recentCount = 10,
    int? anchorMessageId,
    List<int>? messageIds,
    bool notifyBots = true,
    bool postSourceNotice = true,
    String? fromId,
  }) async {
    final cleanSource = sourceRoomId.trim();
    final cleanTitle = title?.trim();
    final cleanAssignees = assignees
        ?.map((a) => a.trim())
        .where((a) => a.isNotEmpty)
        .toSet()
        .toList();
    final cleanMessageIds = messageIds?.where((id) => id > 0).toSet().toList();
    final body = <String, dynamic>{
      'source_room_id': cleanSource,
      if (cleanTitle != null && cleanTitle.isNotEmpty) 'title': cleanTitle,
      if (cleanAssignees != null && cleanAssignees.isNotEmpty)
        'assignees': cleanAssignees,
      'priority': priority.trim().isEmpty ? 'normal' : priority.trim(),
      'context_mode': contextMode.trim().isEmpty
          ? 'recent'
          : contextMode.trim(),
      'recent_count': recentCount.clamp(0, 30),
      if (anchorMessageId != null && anchorMessageId > 0)
        'anchor_message_id': anchorMessageId,
      if (cleanMessageIds != null && cleanMessageIds.isNotEmpty)
        'message_ids': cleanMessageIds,
      'notify_bots': notifyBots,
      'post_source_notice': postSourceNotice,
      if (fromId != null && fromId.trim().isNotEmpty) 'from_id': fromId.trim(),
    };

    Map<String, dynamic> data;
    try {
      data = await _requestJson('POST', '/tasks/split-from-room', body: body);
    } on HubApiException catch (e) {
      if ((e.statusCode == 404 || e.statusCode == 405) && !e.isAuthGate) {
        data = await _requestJson(
          'POST',
          '/api/tasks/split-from-room',
          body: body,
        );
      } else {
        rethrow;
      }
    }

    if (data['ok'] == false) {
      final err =
          (data['message'] ?? data['error'] ?? 'Task topic split failed')
              .toString();
      throw HubApiException(err);
    }
    return TaskSplitResult.fromJson(data);
  }

  Future<PeerInfo> createPeer({
    required String alias,
    String role = 'mcp',
    String kind = 'service',
    String summary = '',
    Map<String, dynamic>? serviceConfig,
    String? hostId,
    String? agentId,
  }) async {
    final data = await _requestJson(
      'POST',
      '/api/peers',
      body: {
        'alias': alias,
        'role': role,
        'kind': kind,
        'summary': summary,
        'service_config': ?serviceConfig,
        // Optional host sub-bot binding: registers a discovered host agent as
        // a peer (`dashboard.html` host popover parity). Omitted entirely when
        // null so every legacy caller keeps the exact previous payload.
        'host_id': ?hostId,
        'agent_id': ?agentId,
      },
    );
    return PeerInfo.fromJson(data);
  }

  Future<void> setPeerMuted(String peerId, bool muted) async {
    await _requestJson(
      'PATCH',
      '/api/peers/${Uri.encodeComponent(peerId)}',
      body: {'muted': muted},
    );
  }

  Future<PeerInfo?> setPeerNotifyMuted(String peerId, bool notifyMuted) async {
    final data = await _requestJson(
      'PATCH',
      '/api/peers/${Uri.encodeComponent(peerId)}',
      body: {'notify_muted': notifyMuted},
    );
    final rawPeer = data['peer'] is Map<String, dynamic>
        ? data['peer'] as Map<String, dynamic>
        : (data['id'] != null ? data : null);
    return rawPeer != null ? PeerInfo.fromJson(rawPeer) : null;
  }

  Future<Map<String, dynamic>> wakePeer(String peerId) async {
    return _requestJson(
      'POST',
      '/api/peers/${Uri.encodeComponent(peerId)}/wake',
      body: const {},
    );
  }

  /// Fetches a bot peer's inspector snapshot
  /// (`GET /api/peers/<botId>/inspector`): peer profile, scheduled work,
  /// grouped today/yesterday/earlier work items, pending approvals and
  /// shared states.
  ///
  /// Older hubs without the endpoint answer 404/405/501 — callers fail soft
  /// from cached snapshot data instead of blocking the inspector UI.
  Future<Map<String, dynamic>> fetchBotInspector(String botId) async {
    return _requestJson(
      'GET',
      '/api/peers/${Uri.encodeComponent(botId)}/inspector',
    );
  }

  /// Requests a working/waiting bot peer to stop its current work
  /// (`POST /api/peers/<peer_id>/interrupt`). Returns `true` on 2xx.
  Future<bool> interruptPeer(String peerId, {String? roomId}) async {
    try {
      await _requestJson(
        'POST',
        '/api/peers/${Uri.encodeComponent(peerId)}/interrupt',
        body: {
          if (roomId != null && roomId.trim().isNotEmpty)
            'room_id': roomId.trim(),
          'reason': 'user_stop',
        },
      );
      return true;
    } on HubApiException catch (e) {
      if (e.isAuthGate || e.statusCode == 401 || e.statusCode == 403) {
        rethrow;
      }
      return false;
    }
  }

  Future<PeerInfo> updatePeer(
    String peerId, {
    String? alias,
    String? summary,
    String? role,
    String? voiceId,
    String? voiceLabel,
    String? voiceProvider,
    bool updateVoice = false,
  }) async {
    final body = <String, dynamic>{
      if (alias != null) 'alias': alias.trim(),
      if (summary != null) 'summary': summary.trim(),
      if (role != null && role.trim().isNotEmpty) 'role': role.trim(),
      if (updateVoice || voiceId != null) 'voice_id': (voiceId ?? '').trim(),
      if (updateVoice || voiceLabel != null)
        'voice_label': (voiceLabel ?? '').trim(),
      if (updateVoice || voiceProvider != null)
        'voice_provider': (voiceProvider ?? '').trim(),
    };
    final data = await _requestJson(
      'PATCH',
      '/api/peers/${Uri.encodeComponent(peerId)}',
      body: body,
    );
    return PeerInfo.fromJson(data);
  }

  /// Updates a bot peer's character avatar (`POST /api/peers/<id>/avatar`).
  ///
  /// Passing empty strings resets the corresponding field back to auto-inferred
  /// defaults on the hub.
  Future<Map<String, dynamic>> updatePeerAvatar(
    String peerId, {
    required String character,
    required String shape,
    required String color,
  }) async {
    return _requestJson(
      'POST',
      '/api/peers/${Uri.encodeComponent(peerId)}/avatar',
      body: {
        'character': character.trim().toLowerCase(),
        'shape': shape.trim().toLowerCase(),
        'color': color.trim().toLowerCase(),
      },
    );
  }

  Future<void> deletePeer(String peerId, {bool force = true}) async {
    await _requestJson(
      'DELETE',
      '/api/peers/${Uri.encodeComponent(peerId)}',
      query: force ? {'force': '1'} : null,
    );
  }

  Future<List<DeletedPeerInfo>> fetchDeletedPeers() async {
    final data = await _requestJson('GET', '/api/peers/deleted');
    return (data['deleted_peers'] as List? ?? const [])
        .whereType<Map<String, dynamic>>()
        .map(DeletedPeerInfo.fromJson)
        .toList();
  }

  Future<void> restoreDeletedPeer(String peerId) async {
    await _requestJson(
      'POST',
      '/api/peers/deleted/${Uri.encodeComponent(peerId)}/restore',
      body: {},
    );
  }

  /// Updates the desired persistent CLI daemon bot list for [hostId]
  /// (`POST /api/hosts/<hostId>/cli-bots`).
  Future<Map<String, dynamic>> updateHostCliBots(
    String hostId,
    List<Map<String, dynamic>> bots,
  ) async {
    return _requestJson(
      'POST',
      '/api/hosts/${Uri.encodeComponent(hostId)}/cli-bots',
      body: {'bots': bots},
    );
  }

  /// Opens a persistent Server-Sent Events stream against `/api/stream` with
  /// an explicit [idleTimeout] watchdog.
  ///
  /// The idle timeout is attached to the decoded line stream BEFORE filtering
  /// `: keepalive` comment lines so healthy hubs emitting 20s keepalives stay
  /// connected while half-open silent sockets time out cleanly.
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) {
    final effectiveIdleTimeout = idleTimeout == const Duration(seconds: 45)
        ? sseIdleTimeout
        : idleTimeout;
    late final StreamController<SseEvent> controller;
    StreamSubscription<String>? linesSub;
    Timer? idleTimer;
    var cancelled = false;
    final callerZone = Zone.current;

    void cancelIdleTimer() {
      idleTimer?.cancel();
      idleTimer = null;
    }

    void resetIdleTimer() {
      cancelIdleTimer();
      if (cancelled || controller.isClosed) return;
      idleTimer = Zone.root.createTimer(effectiveIdleTimeout, () {
        callerZone.run(() {
          if (cancelled || controller.isClosed) return;
          controller.addError(
            TimeoutException(
              'SSE stream idle timeout after ${effectiveIdleTimeout.inMilliseconds}ms',
              effectiveIdleTimeout,
            ),
          );
          cancelled = true;
          unawaited(linesSub?.cancel());
          linesSub = null;
          unawaited(controller.close());
        });
      });
    }

    Future<void> start() async {
      try {
        final response = await _sendPreservingAuthRedirects(
          (target) {
            final req = http.Request('GET', target);
            req.headers.addAll(_headers());
            req.headers['Accept'] = 'text/event-stream';
            // Explicitly request gzip. `package:http`'s IOClient keeps
            // dart:io's `HttpClient.autoUncompress = true`, so the chunked SSE
            // body is inflated incrementally instead of being buffered.
            req.headers['Accept-Encoding'] = 'gzip';
            req.headers['Cache-Control'] = 'no-cache';
            if (lastEventId != null && lastEventId.isNotEmpty) {
              req.headers['Last-Event-ID'] = lastEventId;
            }
            return req;
          },
          _uri('/api/stream'),
          timeout: const Duration(seconds: 15),
        );
        if (cancelled || controller.isClosed) {
          unawaited(response.stream.drain<void>().catchError((_) {}));
          return;
        }
        final sseLocation = (response.headers['location'] ?? '').trim();
        if (response.statusCode >= 300 &&
            response.statusCode < 400 &&
            sseLocation.isNotEmpty) {
          await response.stream.drain<void>();
          final lowerLoc = sseLocation.toLowerCase();
          final isCf =
              lowerLoc.contains('cloudflareaccess') ||
              lowerLoc.contains('/cdn-cgi/access');
          final diag = _authDiagnosticTag(
            response.statusCode,
            location: sseLocation,
          );
          throw HubApiException(
            isCf
                ? 'Cloudflare Access 인증이 만료되었거나 필요합니다. [Cloudflare 로그인] 버튼을 눌러 다시 로그인해 주세요. $diag'
                : '외부 로그인 페이지가 실시간 스트림(/api/stream)을 차단했습니다. $diag',
            statusCode: response.statusCode,
            isAuthGate: true,
            authGate: isCf
                ? AuthGateType.cloudflareAccess
                : AuthGateType.customProxy,
          );
        }
        if (response.statusCode >= 400) {
          throw HubApiException(
            response.statusCode == 401
                ? 'SSE 인증 실패 (401)'
                : 'SSE 연결 오류 (${response.statusCode})',
            statusCode: response.statusCode,
            isAuthGate:
                response.statusCode == 401 || response.statusCode == 403,
          );
        }
        final sseContentType = (response.headers['content-type'] ?? '')
            .toLowerCase();
        if (sseContentType.contains('text/html')) {
          final preview = await response.stream
              .transform(const Utf8Decoder(allowMalformed: true))
              .take(3)
              .join();
          final isCf =
              preview.contains('cloudflareaccess') ||
              preview.contains('Cloudflare Access') ||
              preview.contains('cdn-cgi/access');
          final diag = _authDiagnosticTag(response.statusCode);
          throw HubApiException(
            isCf
                ? 'Cloudflare Access 인증이 만료되었거나 필요합니다. [Cloudflare 로그인] 버튼을 눌러 다시 로그인해 주세요. $diag'
                : '외부 로그인 페이지가 실시간 스트림(/api/stream)을 차단했습니다. $diag',
            statusCode: response.statusCode,
            isAuthGate: true,
            authGate: isCf
                ? AuthGateType.cloudflareAccess
                : AuthGateType.customProxy,
          );
        }
        if (cancelled || controller.isClosed) return;

        var currentEvent = 'message';
        final dataLines = <String>[];
        var frameHasId = false;
        var frameId = '';
        final lines = response.stream
            .transform(const Utf8Decoder(allowMalformed: true))
            .transform(const LineSplitter());

        resetIdleTimer();
        linesSub = lines.listen(
          (line) {
            resetIdleTimer();
            if (line.isEmpty) {
              if (dataLines.isNotEmpty) {
                if (!controller.isClosed) {
                  controller.add(
                    SseEvent(
                      event: currentEvent,
                      data: dataLines.join('\n'),
                      id: frameHasId ? frameId : null,
                    ),
                  );
                }
              }
              dataLines.clear();
              currentEvent = 'message';
              frameHasId = false;
              frameId = '';
              return;
            }
            if (line.startsWith(':')) return;
            if (line.startsWith('event:')) {
              currentEvent = line.substring(6).trim();
            } else if (line.startsWith('data:')) {
              final payload = line.substring(5);
              dataLines.add(
                payload.startsWith(' ') ? payload.substring(1) : payload,
              );
            } else if (line.startsWith('id:')) {
              var value = line.substring(3);
              if (value.startsWith(' ')) value = value.substring(1);
              if (!value.contains('\u0000')) {
                frameHasId = true;
                frameId = value;
              }
            }
          },
          onError: (Object error, StackTrace stackTrace) {
            cancelIdleTimer();
            if (!controller.isClosed) {
              controller.addError(error, stackTrace);
              unawaited(controller.close());
            }
          },
          onDone: () {
            cancelIdleTimer();
            if (!controller.isClosed) {
              unawaited(controller.close());
            }
          },
          cancelOnError: true,
        );
      } catch (e, st) {
        cancelIdleTimer();
        if (!cancelled && !controller.isClosed) {
          controller.addError(e, st);
          unawaited(controller.close());
        }
      }
    }

    controller = StreamController<SseEvent>(
      onListen: () {
        unawaited(start());
      },
      onPause: () {
        cancelIdleTimer();
        linesSub?.pause();
      },
      onResume: () {
        resetIdleTimer();
        linesSub?.resume();
      },
      onCancel: () {
        cancelled = true;
        cancelIdleTimer();
        final sub = linesSub;
        linesSub = null;
        return sub?.cancel();
      },
    );
    return controller.stream;
  }

  /// Lists HubBot report documents (`GET /api/hubbot/reports`).
  ///
  /// Mirrors the broker query contract: `q` (substring match), `category`,
  /// `room_id`, `status` (default `published`, `all` returns both) and `limit`
  /// (server clamps 1..100). Compact rows omit `body_md`.
  Future<List<HubBotReport>> fetchHubBotReports({
    String? query,
    String? category,
    String? roomId,
    String status = 'published',
    int limit = 30,
  }) async {
    final cleanQuery = query?.trim() ?? '';
    final cleanCategory = category?.trim().toLowerCase() ?? '';
    final cleanRoom = roomId?.trim() ?? '';
    final cleanStatus = status.trim().toLowerCase();
    final qs = <String, String>{
      'limit': '${limit.clamp(1, 100)}',
      if (cleanStatus.isNotEmpty) 'status': cleanStatus,
      if (cleanQuery.isNotEmpty) 'q': cleanQuery,
      if (cleanCategory.isNotEmpty) 'category': cleanCategory,
      if (cleanRoom.isNotEmpty) 'room_id': cleanRoom,
    };
    final data = await _requestHubBot('GET', '/hubbot/reports', query: qs);
    return HubBotReport.parseAll(data['reports']);
  }

  /// Fetches one full report document (`GET /api/hubbot/reports/:id`).
  Future<HubBotReport> fetchHubBotReport(int id) async {
    final data = await _requestHubBot('GET', '/hubbot/reports/$id');
    return HubBotReport.fromJson(
      _firstMapPayload(data, const ['report', 'item']),
    );
  }

  /// Publishes / archives a report (`PATCH /api/hubbot/reports/:id`).
  ///
  /// Always sends a JSON object body so hubs behind `cloudflared` never
  /// receive a bodyless/chunked PATCH that crashes `req.json()`.
  Future<HubBotReport> updateHubBotReportStatus(int id, String status) async {
    final clean = status.trim().toLowerCase();
    final data = await _requestHubBot(
      'PATCH',
      '/hubbot/reports/$id',
      body: <String, dynamic>{'status': clean},
    );
    return HubBotReport.fromJson(
      _firstMapPayload(data, const ['report', 'item']),
    );
  }

  /// Queries `GET /api/push/capabilities`.
  ///
  /// Older hubs without push capabilities (404/405/501) or network errors
  /// degrade quietly to `null`.
  Future<PushCapabilities?> fetchPushCapabilities() async {
    try {
      final data = await _requestJson('GET', '/api/push/capabilities');
      return PushCapabilities.fromJson(data);
    } catch (_) {
      return null;
    }
  }

  /// Registers or refreshes this device's FCM token (`POST /api/push/fcm/register`).
  ///
  /// Returns `null` on older hubs or when FCM is disabled/unavailable.
  Future<FcmRegistrationResult?> registerFcmToken({
    required String deviceId,
    required String token,
    String platform = 'android',
    String appVersion = '',
    String label = '',
    String privacyMode = 'minimal',
  }) async {
    final cleanDeviceId = deviceId.trim();
    final cleanToken = token.trim();
    if (cleanDeviceId.isEmpty || cleanToken.isEmpty) return null;
    final cleanPrivacy = privacyMode.trim().toLowerCase() == 'preview'
        ? 'preview'
        : 'minimal';
    try {
      final data = await _requestJson(
        'POST',
        '/api/push/fcm/register',
        body: <String, dynamic>{
          'device_id': cleanDeviceId,
          'token': cleanToken,
          'platform': platform.trim().isEmpty ? 'android' : platform.trim(),
          'app_version': appVersion.trim(),
          'label': label.trim(),
          'privacy_mode': cleanPrivacy,
        },
      );
      return FcmRegistrationResult.fromJson(data);
    } catch (_) {
      return null;
    }
  }

  /// Revokes this device's FCM token (`DELETE /api/push/fcm/register`).
  ///
  /// Sends `device_id` and/or `token` in the JSON body and degrades quietly to
  /// `false` on older hubs or transient network failures.
  Future<bool> unregisterFcmToken({String? deviceId, String? token}) async {
    final cleanDeviceId = deviceId?.trim() ?? '';
    final cleanToken = token?.trim() ?? '';
    if (cleanDeviceId.isEmpty && cleanToken.isEmpty) return false;
    final body = <String, dynamic>{
      if (cleanDeviceId.isNotEmpty) 'device_id': cleanDeviceId,
      if (cleanToken.isNotEmpty) 'token': cleanToken,
    };
    try {
      final data = await _requestJson(
        'DELETE',
        '/api/push/fcm/register',
        body: body,
      );
      return data['ok'] != false;
    } catch (_) {
      return false;
    }
  }

  void close() {
    _client.close();
  }
}

/// Push transport capabilities reported by `GET /api/push/capabilities`.
class PushCapabilities {
  const PushCapabilities({
    this.webPushEnabled = false,
    this.webPushCount = 0,
    this.fcmEnabled = false,
    this.fcmProjectId,
    this.fcmActiveDevices = 0,
  });

  final bool webPushEnabled;
  final int webPushCount;
  final bool fcmEnabled;
  final String? fcmProjectId;
  final int fcmActiveDevices;

  factory PushCapabilities.fromJson(Map<String, dynamic> json) {
    final webPush = json['web_push'];
    final fcm = json['fcm'];
    final webMap = webPush is Map<String, dynamic>
        ? webPush
        : (webPush is Map ? Map<String, dynamic>.from(webPush) : const <String, dynamic>{});
    final fcmMap = fcm is Map<String, dynamic>
        ? fcm
        : (fcm is Map ? Map<String, dynamic>.from(fcm) : const <String, dynamic>{});
    final rawProjectId = fcmMap['project_id']?.toString().trim() ?? '';
    return PushCapabilities(
      webPushEnabled: webMap['enabled'] == true,
      webPushCount: (webMap['count'] as num?)?.toInt() ?? 0,
      fcmEnabled: fcmMap['enabled'] == true,
      fcmProjectId: rawProjectId.isEmpty ? null : rawProjectId,
      fcmActiveDevices: (fcmMap['active_devices'] as num?)?.toInt() ?? 0,
    );
  }
}

/// Registration response returned by `POST /api/push/fcm/register`.
class FcmRegistrationResult {
  const FcmRegistrationResult({
    required this.ok,
    this.id,
    this.activeDevices = 0,
    this.privacyMode = 'minimal',
  });

  final bool ok;
  final int? id;
  final int activeDevices;
  final String privacyMode;

  factory FcmRegistrationResult.fromJson(Map<String, dynamic> json) {
    final rawPrivacy = json['privacy_mode']?.toString().trim().toLowerCase();
    return FcmRegistrationResult(
      ok: json['ok'] == true,
      id: (json['id'] as num?)?.toInt(),
      activeDevices: (json['active_devices'] as num?)?.toInt() ?? 0,
      privacyMode: rawPrivacy == 'preview' ? 'preview' : 'minimal',
    );
  }
}
