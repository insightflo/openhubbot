part of '../demo_hub_client.dart';

extension _DemoVaultAdminKeyPart on DemoHubApiClient {
  Future<VaultStatus> _demoFetchVaultStatus({String? vaultAdminToken}) async {
    if (!_vaultConfigured || _vaultAdminKeySource == 'none') {
      throw HubApiException(
        'Vault admin key is missing or too short',
        statusCode: 503,
        errorCode: 'vault_unconfigured',
      );
    }
    _requireDemoVaultToken(vaultAdminToken);
    final activeLeases = _vaultLeases.where((lease) => lease.isActive).length;
    return VaultStatus(
      configured: true,
      unlocked: true,
      adminKeyConfigured: true,
      masterKeyConfigured: true,
      entryCount: _vaultEntries.length,
      botKeyCount: _vaultBotKeys.where((key) => !key.isRevoked).length,
      activeLeaseCount: activeLeases,
    );
  }

  Future<VaultAdminKeyStatus?> _demoFetchVaultAdminKeyStatus() async {
    final source = _vaultConfigured ? _vaultAdminKeySource : 'none';
    final isEnv = source == 'env';
    final isDb = source == 'db';
    return VaultAdminKeyStatus(
      configured: _vaultConfigured && (isEnv || isDb),
      source: source,
      minLength: 16,
      maxLength: 512,
      canSetup: source == 'none',
      canChange: isDb,
      masterKeyState: 'ready',
      hubTokenReady: true,
      updatedAt: _vaultAdminKeyUpdatedAt,
      reason: isEnv ? 'env_locked' : null,
    );
  }

  Future<VaultUnlockSession> _demoSetupVaultAdminKey({
    required String newAdminKey,
    String? confirmAdminKey,
  }) async {
    if (_vaultAdminKeySource == 'env') {
      throw HubApiException(
        'Vault admin key is managed by environment variable',
        statusCode: 409,
        errorCode: 'vault_admin_key_env_locked',
      );
    }
    if (_vaultConfigured && _vaultAdminKeySource == 'db') {
      throw HubApiException(
        'Vault admin key is already configured',
        statusCode: 409,
        errorCode: 'vault_admin_key_already_configured',
      );
    }
    final next = newAdminKey.trim();
    if (next.length < 16) {
      throw HubApiException(
        'Admin key must be at least 16 characters',
        statusCode: 400,
        errorCode: 'admin_key_too_short',
      );
    }
    if (next.length > 512) {
      throw HubApiException(
        'Admin key must be at most 512 characters',
        statusCode: 400,
        errorCode: 'admin_key_too_long',
      );
    }
    if (confirmAdminKey != null && confirmAdminKey.trim() != next) {
      throw HubApiException(
        'confirm_admin_key does not match new_admin_key',
        statusCode: 400,
        errorCode: 'admin_key_mismatch',
      );
    }
    _vaultConfigured = true;
    _vaultAdminKeySource = 'db';
    _demoDbAdminKey = next;
    _vaultAdminKeyUpdatedAt = DateTime.now().toUtc();
    final token = 'vad_demo_${DateTime.now().microsecondsSinceEpoch}';
    _activeVaultAdminToken = token;
    _vaultAuditLog(action: 'admin_key_setup', detail: 'source=db');
    return VaultUnlockSession(
      token: token,
      expiresAt: DateTime.now().toUtc().add(const Duration(minutes: 15)),
    );
  }

  Future<VaultUnlockSession> _demoChangeVaultAdminKey({
    required String currentAdminKey,
    required String newAdminKey,
    String? confirmAdminKey,
  }) async {
    if (_vaultAdminKeySource == 'env') {
      throw HubApiException(
        'Vault admin key is managed by environment variable',
        statusCode: 409,
        errorCode: 'vault_admin_key_env_locked',
      );
    }
    if (!_vaultConfigured || _vaultAdminKeySource != 'db') {
      throw HubApiException(
        'Vault admin key is not configured',
        statusCode: 409,
        errorCode: 'vault_admin_key_not_configured',
      );
    }
    final current = currentAdminKey.trim();
    final matchesCurrent = _demoDbAdminKey == null
        ? current.length >= 4
        : current == _demoDbAdminKey;
    if (!matchesCurrent) {
      throw HubApiException(
        'Current admin key is invalid',
        statusCode: 403,
        errorCode: 'vault_human_auth_required',
      );
    }
    final next = newAdminKey.trim();
    if (next.length < 16) {
      throw HubApiException(
        'Admin key must be at least 16 characters',
        statusCode: 400,
        errorCode: 'admin_key_too_short',
      );
    }
    if (next.length > 512) {
      throw HubApiException(
        'Admin key must be at most 512 characters',
        statusCode: 400,
        errorCode: 'admin_key_too_long',
      );
    }
    if (confirmAdminKey != null && confirmAdminKey.trim() != next) {
      throw HubApiException(
        'confirm_admin_key does not match new_admin_key',
        statusCode: 400,
        errorCode: 'admin_key_mismatch',
      );
    }
    if (next == current) {
      throw HubApiException(
        'New admin key must differ from current admin key',
        statusCode: 400,
        errorCode: 'same_as_current',
      );
    }
    _demoDbAdminKey = next;
    _vaultAdminKeyUpdatedAt = DateTime.now().toUtc();
    final token = 'vad_demo_${DateTime.now().microsecondsSinceEpoch}';
    _activeVaultAdminToken = token;
    _vaultAuditLog(action: 'admin_key_change', detail: 'source=db');
    return VaultUnlockSession(
      token: token,
      expiresAt: DateTime.now().toUtc().add(const Duration(minutes: 15)),
    );
  }

  Future<VaultUnlockSession> _demoUnlockVault(String adminKey) async {
    if (!_vaultConfigured) {
      throw HubApiException(
        '비밀값 보관함이 설정되지 않았습니다.',
        statusCode: 400,
      );
    }
    final trimmed = adminKey.trim();
    final valid = _demoDbAdminKey == null
        ? trimmed.length >= 4
        : trimmed == _demoDbAdminKey;
    if (!valid) {
      throw HubApiException(
        'invalid_vault_admin_key',
        statusCode: 403,
        errorCode: 'vault_human_auth_required',
      );
    }
    final token = 'vad_demo_${DateTime.now().microsecondsSinceEpoch}';
    _activeVaultAdminToken = token;
    _vaultAuditLog(
      action: 'vault_unlocked',
      detail: 'Demo admin session opened',
    );
    return VaultUnlockSession(
      token: token,
      expiresAt: DateTime.now().toUtc().add(const Duration(minutes: 15)),
    );
  }
}
