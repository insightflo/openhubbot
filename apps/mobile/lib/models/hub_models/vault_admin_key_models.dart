part of '../hub_models.dart';

/// Admin-key lifecycle status reported by `GET /api/vault/admin-key/status`.
class VaultAdminKeyStatus {
  const VaultAdminKeyStatus({
    this.configured = false,
    this.source = 'none',
    this.minLength = 16,
    this.maxLength = 512,
    this.canSetup = false,
    this.canChange = false,
    this.masterKeyState = 'unknown',
    this.hubTokenReady = false,
    this.updatedAt,
    this.reason,
  });

  final bool configured;
  final String source;
  final int minLength;
  final int maxLength;
  final bool canSetup;
  final bool canChange;
  final String masterKeyState;
  final bool hubTokenReady;
  final DateTime? updatedAt;
  final String? reason;

  bool get isNone => source == 'none';
  bool get isDb => source == 'db';
  bool get isEnv => source == 'env';
  bool get isEnvLocked => isEnv && (reason == 'env_locked' || reason == null);

  Map<String, dynamic> toJson() => <String, dynamic>{
    'configured': configured,
    'source': source,
    'min_length': minLength,
    'max_length': maxLength,
    'can_setup': canSetup,
    'can_change': canChange,
    'master_key_state': masterKeyState,
    'hub_token_ready': hubTokenReady,
    if (updatedAt != null) 'updated_at': updatedAt!.toUtc().toIso8601String(),
    if (reason != null && reason!.isNotEmpty) 'reason': reason,
  };

  factory VaultAdminKeyStatus.fromJson(Map<String, dynamic> json) {
    final rawSource = _vaultString(json, const ['source']).toLowerCase();
    final source = switch (rawSource) {
      'db' => 'db',
      'env' => 'env',
      _ => 'none',
    };
    final rawMin = _vaultInt(json, const ['min_length', 'minLength']);
    final minLength = rawMin > 0 ? rawMin : 16;
    final rawMax = _vaultInt(json, const ['max_length', 'maxLength']);
    final maxLength = rawMax >= minLength
        ? rawMax
        : (512 >= minLength ? 512 : minLength);
    final rawUpdatedAt = json['updated_at'] ?? json['updatedAt'];
    final updatedAt =
        rawUpdatedAt != null && rawUpdatedAt.toString().trim().isNotEmpty
        ? DateTime.tryParse(rawUpdatedAt.toString().trim())?.toUtc()
        : null;
    final rawReason = _vaultString(json, const ['reason']);
    final masterState = _vaultString(json, const [
      'master_key_state',
      'masterKeyState',
    ]);
    return VaultAdminKeyStatus(
      configured: _vaultBool(json, const ['configured']),
      source: source,
      minLength: minLength,
      maxLength: maxLength,
      canSetup: _vaultBool(json, const ['can_setup', 'canSetup']),
      canChange: _vaultBool(json, const ['can_change', 'canChange']),
      masterKeyState: masterState.isNotEmpty ? masterState : 'unknown',
      hubTokenReady: _vaultBool(json, const [
        'hub_token_ready',
        'hubTokenReady',
      ]),
      updatedAt: updatedAt,
      reason: rawReason.isNotEmpty ? rawReason : null,
    );
  }

  @override
  String toString() =>
      'VaultAdminKeyStatus(source: $source, configured: $configured, canSetup: $canSetup, canChange: $canChange, reason: $reason)';
}

/// Vault session returned by `POST /api/vault/unlock`, `/setup`, or `/change`.
class VaultUnlockSession {
  const VaultUnlockSession({required this.token, this.expiresAt});

  final String token;
  final DateTime? expiresAt;

  @override
  String toString() => 'VaultUnlockSession(expiresAt: $expiresAt)';

  factory VaultUnlockSession.fromJson(Map<String, dynamic> json) {
    final token = _vaultString(json, const [
      'admin_token',
      'vault_admin_token',
      'token',
    ]);
    DateTime? expiresAt;
    final rawTtl = json['expires_in'] ?? json['expiresIn'] ?? json['ttl_seconds'];
    if (rawTtl is num && rawTtl > 0) {
      expiresAt = DateTime.now().toUtc().add(Duration(seconds: rawTtl.toInt()));
    } else {
      final rawExpires = json['expires_at'] ?? json['expiresAt'];
      if (rawExpires != null) {
        expiresAt = DateTime.tryParse(rawExpires.toString())?.toUtc();
      }
    }
    return VaultUnlockSession(token: token, expiresAt: expiresAt);
  }
}
