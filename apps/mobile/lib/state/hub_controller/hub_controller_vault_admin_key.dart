part of '../hub_controller.dart';

/// Secret Vault admin-key lifecycle operations (`status`, `setup`, `change`).
///
/// Raw admin keys are never persisted to `SharedPreferences` or logged; only
/// the returned short-lived session token lives in memory.
extension HubControllerVaultAdminKeyExt on HubController {
  /// Queries `GET /api/vault/admin-key/status`. Returns `null` on legacy hubs
  /// that respond with HTTP 404 so callers fall back to unlock-only UI.
  Future<VaultAdminKeyStatus?> refreshVaultAdminKeyStatus() async {
    final c = _vaultClientOrThrow();
    final status = await c.fetchVaultAdminKeyStatus();
    _vaultAdminKeyStatus = status;
    if (!_disposed) _notify();
    return status;
  }

  Future<void> setupVaultAdminKey({
    required String newAdminKey,
    required String confirmAdminKey,
  }) async {
    final next = newAdminKey.trim();
    final confirm = confirmAdminKey.trim();
    final c = _vaultClientOrThrow();
    final session = await c.setupVaultAdminKey(
      newAdminKey: next,
      confirmAdminKey: confirm,
    );
    final token = session.token.trim();
    if (token.isEmpty) {
      throw HubApiException('관리자 키 설정 후 세션 발급에 실패했습니다.', statusCode: 403);
    }
    _vaultAdminToken = token;
    _vaultAdminExpiresAt =
        session.expiresAt ??
        DateTime.now().toUtc().add(const Duration(minutes: 15));
    _vaultAdminKeyStatus = VaultAdminKeyStatus(
      configured: true,
      source: 'db',
      minLength: _vaultAdminKeyStatus?.minLength ?? 16,
      maxLength: _vaultAdminKeyStatus?.maxLength ?? 512,
      canSetup: false,
      canChange: true,
      masterKeyState: 'ready',
      hubTokenReady: true,
      updatedAt: DateTime.now().toUtc(),
    );
    if (!_disposed) _notify();
  }

  Future<void> changeVaultAdminKey({
    required String currentAdminKey,
    required String newAdminKey,
    required String confirmAdminKey,
  }) async {
    final current = currentAdminKey.trim();
    final next = newAdminKey.trim();
    final confirm = confirmAdminKey.trim();
    final c = _vaultClientOrThrow();
    final session = await c.changeVaultAdminKey(
      currentAdminKey: current,
      newAdminKey: next,
      confirmAdminKey: confirm,
    );
    final token = session.token.trim();
    if (token.isEmpty) {
      throw HubApiException('관리자 키 변경 후 새 세션 발급에 실패했습니다.', statusCode: 403);
    }
    _vaultAdminToken = token;
    _vaultAdminExpiresAt =
        session.expiresAt ??
        DateTime.now().toUtc().add(const Duration(minutes: 15));
    final prev = _vaultAdminKeyStatus;
    _vaultAdminKeyStatus = VaultAdminKeyStatus(
      configured: true,
      source: 'db',
      minLength: prev?.minLength ?? 16,
      maxLength: prev?.maxLength ?? 512,
      canSetup: false,
      canChange: true,
      masterKeyState: prev?.masterKeyState ?? 'ready',
      hubTokenReady: prev?.hubTokenReady ?? true,
      updatedAt: DateTime.now().toUtc(),
    );
    if (!_disposed) _notify();
  }
}
