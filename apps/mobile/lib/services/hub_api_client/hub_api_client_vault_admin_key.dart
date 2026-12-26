part of '../hub_api_client.dart';

String? _extractHubErrorCode(Map<String, dynamic> decoded) {
  final raw = decoded['error'];
  return raw is String && raw.trim().isNotEmpty ? raw.trim() : null;
}

Never _throwHubHttpError(Map<String, dynamic> decoded, http.Response resp) {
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
    errorCode: _extractHubErrorCode(decoded),
    isAuthGate: resp.statusCode == 401 || resp.statusCode == 403,
    authGate: AuthGateType.none,
  );
}

extension _HubApiClientVaultAdminKeyPart on HubApiClient {
  VaultUnlockSession _parseVaultSessionResponse(Map<String, dynamic> data) {
    final session = data['session'];
    final map = session is Map ? Map<String, dynamic>.from(session) : data;
    final merged = <String, dynamic>{...map};
    if (merged['token'] == null && data['token'] != null) {
      merged['token'] = data['token'];
    }
    if (merged['admin_token'] == null && data['admin_token'] != null) {
      merged['admin_token'] = data['admin_token'];
    }
    return VaultUnlockSession.fromJson(merged);
  }

  Future<VaultStatus> _fetchVaultStatus({String? vaultAdminToken}) async {
    final data = await _requestJson(
      'GET',
      '/api/vault/status',
      extraHeaders: _vaultHeaders(vaultAdminToken),
    );
    final status = data['status'];
    if (status is Map) {
      return VaultStatus.fromJson(Map<String, dynamic>.from(status));
    }
    return VaultStatus.fromJson(data);
  }

  Future<VaultAdminKeyStatus?> _fetchVaultAdminKeyStatus() async {
    try {
      final data = await _requestJson('GET', '/api/vault/admin-key/status');
      return VaultAdminKeyStatus.fromJson(data);
    } on HubApiException catch (e) {
      if (e.statusCode == 404) return null;
      rethrow;
    }
  }

  Future<VaultUnlockSession> _setupVaultAdminKey({
    required String newAdminKey,
    String? confirmAdminKey,
  }) async {
    final body = <String, dynamic>{
      'new_admin_key': newAdminKey.trim(),
      if (confirmAdminKey != null) 'confirm_admin_key': confirmAdminKey.trim(),
    };
    final data = await _requestJson(
      'POST',
      '/api/vault/admin-key/setup',
      body: body,
    );
    return _parseVaultSessionResponse(data);
  }

  Future<VaultUnlockSession> _changeVaultAdminKey({
    required String currentAdminKey,
    required String newAdminKey,
    String? confirmAdminKey,
  }) async {
    final body = <String, dynamic>{
      'current_admin_key': currentAdminKey.trim(),
      'new_admin_key': newAdminKey.trim(),
      if (confirmAdminKey != null) 'confirm_admin_key': confirmAdminKey.trim(),
    };
    final data = await _requestJson(
      'POST',
      '/api/vault/admin-key/change',
      body: body,
    );
    return _parseVaultSessionResponse(data);
  }

  Future<VaultUnlockSession> _unlockVault(String adminKey) async {
    final data = await _requestJson(
      'POST',
      '/api/vault/unlock',
      body: {'admin_key': adminKey.trim()},
    );
    return _parseVaultSessionResponse(data);
  }
}
