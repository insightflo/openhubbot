import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../services/hub_api_client.dart';
import '../state/hub_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/app_sheet.dart';

/// Opens the Secret Vault sheet as a modal bottom sheet.
Future<void> showSecretVaultSheet(
  BuildContext context,
  HubController controller,
) async {
  await showAppModalBottomSheet<void>(
    context: context,
    builder: (ctx) {
      final height = MediaQuery.sizeOf(ctx).height;
      return SizedBox(
        height: height * 0.9,
        child: SecretVaultSheet(controller: controller),
      );
    },
  );
}

const String _vaultEnvVarName = 'CLAUDE_PEERS_VAULT_ADMIN_KEY';

String _vaultEnvLockedMessage(AppStrings s) => s.t(
  '서버 환경변수($_vaultEnvVarName)로 잠겨 있어 앱/웹에서 변경할 수 없습니다. 기존 키로 잠금 해제하거나 서버 설정에서 환경변수를 제거해 주세요.',
  'Locked by server environment variable ($_vaultEnvVarName), so it cannot be changed from the app or web. Unlock with the existing key or remove the environment variable from server config.',
);

String _vaultPrerequisiteMessage(VaultAdminKeyStatus status, AppStrings s) {
  return switch (status.reason) {
    'env_locked' => _vaultEnvLockedMessage(s),
    'hub_token_missing' => s.t(
      '서버에 HUB_TOKEN이 설정되지 않아 보관함을 초기화할 수 없습니다.',
      'HUB_TOKEN is missing on the server, so the Vault cannot be initialized.',
    ),
    'master_key_missing' => s.t(
      '서버에 마스터 키(CLAUDE_PEERS_VAULT_MASTER_KEY)가 누락되어 보관함을 사용할 수 없습니다.',
      'The server master key (CLAUDE_PEERS_VAULT_MASTER_KEY) is missing.',
    ),
    'master_key_invalid' => s.t(
      '서버 마스터 키 형식이 올바르지 않습니다. 서버 설정을 확인해 주세요.',
      'The server master key format is invalid. Check server configuration.',
    ),
    'master_key_mismatch' => s.t(
      '서버 마스터 키가 기존 암호화 데이터와 일치하지 않습니다.',
      'The server master key does not match existing encrypted data.',
    ),
    'env_admin_key_too_short' => s.t(
      '환경변수($_vaultEnvVarName) 값이 너무 짧습니다(${status.minLength}자 이상). 서버 설정을 확인해 주세요.',
      '$_vaultEnvVarName is too short (at least ${status.minLength} characters). Check server configuration.',
    ),
    'env_admin_key_matches_hub_token' => s.t(
      '환경변수($_vaultEnvVarName) 값이 HUB_TOKEN과 동일할 수 없습니다.',
      '$_vaultEnvVarName must differ from HUB_TOKEN.',
    ),
    'env_admin_key_matches_master_key' => s.t(
      '환경변수($_vaultEnvVarName) 값이 마스터 키와 동일할 수 없습니다.',
      '$_vaultEnvVarName must differ from the master key.',
    ),
    'db_admin_key_invalid' => s.t(
      '저장된 관리자 키 상태가 올바르지 않습니다. 서버 로그를 확인해 주세요.',
      'The stored admin key state is invalid. Check server logs.',
    ),
    _ => s.t(
      '서버 설정이 완료되지 않아 현재 앱에서 관리자 키를 설정할 수 없습니다.',
      'Server prerequisites are incomplete, so the admin key cannot be set here yet.',
    ),
  };
}

String _vaultAdminErrorMessage(Object error, AppStrings s) {
  if (error is HubApiException) {
    final code = (error.errorCode ?? '').trim();
    switch (code) {
      case 'vault_admin_key_env_locked':
      case 'env_locked':
        return _vaultEnvLockedMessage(s);
      case 'rate_limited':
        return s.t(
          '시도 횟수가 너무 많습니다. 잠시 후 다시 시도해 주세요. (429)',
          'Too many attempts. Please try again shortly. (429)',
        );
      case 'vault_admin_key_mismatch':
      case 'admin_key_mismatch':
        return s.t(
          '새 관리자 키와 확인 입력이 일치하지 않습니다.',
          'The new admin key and confirmation do not match.',
        );
      case 'admin_key_too_short':
        return s.t(
          '관리자 키는 최소 16자 이상이어야 합니다.',
          'Admin key must be at least 16 characters.',
        );
      case 'admin_key_too_long':
        return s.t(
          '관리자 키는 최대 512자 이하로 입력해 주세요.',
          'Admin key must be at most 512 characters.',
        );
      case 'invalid_admin_key':
        return s.t(
          '새 관리자 키를 올바르게 입력해 주세요.',
          'Enter a valid new admin key.',
        );
      case 'same_as_current':
        return s.t(
          '새 관리자 키는 현재 키와 달라야 합니다.',
          'The new admin key must differ from the current key.',
        );
      case 'admin_key_matches_hub_token':
        return s.t(
          '관리자 키는 허브 토큰(HUB_TOKEN)과 달라야 합니다.',
          'Admin key must differ from HUB_TOKEN.',
        );
      case 'admin_key_matches_master_key':
        return s.t(
          '관리자 키는 마스터 키와 달라야 합니다.',
          'Admin key must differ from the master key.',
        );
      case 'vault_admin_key_already_configured':
        return s.t(
          '관리자 키가 이미 설정되어 있습니다. 잠금 해제 또는 변경을 이용해 주세요.',
          'An admin key is already configured. Unlock or change it instead.',
        );
      case 'vault_admin_key_not_configured':
        return s.t(
          '관리자 키가 아직 설정되지 않았습니다. 먼저 새 관리자 키를 설정해 주세요.',
          'No admin key is configured yet. Set a new admin key first.',
        );
      case 'vault_admin_key_conflict':
        return s.t(
          '다른 세션에서 관리자 키가 변경되었습니다. 새로고침 후 다시 시도해 주세요.',
          'The admin key was modified elsewhere. Refresh and try again.',
        );
      case 'vault_key_mismatch':
        return s.t(
          '서버 마스터 키가 누락되었거나 기존 데이터와 일치하지 않습니다.',
          'The server master key is missing or mismatched.',
        );
      case 'vault_human_auth_required':
        return s.t(
          '관리자 키가 올바르지 않습니다. (403)',
          'Invalid vault admin key. (403)',
        );
      case 'vault_unconfigured':
        return s.t(
          '비밀값 보관함이 아직 설정되지 않았습니다.',
          'The Secret Vault is not configured yet.',
        );
    }
    if (error.statusCode == 403) {
      return s.t(
        '관리자 키가 올바르지 않습니다. (403)',
        'Invalid vault admin key. (403)',
      );
    }
    if (error.statusCode == 429 || error.message.contains('rate_limited')) {
      return s.t(
        '시도 횟수가 너무 많습니다. 잠시 후 다시 시도해 주세요. (429)',
        'Too many attempts. Please try again shortly. (429)',
      );
    }
    if (error.message.contains('env_locked')) {
      return _vaultEnvLockedMessage(s);
    }
    if (error.message.contains('admin_key_mismatch')) {
      return s.t(
        '새 관리자 키와 확인 입력이 일치하지 않습니다.',
        'The new admin key and confirmation do not match.',
      );
    }
    if (error.message.contains('not_configured')) {
      return s.t(
        '비밀값 보관함이 아직 설정되지 않았습니다.',
        'The Secret Vault is not configured yet.',
      );
    }
    return error.message;
  }
  return '$error';
}

enum _VaultAdminKeyFormMode { setup, change }

class _VaultAdminKeyNoticeBanner extends StatelessWidget {
  const _VaultAdminKeyNoticeBanner({
    super.key,
    required this.message,
    required this.isDark,
    this.icon = Icons.info_outline_rounded,
  });

  final String message;
  final bool isDark;
  final IconData icon;

  @override
  Widget build(BuildContext context) {
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    final tealFg = isDark ? AppColors.teal : AppColors.lightTeal;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: isDark ? AppColors.darkPanel : AppColors.lightBg,
        borderRadius: BorderRadius.circular(AppRadius.sm),
        border: Border.all(
          color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
        ),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.only(top: 1),
            child: Icon(icon, size: 16, color: tealFg),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              message,
              style: TextStyle(fontSize: 12, height: 1.38, color: textColor),
            ),
          ),
        ],
      ),
    );
  }
}

class _VaultAdminKeyForm extends StatefulWidget {
  const _VaultAdminKeyForm({
    required this.controller,
    required this.mode,
    required this.minLength,
    required this.maxLength,
    required this.keyPrefix,
    required this.onSuccess,
    this.onCancel,
  });

  final HubController controller;
  final _VaultAdminKeyFormMode mode;
  final int minLength;
  final int maxLength;
  final String keyPrefix;
  final FutureOr<void> Function() onSuccess;
  final VoidCallback? onCancel;

  @override
  State<_VaultAdminKeyForm> createState() => _VaultAdminKeyFormState();
}

class _VaultAdminKeyFormState extends State<_VaultAdminKeyForm> {
  final TextEditingController _currentCtrl = TextEditingController();
  final TextEditingController _newCtrl = TextEditingController();
  final TextEditingController _confirmCtrl = TextEditingController();
  bool _obscureCurrent = true;
  bool _obscureNew = true;
  bool _obscureConfirm = true;
  bool _busy = false;
  String? _error;

  bool get _isChange => widget.mode == _VaultAdminKeyFormMode.change;

  @override
  void dispose() {
    _currentCtrl.dispose();
    _newCtrl.dispose();
    _confirmCtrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_busy) return;
    final s = AppStrings.of(context, widget.controller);
    final current = _currentCtrl.text.trim();
    final next = _newCtrl.text.trim();
    final confirm = _confirmCtrl.text.trim();

    if (_isChange && current.isEmpty) {
      setState(
        () => _error = s.t(
          '현재 관리자 키를 입력해 주세요.',
          'Enter the current admin key.',
        ),
      );
      return;
    }
    if (next.length < widget.minLength) {
      setState(
        () => _error = s.t(
          '새 관리자 키는 최소 ${widget.minLength}자 이상이어야 합니다.',
          'New admin key must be at least ${widget.minLength} characters.',
        ),
      );
      return;
    }
    if (next.length > widget.maxLength) {
      setState(
        () => _error = s.t(
          '새 관리자 키는 최대 ${widget.maxLength}자 이하로 입력해 주세요.',
          'New admin key must be at most ${widget.maxLength} characters.',
        ),
      );
      return;
    }
    if (next != confirm) {
      setState(
        () => _error = s.t(
          '새 관리자 키와 확인 입력이 일치하지 않습니다.',
          'The new admin key and confirmation do not match.',
        ),
      );
      return;
    }
    if (_isChange && next == current) {
      setState(
        () => _error = s.t(
          '새 관리자 키는 현재 키와 달라야 합니다.',
          'The new admin key must differ from the current key.',
        ),
      );
      return;
    }

    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      if (_isChange) {
        await widget.controller.changeVaultAdminKey(
          currentAdminKey: current,
          newAdminKey: next,
          confirmAdminKey: confirm,
        );
      } else {
        await widget.controller.setupVaultAdminKey(
          newAdminKey: next,
          confirmAdminKey: confirm,
        );
      }
      _currentCtrl.clear();
      _newCtrl.clear();
      _confirmCtrl.clear();
      if (!mounted) return;
      setState(() => _busy = false);
      await widget.onSuccess();
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = _vaultAdminErrorMessage(e, s);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final prefix = widget.keyPrefix;
    final modeName = widget.mode.name;

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          _isChange
              ? s.t(
                  '현재 키를 확인한 뒤 새 키(${widget.minLength}~${widget.maxLength}자)로 변경합니다. 변경 시 기존 세션은 종료됩니다.',
                  'Verify the current key, then set a new key (${widget.minLength}-${widget.maxLength} chars). Existing sessions will end.',
                )
              : s.t(
                  '허브에 저장할 새 관리자 키(${widget.minLength}~${widget.maxLength}자)를 설정합니다. 키 원문은 기기에 저장되지 않습니다.',
                  'Set a new admin key (${widget.minLength}-${widget.maxLength} chars) stored securely on the hub. It is never saved on this device.',
                ),
          style: TextStyle(fontSize: 12, height: 1.38, color: muted),
        ),
        const SizedBox(height: 10),
        if (_isChange) ...[
          TextField(
            key: ValueKey('$prefix-change-current-input'),
            controller: _currentCtrl,
            enabled: !_busy,
            obscureText: _obscureCurrent,
            autocorrect: false,
            enableSuggestions: false,
            maxLength: widget.maxLength,
            textInputAction: TextInputAction.next,
            decoration: InputDecoration(
              isDense: true,
              counterText: '',
              labelText: s.t('현재 관리자 키', 'Current admin key'),
              border: const OutlineInputBorder(),
              suffixIcon: IconButton(
                key: ValueKey('$prefix-change-current-eye'),
                tooltip: _obscureCurrent
                    ? s.t('키 표시', 'Show key')
                    : s.t('키 숨기기', 'Hide key'),
                onPressed: () =>
                    setState(() => _obscureCurrent = !_obscureCurrent),
                icon: Icon(
                  _obscureCurrent
                      ? Icons.visibility_outlined
                      : Icons.visibility_off_outlined,
                ),
              ),
            ),
          ),
          const SizedBox(height: 8),
        ],
        TextField(
          key: ValueKey('$prefix-$modeName-new-input'),
          controller: _newCtrl,
          enabled: !_busy,
          obscureText: _obscureNew,
          autocorrect: false,
          enableSuggestions: false,
          maxLength: widget.maxLength,
          textInputAction: TextInputAction.next,
          decoration: InputDecoration(
            isDense: true,
            counterText: '',
            labelText: s.t('새 관리자 키', 'New admin key'),
            helperText: s.t(
              '${widget.minLength}~${widget.maxLength}자',
              '${widget.minLength}-${widget.maxLength} characters',
            ),
            border: const OutlineInputBorder(),
            suffixIcon: IconButton(
              key: ValueKey('$prefix-$modeName-new-eye'),
              tooltip: _obscureNew
                  ? s.t('키 표시', 'Show key')
                  : s.t('키 숨기기', 'Hide key'),
              onPressed: () => setState(() => _obscureNew = !_obscureNew),
              icon: Icon(
                _obscureNew
                    ? Icons.visibility_outlined
                    : Icons.visibility_off_outlined,
              ),
            ),
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          key: ValueKey('$prefix-$modeName-confirm-input'),
          controller: _confirmCtrl,
          enabled: !_busy,
          obscureText: _obscureConfirm,
          autocorrect: false,
          enableSuggestions: false,
          maxLength: widget.maxLength,
          textInputAction: TextInputAction.done,
          onSubmitted: (_) => _submit(),
          decoration: InputDecoration(
            isDense: true,
            counterText: '',
            labelText: s.t('새 관리자 키 확인', 'Confirm new admin key'),
            border: const OutlineInputBorder(),
            suffixIcon: IconButton(
              key: ValueKey('$prefix-$modeName-confirm-eye'),
              tooltip: _obscureConfirm
                  ? s.t('키 표시', 'Show key')
                  : s.t('키 숨기기', 'Hide key'),
              onPressed: () =>
                  setState(() => _obscureConfirm = !_obscureConfirm),
              icon: Icon(
                _obscureConfirm
                    ? Icons.visibility_outlined
                    : Icons.visibility_off_outlined,
              ),
            ),
          ),
        ),
        if (_error != null) ...[
          const SizedBox(height: 8),
          Text(
            _error!,
            key: ValueKey('$prefix-admin-key-error'),
            style: TextStyle(
              fontSize: 12,
              height: 1.35,
              fontWeight: FontWeight.w600,
              color: isDark ? AppColors.rose : AppColors.roseLightText,
            ),
          ),
        ],
        const SizedBox(height: 12),
        FilledButton(
          key: ValueKey('$prefix-$modeName-submit-btn'),
          style: FilledButton.styleFrom(
            backgroundColor: AppColors.teal,
            foregroundColor: AppColors.darkOnTeal,
            minimumSize: const Size(48, 48),
          ),
          onPressed: _busy ? null : _submit,
          child: _busy
              ? const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : Text(
                  _isChange
                      ? s.t('관리자 키 변경', 'Change admin key')
                      : s.t('설정하고 잠금 해제', 'Set key & unlock'),
                  style: const TextStyle(fontWeight: FontWeight.w700),
                ),
        ),
        if (widget.onCancel != null) ...[
          const SizedBox(height: 4),
          TextButton(
            key: ValueKey('$prefix-$modeName-cancel-btn'),
            style: TextButton.styleFrom(minimumSize: const Size(48, 44)),
            onPressed: _busy ? null : widget.onCancel,
            child: Text(
              _isChange
                  ? s.t('잠금 해제로 돌아가기', 'Back to unlock')
                  : s.t('취소', 'Cancel'),
            ),
          ),
        ],
      ],
    );
  }
}

/// Prompts for the Secret Vault admin key and unlocks it in memory.
///
/// Returns the short-lived admin token when unlocked, or `null` if the user
/// cancelled. When the vault is already unlocked this returns the existing
/// in-memory token without showing a dialog.
Future<String?> promptVaultAdminUnlock(
  BuildContext context,
  HubController controller,
) async {
  final existing = controller.vaultAdminToken;
  if (existing != null && existing.isNotEmpty) return existing;
  return showDialog<String>(
    context: context,
    builder: (ctx) => _VaultUnlockDialog(controller: controller),
  );
}

class _VaultUnlockDialog extends StatefulWidget {
  const _VaultUnlockDialog({required this.controller});

  final HubController controller;

  @override
  State<_VaultUnlockDialog> createState() => _VaultUnlockDialogState();
}

class _VaultUnlockDialogState extends State<_VaultUnlockDialog> {
  final TextEditingController _keyController = TextEditingController();
  VaultAdminKeyStatus? _adminKeyStatus;
  bool _statusLoading = true;
  bool _showChangeForm = false;
  bool _obscure = true;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      unawaited(_loadAdminKeyStatus());
    });
  }

  @override
  void dispose() {
    _keyController.dispose();
    super.dispose();
  }

  Future<void> _loadAdminKeyStatus() async {
    try {
      final status = await widget.controller.refreshVaultAdminKeyStatus();
      if (!mounted) return;
      setState(() {
        _adminKeyStatus = status;
        _statusLoading = false;
      });
    } catch (_) {
      if (!mounted) return;
      // Graceful fallback: stay usable for unlock on older/transient hubs.
      setState(() {
        _adminKeyStatus = null;
        _statusLoading = false;
      });
    }
  }

  Future<void> _submit() async {
    if (_busy) return;
    final s = AppStrings.of(context, widget.controller);
    final key = _keyController.text.trim();
    if (key.isEmpty) {
      setState(
        () => _error = s.t('관리자 키를 입력해 주세요.', 'Enter the admin key.'),
      );
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.controller.unlockVault(key);
      _keyController.clear();
      if (!mounted) return;
      Navigator.of(context).pop(widget.controller.vaultAdminToken);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = _vaultAdminErrorMessage(e, s);
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final status = _adminKeyStatus;
    final isSetupMode = status != null && status.isNone && status.canSetup;
    final isBlockedSetup = status != null && status.isNone && !status.canSetup;
    final isEnvLocked = status != null && status.isEnv;
    final canChange = status != null && status.isDb && status.canChange;
    final maxLen = status?.maxLength ?? 512;

    final titleText = isSetupMode
        ? s.t('새 관리자 키 설정', 'Set admin key')
        : isBlockedSetup
        ? s.t('비밀값 보관함 설정 필요', 'Vault setup required')
        : _showChangeForm && canChange
        ? s.t('관리자 키 변경', 'Change admin key')
        : s.t('비밀값 보관함 잠금 해제', 'Unlock Secret Vault');

    return AlertDialog(
      key: const ValueKey('vault-unlock-dialog'),
      scrollable: true,
      title: Row(
        children: [
          const Icon(Icons.lock_outline_rounded, color: AppColors.teal),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              titleText,
              style: const TextStyle(fontWeight: FontWeight.w800),
            ),
          ),
        ],
      ),
      content: _statusLoading
          ? const Padding(
              padding: EdgeInsets.symmetric(vertical: 16),
              child: Center(
                child: SizedBox(
                  width: 24,
                  height: 24,
                  child: CircularProgressIndicator(strokeWidth: 2.2),
                ),
              ),
            )
          : isSetupMode
          ? _VaultAdminKeyForm(
              controller: widget.controller,
              mode: _VaultAdminKeyFormMode.setup,
              minLength: status.minLength,
              maxLength: status.maxLength,
              keyPrefix: 'vault-unlock',
              onSuccess: () {
                if (!mounted) return;
                Navigator.of(context).pop(widget.controller.vaultAdminToken);
              },
            )
          : isBlockedSetup
          ? _VaultAdminKeyNoticeBanner(
              key: const ValueKey('vault-unlock-prerequisite-notice'),
              message: _vaultPrerequisiteMessage(status, s),
              isDark: isDark,
            )
          : _showChangeForm && canChange
          ? _VaultAdminKeyForm(
              controller: widget.controller,
              mode: _VaultAdminKeyFormMode.change,
              minLength: status.minLength,
              maxLength: status.maxLength,
              keyPrefix: 'vault-unlock',
              onCancel: () => setState(() => _showChangeForm = false),
              onSuccess: () {
                if (!mounted) return;
                ScaffoldMessenger.maybeOf(context)?.showSnackBar(
                  SnackBar(
                    content: Text(
                      s.t(
                        '관리자 키를 변경했습니다. 기존 세션은 종료되고 새 세션으로 전환되었습니다.',
                        'Admin key changed. Prior sessions ended and a new session is active.',
                      ),
                    ),
                  ),
                );
                Navigator.of(context).pop(widget.controller.vaultAdminToken);
              },
            )
          : Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (isEnvLocked) ...[
                  _VaultAdminKeyNoticeBanner(
                    key: const ValueKey('vault-admin-key-env-locked-notice'),
                    message: status.isEnvLocked
                        ? _vaultEnvLockedMessage(s)
                        : _vaultPrerequisiteMessage(status, s),
                    isDark: isDark,
                    icon: Icons.shield_outlined,
                  ),
                  const SizedBox(height: 10),
                ],
                Text(
                  s.t(
                    '관리자 키는 이 기기 메모리에만 남고 저장되지 않습니다.',
                    'The admin key stays in memory only and is never saved.',
                  ),
                  style: TextStyle(fontSize: 12, height: 1.35, color: muted),
                ),
                const SizedBox(height: 10),
                TextField(
                  key: const ValueKey('vault-unlock-key-input'),
                  controller: _keyController,
                  enabled: !_busy,
                  obscureText: _obscure,
                  autocorrect: false,
                  enableSuggestions: false,
                  autofocus: true,
                  maxLength: maxLen,
                  onSubmitted: (_) => _submit(),
                  decoration: InputDecoration(
                    isDense: true,
                    counterText: '',
                    labelText: s.t('관리자 키', 'Admin key'),
                    border: const OutlineInputBorder(),
                    suffixIcon: IconButton(
                      key: const ValueKey('vault-unlock-eye'),
                      tooltip: _obscure
                          ? s.t('키 표시', 'Show key')
                          : s.t('키 숨기기', 'Hide key'),
                      onPressed: () => setState(() => _obscure = !_obscure),
                      icon: Icon(
                        _obscure
                            ? Icons.visibility_outlined
                            : Icons.visibility_off_outlined,
                      ),
                    ),
                  ),
                ),
                if (_error != null) ...[
                  const SizedBox(height: 8),
                  Text(
                    _error!,
                    key: const ValueKey('vault-unlock-error'),
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                      color: isDark ? AppColors.rose : AppColors.roseLightText,
                    ),
                  ),
                ],
                if (canChange) ...[
                  const SizedBox(height: 6),
                  Align(
                    alignment: Alignment.centerRight,
                    child: TextButton(
                      key: const ValueKey('vault-unlock-open-change-btn'),
                      style: TextButton.styleFrom(
                        minimumSize: const Size(48, 40),
                      ),
                      onPressed: _busy
                          ? null
                          : () => setState(() {
                              _error = null;
                              _showChangeForm = true;
                            }),
                      child: Text(s.t('관리자 키 변경', 'Change admin key')),
                    ),
                  ),
                ],
              ],
            ),
      actions: [
        TextButton(
          key: const ValueKey('vault-unlock-cancel'),
          onPressed: _busy ? null : () => Navigator.of(context).pop(),
          child: Text(
            isBlockedSetup ? s.t('닫기', 'Close') : s.t('취소', 'Cancel'),
          ),
        ),
        if (!_statusLoading &&
            !isSetupMode &&
            !isBlockedSetup &&
            !(_showChangeForm && canChange))
          FilledButton(
            key: const ValueKey('vault-unlock-submit-btn'),
            style: FilledButton.styleFrom(
              backgroundColor: AppColors.teal,
              foregroundColor: AppColors.darkOnTeal,
              minimumSize: const Size(48, 44),
            ),
            onPressed: _busy ? null : _submit,
            child: _busy
                ? const SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : Text(s.t('잠금 해제', 'Unlock')),
          ),
      ],
    );
  }
}

/// Secret Vault management sheet: entries, bot keys, leases, and audit log.
///
/// Only masked metadata is ever rendered; secret values and raw `vbt_...` bot
/// keys are shown once at issuance and never persisted by the client.
class SecretVaultSheet extends StatefulWidget {
  const SecretVaultSheet({super.key, required this.controller});

  final HubController controller;

  @override
  State<SecretVaultSheet> createState() => _SecretVaultSheetState();
}

class _SecretVaultSheetState extends State<SecretVaultSheet>
    with SingleTickerProviderStateMixin {
  late final TabController _tabs;
  final TextEditingController _keyController = TextEditingController();

  VaultStatus? _status;
  VaultAdminKeyStatus? _adminKeyStatus;
  bool _statusLoading = false;
  String? _statusError;

  bool _showChangeForm = false;
  bool _obscureUnlockKey = true;
  bool _unlocking = false;
  String? _unlockError;

  bool _dataLoading = false;
  String? _dataError;
  List<VaultEntry> _entries = const <VaultEntry>[];
  List<VaultBotKey> _botKeys = const <VaultBotKey>[];
  List<VaultLease> _leases = const <VaultLease>[];
  List<VaultAuditEntry> _audit = const <VaultAuditEntry>[];

  bool _actionBusy = false;
  final Set<String> _busyLeaseIds = <String>{};

  @override
  void initState() {
    super.initState();
    _tabs = TabController(length: 4, vsync: this);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      unawaited(_loadStatusThenData());
    });
  }

  @override
  void dispose() {
    _tabs.dispose();
    _keyController.dispose();
    super.dispose();
  }

  Future<void> _loadStatusThenData() async {
    if (_statusLoading) return;
    setState(() {
      _statusLoading = true;
      _statusError = null;
    });
    VaultAdminKeyStatus? adminKeyStatus;
    try {
      adminKeyStatus = await widget.controller.refreshVaultAdminKeyStatus();
    } catch (_) {
      // Legacy/transient fallback: proceed with /api/vault/status.
      adminKeyStatus = null;
    }
    if (!mounted) return;
    if (adminKeyStatus != null && adminKeyStatus.isNone) {
      setState(() {
        _adminKeyStatus = adminKeyStatus;
        _status = const VaultStatus(configured: false);
        _statusLoading = false;
      });
      return;
    }
    try {
      final status = await widget.controller.refreshVaultStatus();
      if (!mounted) return;
      setState(() {
        _adminKeyStatus = adminKeyStatus;
        _status = status;
        _statusLoading = false;
      });
      if (widget.controller.isVaultUnlocked) {
        await _loadData();
      }
    } catch (e) {
      if (!mounted) return;
      final s = AppStrings.of(context, widget.controller);
      setState(() {
        _adminKeyStatus = adminKeyStatus;
        _statusLoading = false;
        _statusError = _vaultAdminErrorMessage(e, s);
      });
    }
  }

  Future<void> _loadData() async {
    if (!widget.controller.isVaultUnlocked) return;
    setState(() {
      _dataLoading = true;
      _dataError = null;
    });
    try {
      final entries = await widget.controller.fetchVaultEntries();
      final botKeys = await widget.controller.fetchVaultBotKeys();
      final leases = await widget.controller.fetchVaultLeases();
      final audit = await widget.controller.fetchVaultAudit(limit: 100);
      if (!mounted) return;
      setState(() {
        _entries = entries;
        _botKeys = botKeys;
        _leases = leases;
        _audit = audit;
        _dataLoading = false;
      });
    } catch (e) {
      if (!mounted) return;
      final s = AppStrings.of(context, widget.controller);
      setState(() {
        _dataLoading = false;
        _dataError = _vaultAdminErrorMessage(e, s);
      });
    }
  }

  Future<void> _unlock() async {
    if (_unlocking) return;
    final s = AppStrings.of(context, widget.controller);
    final key = _keyController.text.trim();
    if (key.isEmpty) {
      setState(
        () => _unlockError = s.t(
          '관리자 키를 입력해 주세요.',
          'Enter the admin key.',
        ),
      );
      return;
    }
    setState(() {
      _unlocking = true;
      _unlockError = null;
    });
    try {
      await widget.controller.unlockVault(key);
      if (!mounted) return;
      _keyController.clear();
      setState(() => _unlocking = false);
      await _loadData();
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _unlocking = false;
        _unlockError = _vaultAdminErrorMessage(e, s);
      });
    }
  }

  void _lock() {
    _keyController.clear();
    setState(() {
      _entries = const <VaultEntry>[];
      _botKeys = const <VaultBotKey>[];
      _leases = const <VaultLease>[];
      _audit = const <VaultAuditEntry>[];
      _dataError = null;
      _unlockError = null;
      _showChangeForm = false;
    });
    widget.controller.lockVault();
  }

  void _showSnack(String message) {
    final messenger = ScaffoldMessenger.maybeOf(context);
    messenger
      ?..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(message)));
  }

  // ---------------------------------------------------------------------------
  // Entry CRUD
  // ---------------------------------------------------------------------------

  Future<void> _openEntryDialog({
    VaultEntry? existing,
    bool rotateOnly = false,
  }) async {
    final s = AppStrings.of(context, widget.controller);
    final result = await showDialog<_VaultEntryFormResult>(
      context: context,
      builder: (ctx) => _VaultEntryDialog(
        existing: existing,
        rotateOnly: rotateOnly,
        strings: s,
      ),
    );
    if (result == null || !mounted) return;
    setState(() => _actionBusy = true);
    try {
      if (existing == null) {
        await widget.controller.createVaultEntry(
          name: result.name,
          value: result.value,
          label: result.label,
          kind: result.kind,
          serviceHint: result.serviceHint,
          allowedBots: result.allowedBots,
          allowProxy: result.allowProxy,
          allowLease: result.allowLease,
        );
      } else if (rotateOnly) {
        await widget.controller.updateVaultEntry(
          existing.id,
          value: result.value,
        );
      } else {
        await widget.controller.updateVaultEntry(
          existing.id,
          value: result.value.trim().isEmpty ? null : result.value,
          label: result.label,
          kind: result.kind,
          serviceHint: result.serviceHint,
          allowedBots: result.allowedBots,
          allowProxy: result.allowProxy,
          allowLease: result.allowLease,
        );
      }
      await _loadData();
      if (!mounted) return;
      _showSnack(
        existing == null
            ? s.t('비밀값을 추가했습니다.', 'Secret entry added.')
            : rotateOnly
            ? s.t('비밀값을 회전했습니다.', 'Secret entry rotated.')
            : s.t('비밀값을 수정했습니다.', 'Secret entry updated.'),
      );
    } catch (e) {
      if (!mounted) return;
      _showSnack(_vaultAdminErrorMessage(e, s));
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  Future<void> _deleteEntry(VaultEntry entry) async {
    final s = AppStrings.of(context, widget.controller);
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        key: const ValueKey('secret-vault-delete-dialog'),
        scrollable: true,
        title: Text(s.t('비밀값 삭제', 'Delete secret')),
        content: Text(
          s.t(
            '${entry.name} 비밀값을 삭제할까요? 되돌릴 수 없습니다.',
            'Delete the ${entry.name} secret? This cannot be undone.',
          ),
        ),
        actions: [
          TextButton(
            key: const ValueKey('secret-vault-delete-cancel'),
            onPressed: () => Navigator.of(ctx).pop(false),
            child: Text(s.t('취소', 'Cancel')),
          ),
          FilledButton(
            key: const ValueKey('secret-vault-delete-confirm'),
            style: FilledButton.styleFrom(
              backgroundColor: AppColors.rose,
              foregroundColor: AppColors.darkOnTeal,
              minimumSize: const Size(48, 44),
            ),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: Text(s.t('삭제', 'Delete')),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    setState(() => _actionBusy = true);
    try {
      await widget.controller.deleteVaultEntry(entry.id);
      await _loadData();
      if (!mounted) return;
      _showSnack(s.t('비밀값을 삭제했습니다.', 'Secret entry deleted.'));
    } catch (e) {
      if (!mounted) return;
      _showSnack(_vaultAdminErrorMessage(e, s));
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  // ---------------------------------------------------------------------------
  // Bot keys
  // ---------------------------------------------------------------------------

  Future<void> _addBotKey() async {
    final s = AppStrings.of(context, widget.controller);
    final result = await showDialog<_VaultBotKeyFormResult>(
      context: context,
      builder: (ctx) => _VaultBotKeyDialog(strings: s),
    );
    if (result == null || !mounted) return;
    setState(() => _actionBusy = true);
    try {
      final created = await widget.controller.createVaultBotKey(
        label: result.label,
        botId: result.botId,
      );
      await _loadData();
      if (!mounted) return;
      final rawKey = (created.rawKey ?? '').trim();
      if (rawKey.isNotEmpty) {
        await _showRawKeyDialog(rawKey);
      } else {
        _showSnack(s.t('봇 키를 발급했습니다.', 'Bot key issued.'));
      }
    } catch (e) {
      if (!mounted) return;
      _showSnack(_vaultAdminErrorMessage(e, s));
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  Future<void> _showRawKeyDialog(String rawKey) async {
    final s = AppStrings.of(context, widget.controller);
    var copied = false;
    await showDialog<void>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDialogState) {
          final isDark = Theme.of(ctx).brightness == Brightness.dark;
          return AlertDialog(
            key: const ValueKey('secret-vault-raw-key-dialog'),
            scrollable: true,
            title: Row(
              children: [
                const Icon(Icons.key_rounded, color: AppColors.teal),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    s.t('봇 키가 발급되었습니다', 'Bot key issued'),
                    style: const TextStyle(fontWeight: FontWeight.w800),
                  ),
                ),
              ],
            ),
            content: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  s.t(
                    '이 키는 지금 한 번만 표시됩니다. 안전한 곳에 보관하세요.',
                    'This key is shown once now. Store it somewhere safe.',
                  ),
                  style: TextStyle(
                    fontSize: 12,
                    height: 1.35,
                    color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                  ),
                ),
                const SizedBox(height: 10),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: isDark
                        ? AppColors.darkPanel
                        : AppColors.lightBg,
                    borderRadius: BorderRadius.circular(AppRadius.sm),
                    border: Border.all(
                      color: AppColors.teal.withValues(alpha: 0.5),
                    ),
                  ),
                  child: SelectableText(
                    rawKey,
                    key: const ValueKey('secret-vault-raw-key'),
                    style: const TextStyle(
                      fontSize: 12,
                      fontFamily: 'monospace',
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
            actions: [
              TextButton(
                key: const ValueKey('secret-vault-raw-key-close'),
                onPressed: () => Navigator.of(ctx).pop(),
                child: Text(s.t('닫기', 'Close')),
              ),
              FilledButton.icon(
                key: const ValueKey('secret-vault-copy-raw-key'),
                style: FilledButton.styleFrom(
                  backgroundColor: AppColors.teal,
                  foregroundColor: AppColors.darkOnTeal,
                  minimumSize: const Size(48, 44),
                ),
                onPressed: () async {
                  await Clipboard.setData(ClipboardData(text: rawKey));
                  if (!ctx.mounted) return;
                  setDialogState(() => copied = true);
                },
                icon: Icon(
                  copied ? Icons.check_rounded : Icons.copy_rounded,
                  size: 16,
                ),
                label: Text(
                  copied
                      ? s.t('복사됨', 'Copied')
                      : s.t('복사', 'Copy'),
                ),
              ),
            ],
          );
        },
      ),
    );
  }

  Future<void> _revokeBotKey(VaultBotKey key) async {
    final s = AppStrings.of(context, widget.controller);
    setState(() => _actionBusy = true);
    try {
      await widget.controller.revokeVaultBotKey(key.id);
      await _loadData();
      if (!mounted) return;
      _showSnack(s.t('봇 키를 폐기했습니다.', 'Bot key revoked.'));
    } catch (e) {
      if (!mounted) return;
      _showSnack(_vaultAdminErrorMessage(e, s));
    } finally {
      if (mounted) setState(() => _actionBusy = false);
    }
  }

  // ---------------------------------------------------------------------------
  // Leases
  // ---------------------------------------------------------------------------

  Future<void> _revokeLease(VaultLease lease) async {
    final s = AppStrings.of(context, widget.controller);
    if (_busyLeaseIds.contains(lease.id)) return;
    setState(() => _busyLeaseIds.add(lease.id));
    try {
      await widget.controller.revokeVaultLease(lease.id);
      await _loadData();
      if (!mounted) return;
      _showSnack(s.t('임대를 폐기했습니다.', 'Lease revoked.'));
    } catch (e) {
      if (!mounted) return;
      _showSnack(_vaultAdminErrorMessage(e, s));
    } finally {
      if (mounted) setState(() => _busyLeaseIds.remove(lease.id));
    }
  }

  // ---------------------------------------------------------------------------
  // Build
  // ---------------------------------------------------------------------------

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: widget.controller,
      builder: (context, _) {
        final s = AppStrings.of(context, widget.controller);
        final isDark = Theme.of(context).brightness == Brightness.dark;
        final unlocked = widget.controller.isVaultUnlocked;
        return Material(
          key: const ValueKey('secret-vault-sheet'),
          color: isDark ? AppColors.darkCard : AppColors.lightCard,
          child: SafeArea(
            top: false,
            child: Column(
              children: [
                _buildHeader(context, s, isDark, unlocked),
                Divider(
                  height: 1,
                  color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
                ),
                Expanded(
                  child: _buildBody(context, s, isDark, unlocked),
                ),
              ],
            ),
          ),
        );
      },
    );
  }

  Widget _buildHeader(
    BuildContext context,
    AppStrings s,
    bool isDark,
    bool unlocked,
  ) {
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    final canPop = Navigator.of(context).canPop();
    return Padding(
      padding: const EdgeInsets.fromLTRB(14, 8, 6, 8),
      child: Row(
        children: [
          const Icon(
            Icons.lock_outline_rounded,
            size: 20,
            color: AppColors.teal,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              s.t('비밀값 보관함', 'Secret Vault'),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 15.5,
                fontWeight: FontWeight.w800,
                color: textColor,
              ),
            ),
          ),
          IconButton(
            key: const ValueKey('secret-vault-refresh-btn'),
            tooltip: s.t('새로고침', 'Refresh'),
            style: IconButton.styleFrom(minimumSize: const Size(44, 44)),
            onPressed: _statusLoading || _dataLoading
                ? null
                : () => unawaited(
                    widget.controller.isVaultUnlocked
                        ? _loadData()
                        : _loadStatusThenData(),
                  ),
            icon: const Icon(Icons.refresh_rounded, size: 20),
          ),
          if (unlocked)
            IconButton(
              key: const ValueKey('secret-vault-lock-btn'),
              tooltip: s.t('잠금', 'Lock'),
              style: IconButton.styleFrom(minimumSize: const Size(44, 44)),
              onPressed: _lock,
              icon: const Icon(Icons.lock_rounded, size: 20),
            ),
          if (canPop)
            IconButton(
              key: const ValueKey('secret-vault-close-btn'),
              tooltip: s.t('닫기', 'Close'),
              style: IconButton.styleFrom(minimumSize: const Size(44, 44)),
              onPressed: () => Navigator.of(context).pop(),
              icon: const Icon(Icons.close_rounded, size: 20),
            ),
        ],
      ),
    );
  }

  Widget _buildBody(
    BuildContext context,
    AppStrings s,
    bool isDark,
    bool unlocked,
  ) {
    if (_status == null && _statusLoading) {
      return const Center(child: CircularProgressIndicator(strokeWidth: 2.4));
    }
    if (_status == null && _statusError != null) {
      return _buildStatusError(s, isDark);
    }
    if (_adminKeyStatus != null && _adminKeyStatus!.isNone) {
      if (_adminKeyStatus!.canSetup) {
        return _buildAdminKeySetup(s, isDark, _adminKeyStatus!);
      }
      return _buildUnconfigured(s, isDark, adminKeyStatus: _adminKeyStatus);
    }
    if (_status != null && !_status!.configured) {
      return _buildUnconfigured(s, isDark);
    }
    if (!unlocked) {
      return _buildLocked(s, isDark);
    }
    return _buildUnlocked(context, s, isDark);
  }

  Widget _buildAdminKeySetup(
    AppStrings s,
    bool isDark,
    VaultAdminKeyStatus status,
  ) {
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    return ListView(
      key: const ValueKey('secret-vault-admin-key-setup'),
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 24),
      children: [
        const Icon(Icons.key_rounded, size: 34, color: AppColors.teal),
        const SizedBox(height: 10),
        Text(
          s.t('새 관리자 키 설정', 'Set admin key'),
          textAlign: TextAlign.center,
          style: TextStyle(
            fontSize: 14,
            fontWeight: FontWeight.w800,
            color: textColor,
          ),
        ),
        const SizedBox(height: 12),
        _VaultAdminKeyForm(
          controller: widget.controller,
          mode: _VaultAdminKeyFormMode.setup,
          minLength: status.minLength,
          maxLength: status.maxLength,
          keyPrefix: 'secret-vault',
          onSuccess: () async {
            if (!mounted) return;
            _showSnack(
              s.t(
                '관리자 키를 설정하고 보관함 잠금을 해제했습니다.',
                'Admin key saved and Vault unlocked.',
              ),
            );
            await _loadStatusThenData();
          },
        ),
      ],
    );
  }

  Future<void> _openChangeAdminKeyDialog(VaultAdminKeyStatus status) async {
    final s = AppStrings.of(context, widget.controller);
    final changed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        key: const ValueKey('secret-vault-change-key-dialog'),
        scrollable: true,
        title: Row(
          children: [
            const Icon(Icons.key_rounded, color: AppColors.teal),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                s.t('관리자 키 변경', 'Change admin key'),
                style: const TextStyle(fontWeight: FontWeight.w800),
              ),
            ),
          ],
        ),
        content: _VaultAdminKeyForm(
          controller: widget.controller,
          mode: _VaultAdminKeyFormMode.change,
          minLength: status.minLength,
          maxLength: status.maxLength,
          keyPrefix: 'secret-vault-dialog',
          onCancel: () => Navigator.of(ctx).pop(false),
          onSuccess: () => Navigator.of(ctx).pop(true),
        ),
      ),
    );
    if (changed != true || !mounted) return;
    setState(() => _adminKeyStatus = widget.controller.vaultAdminKeyStatus);
    _showSnack(
      s.t(
        '관리자 키를 변경했습니다. 기존 세션은 종료되고 새 세션으로 전환되었습니다.',
        'Admin key changed. Prior sessions ended and a new session is active.',
      ),
    );
    await _loadData();
  }

  Widget _buildStatusError(AppStrings s, bool isDark) {
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Icon(
          Icons.error_outline_rounded,
          size: 36,
          color: isDark ? AppColors.rose : AppColors.roseLightText,
        ),
        const SizedBox(height: 10),
        Text(
          _statusError ?? '',
          key: const ValueKey('secret-vault-status-error'),
          textAlign: TextAlign.center,
          style: TextStyle(
            fontSize: 12.5,
            height: 1.35,
            color: isDark ? AppColors.rose : AppColors.roseLightText,
          ),
        ),
        const SizedBox(height: 6),
        Text(
          s.t(
            '허브 연결을 확인한 뒤 다시 시도해 주세요.',
            'Check the hub connection and try again.',
          ),
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 11.5, height: 1.3, color: muted),
        ),
        const SizedBox(height: 14),
        Center(
          child: FilledButton(
            key: const ValueKey('secret-vault-retry-btn'),
            style: FilledButton.styleFrom(
              backgroundColor: AppColors.teal,
              foregroundColor: AppColors.darkOnTeal,
              minimumSize: const Size(48, 44),
            ),
            onPressed: () => unawaited(_loadStatusThenData()),
            child: Text(s.t('다시 시도', 'Retry')),
          ),
        ),
      ],
    );
  }

  Widget _buildUnconfigured(
    AppStrings s,
    bool isDark, {
    VaultAdminKeyStatus? adminKeyStatus,
  }) {
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    final reasonText = adminKeyStatus != null && adminKeyStatus.reason != null
        ? _vaultPrerequisiteMessage(adminKeyStatus, s)
        : s.t(
            '허브 서버에 아래 두 환경변수를 설정한 뒤 허브를 재시작하세요.',
            'Set both environment variables on the hub server, then restart the hub.',
          );
    return ListView(
      key: const ValueKey('secret-vault-unconfigured'),
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 24),
      children: [
        Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: isDark ? AppColors.darkPanel : AppColors.lightBg,
            borderRadius: BorderRadius.circular(AppRadius.md),
            border: Border.all(
              color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Icon(
                    Icons.info_outline_rounded,
                    size: 18,
                    color: AppColors.teal,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      s.t(
                        '비밀값 보관함이 설정되지 않았습니다',
                        'Secret Vault is not configured',
                      ),
                      style: TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w800,
                        color: textColor,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Text(
                reasonText,
                style: TextStyle(fontSize: 12, height: 1.4, color: muted),
              ),
              const SizedBox(height: 10),
              const _VaultCodeLine(text: 'CLAUDE_PEERS_VAULT_ADMIN_KEY'),
              const SizedBox(height: 6),
              const _VaultCodeLine(text: 'CLAUDE_PEERS_VAULT_MASTER_KEY'),
              const SizedBox(height: 10),
              Text(
                s.t(
                  '관리자 키는 잠금 해제에만 쓰이고, 마스터 키는 비밀값 암호화에 쓰입니다. 두 키 모두 서버 밖으로 저장되지 않습니다.',
                  'The admin key only unlocks the admin session; the master key encrypts stored secrets. Neither key is saved on this device.',
                ),
                style: TextStyle(fontSize: 11.5, height: 1.35, color: muted),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildLocked(AppStrings s, bool isDark) {
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    final adminKeyStatus = _adminKeyStatus;
    final isEnvLocked = adminKeyStatus != null && adminKeyStatus.isEnv;
    final canChange =
        adminKeyStatus != null && adminKeyStatus.isDb && adminKeyStatus.canChange;

    if (_showChangeForm && canChange) {
      return ListView(
        key: const ValueKey('secret-vault-change-key-view'),
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 24),
        children: [
          const Icon(Icons.key_rounded, size: 34, color: AppColors.teal),
          const SizedBox(height: 10),
          Text(
            s.t('관리자 키 변경', 'Change admin key'),
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.w800,
              color: textColor,
            ),
          ),
          const SizedBox(height: 12),
          _VaultAdminKeyForm(
            controller: widget.controller,
            mode: _VaultAdminKeyFormMode.change,
            minLength: adminKeyStatus.minLength,
            maxLength: adminKeyStatus.maxLength,
            keyPrefix: 'secret-vault',
            onCancel: () => setState(() => _showChangeForm = false),
            onSuccess: () async {
              if (!mounted) return;
              setState(() {
                _showChangeForm = false;
                _adminKeyStatus = widget.controller.vaultAdminKeyStatus;
              });
              _showSnack(
                s.t(
                  '관리자 키를 변경했습니다. 기존 세션은 종료되고 새 세션으로 전환되었습니다.',
                  'Admin key changed. Prior sessions ended and a new session is active.',
                ),
              );
              await _loadData();
            },
          ),
        ],
      );
    }

    return ListView(
      key: const ValueKey('secret-vault-locked'),
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 24),
      children: [
        const Icon(
          Icons.lock_rounded,
          size: 34,
          color: AppColors.teal,
        ),
        const SizedBox(height: 10),
        Text(
          s.t('보관함이 잠겨 있습니다', 'Vault is locked'),
          textAlign: TextAlign.center,
          style: TextStyle(
            fontSize: 14,
            fontWeight: FontWeight.w800,
            color: textColor,
          ),
        ),
        const SizedBox(height: 6),
        Text(
          s.t(
            '관리자 키를 입력해 이 세션 동안만 잠금을 해제하세요. 키는 기기 메모리에만 남습니다.',
            'Enter the admin key to unlock this session only. The key stays in memory on this device.',
          ),
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 12, height: 1.4, color: muted),
        ),
        if (isEnvLocked) ...[
          const SizedBox(height: 12),
          _VaultAdminKeyNoticeBanner(
            key: const ValueKey('secret-vault-env-locked-notice'),
            message: adminKeyStatus.isEnvLocked
                ? _vaultEnvLockedMessage(s)
                : _vaultPrerequisiteMessage(adminKeyStatus, s),
            isDark: isDark,
            icon: Icons.shield_outlined,
          ),
        ],
        const SizedBox(height: 14),
        TextField(
          key: const ValueKey('secret-vault-admin-key-input'),
          controller: _keyController,
          enabled: !_unlocking,
          obscureText: _obscureUnlockKey,
          autocorrect: false,
          enableSuggestions: false,
          maxLength: adminKeyStatus?.maxLength ?? 512,
          onSubmitted: (_) => _unlock(),
          decoration: InputDecoration(
            isDense: true,
            counterText: '',
            labelText: s.t('관리자 키', 'Admin key'),
            border: const OutlineInputBorder(),
            suffixIcon: IconButton(
              key: const ValueKey('secret-vault-admin-key-eye'),
              tooltip: _obscureUnlockKey
                  ? s.t('키 표시', 'Show key')
                  : s.t('키 숨기기', 'Hide key'),
              onPressed: () =>
                  setState(() => _obscureUnlockKey = !_obscureUnlockKey),
              icon: Icon(
                _obscureUnlockKey
                    ? Icons.visibility_outlined
                    : Icons.visibility_off_outlined,
              ),
            ),
          ),
        ),
        if (_unlockError != null) ...[
          const SizedBox(height: 8),
          Text(
            _unlockError!,
            key: const ValueKey('secret-vault-error'),
            style: TextStyle(
              fontSize: 12,
              height: 1.35,
              fontWeight: FontWeight.w600,
              color: isDark ? AppColors.rose : AppColors.roseLightText,
            ),
          ),
        ],
        const SizedBox(height: 12),
        FilledButton(
          key: const ValueKey('secret-vault-unlock-btn'),
          style: FilledButton.styleFrom(
            backgroundColor: AppColors.teal,
            foregroundColor: AppColors.darkOnTeal,
            minimumSize: const Size(48, 48),
          ),
          onPressed: _unlocking ? null : _unlock,
          child: _unlocking
              ? const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : Text(
                  s.t('잠금 해제', 'Unlock'),
                  style: const TextStyle(fontWeight: FontWeight.w700),
                ),
        ),
        if (canChange) ...[
          const SizedBox(height: 6),
          TextButton(
            key: const ValueKey('secret-vault-open-change-btn'),
            style: TextButton.styleFrom(minimumSize: const Size(48, 44)),
            onPressed: _unlocking
                ? null
                : () => setState(() {
                    _unlockError = null;
                    _showChangeForm = true;
                  }),
            child: Text(s.t('관리자 키 변경', 'Change admin key')),
          ),
        ],
      ],
    );
  }

  Widget _buildUnlocked(BuildContext context, AppStrings s, bool isDark) {
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final tealFg = isDark ? AppColors.teal : AppColors.lightTeal;
    return Column(
      children: [
        TabBar(
          controller: _tabs,
          isScrollable: true,
          tabAlignment: TabAlignment.start,
          labelColor: tealFg,
          unselectedLabelColor: muted,
          indicatorColor: AppColors.teal,
          labelStyle: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w800),
          unselectedLabelStyle: const TextStyle(
            fontSize: 12.5,
            fontWeight: FontWeight.w600,
          ),
          tabs: [
            Tab(
              key: const ValueKey('secret-vault-tab-entries'),
              text: s.t('비밀값', 'Secrets'),
            ),
            Tab(
              key: const ValueKey('secret-vault-tab-bot-keys'),
              text: s.t('봇 키', 'Bot keys'),
            ),
            Tab(
              key: const ValueKey('secret-vault-tab-leases'),
              text: s.t('임대', 'Leases'),
            ),
            Tab(
              key: const ValueKey('secret-vault-tab-audit'),
              text: s.t('감사', 'Audit'),
            ),
          ],
        ),
        if (_dataLoading)
          LinearProgressIndicator(
            minHeight: 2,
            color: AppColors.teal,
            backgroundColor: AppColors.teal.withValues(alpha: 0.15),
          ),
        if (_dataError != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(14, 8, 14, 0),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    _dataError!,
                    key: const ValueKey('secret-vault-data-error'),
                    style: TextStyle(
                      fontSize: 11.5,
                      height: 1.3,
                      color: isDark ? AppColors.rose : AppColors.roseLightText,
                    ),
                  ),
                ),
                TextButton(
                  key: const ValueKey('secret-vault-data-retry-btn'),
                  onPressed: () => unawaited(_loadData()),
                  child: Text(s.t('재시도', 'Retry')),
                ),
              ],
            ),
          ),
        Expanded(
          child: TabBarView(
            controller: _tabs,
            children: [
              _buildEntriesTab(s, isDark),
              _buildBotKeysTab(s, isDark),
              _buildLeasesTab(s, isDark),
              _buildAuditTab(s, isDark),
            ],
          ),
        ),
      ],
    );
  }

  Widget _tabHeader(
    AppStrings s,
    String title,
    String buttonLabel,
    Key buttonKey,
    VoidCallback? onPressed,
  ) {
    return Wrap(
      spacing: 8,
      runSpacing: 6,
      alignment: WrapAlignment.spaceBetween,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        Text(
          title,
          style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700),
        ),
        FilledButton.tonalIcon(
          key: buttonKey,
          style: FilledButton.styleFrom(
            minimumSize: const Size(48, 40),
            visualDensity: VisualDensity.compact,
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
          ),
          onPressed: _actionBusy ? null : onPressed,
          icon: const Icon(Icons.add_rounded, size: 16),
          label: Text(buttonLabel, style: const TextStyle(fontSize: 12)),
        ),
      ],
    );
  }

  Widget _emptyTab(AppStrings s, String message, bool isDark) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 28, horizontal: 16),
      child: Text(
        message,
        textAlign: TextAlign.center,
        style: TextStyle(
          fontSize: 12,
          height: 1.4,
          color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
        ),
      ),
    );
  }

  Widget _buildEntriesTab(AppStrings s, bool isDark) {
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    return ListView(
      key: const ValueKey('secret-vault-entries-list'),
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 24),
      children: [
        _tabHeader(
          s,
          s.t('등록된 비밀값 ${_entries.length}개', '${_entries.length} secrets'),
          s.t('추가', 'Add'),
          const ValueKey('secret-vault-add-entry'),
          () => unawaited(_openEntryDialog()),
        ),
        const SizedBox(height: 10),
        if (_entries.isEmpty)
          _emptyTab(
            s,
            s.t(
              '아직 등록된 비밀값이 없습니다. + 추가로 첫 비밀값을 등록하세요.',
              'No secrets yet. Tap Add to store your first secret.',
            ),
            isDark,
          ),
        for (final entry in _entries)
          _EntryCard(
            key: ValueKey('secret-vault-entry-${entry.name}'),
            entry: entry,
            strings: s,
            isDark: isDark,
            muted: muted,
            onRotate: _actionBusy
                ? null
                : () => unawaited(
                    _openEntryDialog(existing: entry, rotateOnly: true),
                  ),
            onEdit: _actionBusy
                ? null
                : () => unawaited(_openEntryDialog(existing: entry)),
            onDelete: _actionBusy
                ? null
                : () => unawaited(_deleteEntry(entry)),
          ),
        if (_adminKeyStatus != null &&
            ((_adminKeyStatus!.isDb && _adminKeyStatus!.canChange) ||
                _adminKeyStatus!.isEnv)) ...[
          const SizedBox(height: 8),
          Divider(
            height: 1,
            color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
          ),
          const SizedBox(height: 12),
          if (_adminKeyStatus!.isDb && _adminKeyStatus!.canChange)
            Align(
              alignment: Alignment.centerLeft,
              child: OutlinedButton.icon(
                key: const ValueKey('secret-vault-unlocked-change-key-btn'),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size(48, 44),
                ),
                onPressed: _actionBusy
                    ? null
                    : () => unawaited(
                        _openChangeAdminKeyDialog(_adminKeyStatus!),
                      ),
                icon: const Icon(Icons.key_rounded, size: 16),
                label: Text(s.t('관리자 키 변경', 'Change admin key')),
              ),
            )
          else if (_adminKeyStatus!.isEnv)
            _VaultAdminKeyNoticeBanner(
              key: const ValueKey('secret-vault-unlocked-env-locked-notice'),
              message: _adminKeyStatus!.isEnvLocked
                  ? _vaultEnvLockedMessage(s)
                  : _vaultPrerequisiteMessage(_adminKeyStatus!, s),
              isDark: isDark,
              icon: Icons.shield_outlined,
            ),
        ],
      ],
    );
  }

  Widget _buildBotKeysTab(AppStrings s, bool isDark) {
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    return ListView(
      key: const ValueKey('secret-vault-bot-keys-list'),
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 24),
      children: [
        _tabHeader(
          s,
          s.t('봇 키 ${_botKeys.length}개', '${_botKeys.length} bot keys'),
          s.t('봇 키 발급', 'Issue key'),
          const ValueKey('secret-vault-add-bot-key'),
          () => unawaited(_addBotKey()),
        ),
        const SizedBox(height: 10),
        if (_botKeys.isEmpty)
          _emptyTab(
            s,
            s.t(
              '발급된 봇 키가 없습니다. 봇 키 발급으로 새 키를 만드세요.',
              'No bot keys yet. Issue a new key for a bot.',
            ),
            isDark,
          ),
        for (final key in _botKeys)
          Container(
            key: ValueKey('secret-vault-bot-key-${key.id}'),
            margin: const EdgeInsets.only(bottom: 10),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: isDark
                  ? Colors.black.withValues(alpha: 0.16)
                  : AppColors.lightBg,
              borderRadius: BorderRadius.circular(AppRadius.md),
              border: Border.all(
                color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
              ),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Wrap(
                  spacing: 6,
                  runSpacing: 4,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    Text(
                      key.label.trim().isEmpty ? key.id : key.label.trim(),
                      style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w800,
                        color: textColor,
                      ),
                    ),
                    _VaultBadge(
                      label: key.isRevoked
                          ? s.t('폐기됨', 'Revoked')
                          : s.t('활성', 'Active'),
                      active: !key.isRevoked,
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                Text(
                  '${s.t('봇', 'Bot')}: ${key.botId.trim().isEmpty ? s.t('미지정', 'Unassigned') : key.botId.trim()}',
                  style: TextStyle(fontSize: 11.5, color: muted),
                ),
                Text(
                  'id: ${key.id}',
                  style: TextStyle(
                    fontSize: 11,
                    fontFamily: 'monospace',
                    color: muted,
                  ),
                ),
                if (key.createdAt.trim().isNotEmpty)
                  Text(
                    s.t('발급: ${key.createdAt}', 'Issued: ${key.createdAt}'),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontSize: 10.5, color: muted),
                  ),
                if (key.lastUsedAt.trim().isNotEmpty)
                  Text(
                    s.t('최근 사용: ${key.lastUsedAt}', 'Last used: ${key.lastUsedAt}'),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontSize: 10.5, color: muted),
                  ),
                if (!key.isRevoked) ...[
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    children: [
                      OutlinedButton(
                        key: ValueKey(
                          'secret-vault-revoke-bot-key-${key.id}',
                        ),
                        style: OutlinedButton.styleFrom(
                          minimumSize: const Size(48, 40),
                          visualDensity: VisualDensity.compact,
                          foregroundColor: isDark
                              ? AppColors.rose
                              : AppColors.roseLightText,
                        ),
                        onPressed: _actionBusy
                            ? null
                            : () => unawaited(_revokeBotKey(key)),
                        child: Text(
                          s.t('폐기', 'Revoke'),
                          style: const TextStyle(fontSize: 12),
                        ),
                      ),
                    ],
                  ),
                ],
              ],
            ),
          ),
      ],
    );
  }

  Widget _buildLeasesTab(AppStrings s, bool isDark) {
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    return ListView(
      key: const ValueKey('secret-vault-leases-list'),
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 24),
      children: [
        _tabHeader(
          s,
          s.t('임대 ${_leases.length}건', '${_leases.length} leases'),
          s.t('새로고침', 'Refresh'),
          const ValueKey('secret-vault-refresh-leases'),
          () => unawaited(_loadData()),
        ),
        const SizedBox(height: 10),
        if (_leases.isEmpty)
          _emptyTab(
            s,
            s.t('진행 중이거나 이전 임대 기록이 없습니다.', 'No leases yet.'),
            isDark,
          ),
        for (final lease in _leases)
          Container(
            key: ValueKey('secret-vault-lease-${lease.id}'),
            margin: const EdgeInsets.only(bottom: 10),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: isDark
                  ? Colors.black.withValues(alpha: 0.16)
                  : AppColors.lightBg,
              borderRadius: BorderRadius.circular(AppRadius.md),
              border: Border.all(
                color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
              ),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Wrap(
                  spacing: 6,
                  runSpacing: 4,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    Text(
                      'vault://${lease.entryName}',
                      style: TextStyle(
                        fontSize: 12.5,
                        fontFamily: 'monospace',
                        fontWeight: FontWeight.w800,
                        color: textColor,
                      ),
                    ),
                    _VaultBadge(
                      label: lease.isActive
                          ? s.t('활성', 'Active')
                          : s.t('폐기됨', 'Revoked'),
                      active: lease.isActive,
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                Text(
                  '${s.t('봇', 'Bot')}: ${lease.botId.trim().isEmpty ? s.t('미지정', 'Unassigned') : lease.botId.trim()} · TTL ${lease.ttlSeconds}s',
                  style: TextStyle(fontSize: 11.5, color: muted),
                ),
                if (lease.reason.trim().isNotEmpty) ...[
                  const SizedBox(height: 6),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 6,
                    ),
                    decoration: BoxDecoration(
                      color: isDark
                          ? AppColors.darkPanel
                          : Colors.white,
                      borderRadius: BorderRadius.circular(AppRadius.sm),
                      border: Border.all(
                        color: isDark
                            ? AppColors.darkBorder
                            : AppColors.lightBorder,
                      ),
                    ),
                    child: Text(
                      s.t(
                        '봇 요청 사유 (미검증): ${lease.reason}',
                        'Bot-provided reason (unverified): ${lease.reason}',
                      ),
                      style: TextStyle(
                        fontSize: 11,
                        height: 1.3,
                        fontStyle: FontStyle.italic,
                        color: muted,
                      ),
                    ),
                  ),
                ],
                if (lease.createdAt.trim().isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text(
                      s.t(
                        '생성: ${lease.createdAt}',
                        'Created: ${lease.createdAt}',
                      ),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 10.5, color: muted),
                    ),
                  ),
                if (lease.isActive) ...[
                  const SizedBox(height: 8),
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    children: [
                      FilledButton.tonal(
                        key: ValueKey(
                          'secret-vault-revoke-lease-${lease.id}',
                        ),
                        style: FilledButton.styleFrom(
                          minimumSize: const Size(48, 40),
                          visualDensity: VisualDensity.compact,
                          backgroundColor: AppColors.rose.withValues(
                            alpha: 0.16,
                          ),
                          foregroundColor: isDark
                              ? AppColors.rose
                              : AppColors.roseLightText,
                        ),
                        onPressed: _busyLeaseIds.contains(lease.id)
                            ? null
                            : () => unawaited(_revokeLease(lease)),
                        child: Text(
                          s.t('폐기', 'Revoke'),
                          style: const TextStyle(fontSize: 12),
                        ),
                      ),
                    ],
                  ),
                ],
              ],
            ),
          ),
      ],
    );
  }

  Widget _buildAuditTab(AppStrings s, bool isDark) {
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    return ListView(
      key: const ValueKey('secret-vault-audit-list'),
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 24),
      children: [
        _tabHeader(
          s,
          s.t('최근 감사 기록 ${_audit.length}건', '${_audit.length} audit entries'),
          s.t('새로고침', 'Refresh'),
          const ValueKey('secret-vault-refresh-audit'),
          () => unawaited(_loadData()),
        ),
        const SizedBox(height: 10),
        if (_audit.isEmpty)
          _emptyTab(
            s,
            s.t('기록된 감사 내역이 없습니다.', 'No audit entries yet.'),
            isDark,
          ),
        for (var i = 0; i < _audit.length; i++)
          _AuditRow(
            key: ValueKey('secret-vault-audit-$i'),
            entry: _audit[i],
            strings: s,
            isDark: isDark,
            muted: muted,
            textColor: textColor,
          ),
      ],
    );
  }
}

class _VaultCodeLine extends StatelessWidget {
  const _VaultCodeLine({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
      decoration: BoxDecoration(
        color: isDark ? AppColors.darkCard : AppColors.lightCard,
        borderRadius: BorderRadius.circular(AppRadius.xs),
        border: Border.all(
          color: AppColors.teal.withValues(alpha: 0.35),
        ),
      ),
      child: Text(
        text,
        style: TextStyle(
          fontSize: 11.5,
          fontFamily: 'monospace',
          fontWeight: FontWeight.w700,
          color: isDark ? AppColors.teal : AppColors.lightTeal,
        ),
      ),
    );
  }
}

class _VaultBadge extends StatelessWidget {
  const _VaultBadge({required this.label, required this.active});

  final String label;
  final bool active;

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final bg = active
        ? AppColors.teal.withValues(alpha: isDark ? 0.16 : 0.12)
        : (isDark ? AppColors.darkPanel : AppColors.lightBg);
    final fg = active
        ? (isDark ? AppColors.teal : AppColors.lightTeal)
        : (isDark ? AppColors.darkMuted : AppColors.lightMuted);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(AppRadius.pill),
        border: Border.all(color: fg.withValues(alpha: 0.35)),
      ),
      child: Text(
        label,
        style: TextStyle(
          fontSize: 10,
          fontWeight: FontWeight.w700,
          color: fg,
        ),
      ),
    );
  }
}

class _EntryCard extends StatelessWidget {
  const _EntryCard({
    super.key,
    required this.entry,
    required this.strings,
    required this.isDark,
    required this.muted,
    required this.onRotate,
    required this.onEdit,
    required this.onDelete,
  });

  final VaultEntry entry;
  final AppStrings strings;
  final bool isDark;
  final Color muted;
  final VoidCallback? onRotate;
  final VoidCallback? onEdit;
  final VoidCallback? onDelete;

  @override
  Widget build(BuildContext context) {
    final s = strings;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    final title = entry.label.trim().isEmpty ? entry.name : entry.label.trim();
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: isDark
            ? Colors.black.withValues(alpha: 0.16)
            : AppColors.lightBg,
        borderRadius: BorderRadius.circular(AppRadius.md),
        border: Border.all(
          color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                title,
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w800,
                  color: textColor,
                ),
              ),
              if (entry.allowProxy)
                _VaultBadge(
                  label: s.t('프록시', 'Proxy'),
                  active: true,
                ),
              if (entry.allowLease)
                _VaultBadge(
                  label: s.t('임대 가능', 'Leaseable'),
                  active: true,
                ),
              if (entry.kind.trim().isNotEmpty)
                _VaultBadge(label: entry.kind.trim(), active: false),
              if (entry.serviceHint.trim().isNotEmpty)
                _VaultBadge(label: entry.serviceHint.trim(), active: true),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            entry.name,
            style: TextStyle(
              fontSize: 11.5,
              fontFamily: 'monospace',
              fontWeight: FontWeight.w600,
              color: muted,
            ),
          ),
          if (entry.hint.trim().isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                s.t('힌트: ${entry.hint}', 'Hint: ${entry.hint}'),
                style: TextStyle(fontSize: 11.5, height: 1.3, color: muted),
              ),
            ),
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(
              entry.allowedBots.isEmpty
                  ? s.t('허용 봇: 전체', 'Allowed bots: all')
                  : s.t(
                      '허용 봇: ${entry.allowedBots.join(', ')}',
                      'Allowed bots: ${entry.allowedBots.join(', ')}',
                    ),
              style: TextStyle(fontSize: 11.5, height: 1.3, color: muted),
            ),
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              OutlinedButton(
                key: ValueKey('secret-vault-rotate-${entry.name}'),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size(48, 40),
                  visualDensity: VisualDensity.compact,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 6,
                  ),
                ),
                onPressed: onRotate,
                child: Text(
                  s.t('회전', 'Rotate'),
                  style: const TextStyle(fontSize: 11.5),
                ),
              ),
              OutlinedButton(
                key: ValueKey('secret-vault-edit-${entry.name}'),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size(48, 40),
                  visualDensity: VisualDensity.compact,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 6,
                  ),
                ),
                onPressed: onEdit,
                child: Text(
                  s.t('ACL 수정', 'Edit ACL'),
                  style: const TextStyle(fontSize: 11.5),
                ),
              ),
              TextButton(
                key: ValueKey('secret-vault-delete-${entry.name}'),
                style: TextButton.styleFrom(
                  minimumSize: const Size(48, 40),
                  visualDensity: VisualDensity.compact,
                  foregroundColor: isDark
                      ? AppColors.rose
                      : AppColors.roseLightText,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 6,
                  ),
                ),
                onPressed: onDelete,
                child: Text(
                  s.t('삭제', 'Delete'),
                  style: const TextStyle(fontSize: 11.5),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _AuditRow extends StatelessWidget {
  const _AuditRow({
    super.key,
    required this.entry,
    required this.strings,
    required this.isDark,
    required this.muted,
    required this.textColor,
  });

  final VaultAuditEntry entry;
  final AppStrings strings;
  final bool isDark;
  final Color muted;
  final Color textColor;

  @override
  Widget build(BuildContext context) {
    final s = strings;
    final parts = <String>[
      if (entry.action.trim().isNotEmpty) entry.action.trim(),
      if (entry.entryName.trim().isNotEmpty) 'vault://${entry.entryName}',
      if (entry.botId.trim().isNotEmpty) s.t('봇 ${entry.botId}', 'bot ${entry.botId}'),
    ];
    return Container(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: isDark ? Colors.black.withValues(alpha: 0.16) : AppColors.lightBg,
        borderRadius: BorderRadius.circular(AppRadius.sm),
        border: Border.all(
          color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                parts.isEmpty ? s.t('기록', 'Event') : parts.join(' · '),
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                  color: textColor,
                ),
              ),
              if (entry.actor.trim().isNotEmpty)
                _VaultBadge(label: entry.actor.trim(), active: false),
            ],
          ),
          if (entry.detail.trim().isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 3),
              child: Text(
                entry.detail.trim(),
                style: TextStyle(fontSize: 11, height: 1.3, color: muted),
              ),
            ),
          if (entry.createdAt.trim().isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 3),
              child: Text(
                entry.createdAt,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 10.5, color: muted),
              ),
            ),
        ],
      ),
    );
  }
}

class _VaultEntryFormResult {
  const _VaultEntryFormResult({
    required this.name,
    required this.value,
    required this.label,
    required this.kind,
    required this.serviceHint,
    required this.hint,
    required this.allowedBots,
    required this.allowProxy,
    required this.allowLease,
  });

  final String name;
  final String value;
  final String label;
  final String kind;
  final String serviceHint;
  final String hint;
  final List<String> allowedBots;
  final bool allowProxy;
  final bool allowLease;
}

class _VaultEntryDialog extends StatefulWidget {
  const _VaultEntryDialog({
    this.existing,
    this.rotateOnly = false,
    required this.strings,
  });

  final VaultEntry? existing;
  final bool rotateOnly;
  final AppStrings strings;

  @override
  State<_VaultEntryDialog> createState() => _VaultEntryDialogState();
}

class _VaultEntryDialogState extends State<_VaultEntryDialog> {
  late final TextEditingController _name;
  late final TextEditingController _value;
  late final TextEditingController _label;
  late final TextEditingController _kind;
  late final TextEditingController _serviceHint;
  late final TextEditingController _hint;
  late final TextEditingController _allowedBots;
  bool _proxy = false;
  bool _lease = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final e = widget.existing;
    _name = TextEditingController(text: e?.name ?? '');
    _value = TextEditingController();
    _label = TextEditingController(text: e?.label ?? '');
    _kind = TextEditingController(text: e?.kind ?? '');
    _serviceHint = TextEditingController(text: e?.serviceHint ?? '');
    _hint = TextEditingController(text: e?.hint ?? '');
    _allowedBots = TextEditingController(text: e?.allowedBots.join(', ') ?? '');
    _proxy = e?.allowProxy ?? false;
    _lease = e?.allowLease ?? false;
  }

  @override
  void dispose() {
    _name.dispose();
    _value.dispose();
    _label.dispose();
    _kind.dispose();
    _serviceHint.dispose();
    _hint.dispose();
    _allowedBots.dispose();
    super.dispose();
  }

  void _submit() {
    final s = widget.strings;
    final existing = widget.existing;
    final name = existing?.name ?? _name.text.trim();
    final value = _value.text;
    if (existing == null && name.isEmpty) {
      setState(
        () => _error = s.t('이름을 입력해 주세요.', 'Enter a name.'),
      );
      return;
    }
    if (widget.rotateOnly && value.trim().isEmpty) {
      setState(
        () => _error = s.t('새 비밀값을 입력해 주세요.', 'Enter the new value.'),
      );
      return;
    }
    if (existing == null && value.isEmpty) {
      setState(
        () => _error = s.t('비밀값을 입력해 주세요.', 'Enter the secret value.'),
      );
      return;
    }
    final bots = _allowedBots.text
        .split(RegExp(r'[,\n]'))
        .map((entry) => entry.trim())
        .where((entry) => entry.isNotEmpty)
        .toList(growable: false);
    Navigator.of(context).pop(
      _VaultEntryFormResult(
        name: name,
        value: value,
        label: _label.text.trim(),
        kind: _kind.text.trim(),
        serviceHint: _serviceHint.text.trim(),
        hint: _hint.text.trim(),
        allowedBots: bots,
        allowProxy: _proxy,
        allowLease: _lease,
      ),
    );
  }

  InputDecoration _dec(String label) => InputDecoration(
    isDense: true,
    counterText: '',
    labelText: label,
    border: const OutlineInputBorder(),
  );

  @override
  Widget build(BuildContext context) {
    final s = widget.strings;
    final existing = widget.existing;
    final rotateOnly = widget.rotateOnly;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    return AlertDialog(
      key: const ValueKey('secret-vault-entry-dialog'),
      scrollable: true,
      insetPadding: const EdgeInsets.symmetric(horizontal: 18, vertical: 24),
      title: Text(
        existing == null
            ? s.t('비밀값 추가', 'Add secret')
            : rotateOnly
            ? s.t('비밀값 회전', 'Rotate secret')
            : s.t('비밀값 수정', 'Edit secret'),
        style: const TextStyle(fontWeight: FontWeight.w800),
      ),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (existing == null) ...[
            TextField(
              key: const ValueKey('secret-vault-entry-name-input'),
              controller: _name,
              maxLength: 120,
              decoration: _dec(
                s.t('이름 (예: stripe_key)', 'Name (e.g. stripe_key)'),
              ),
            ),
            const SizedBox(height: 8),
          ] else
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(
                existing.name,
                style: TextStyle(
                  fontSize: 12,
                  fontFamily: 'monospace',
                  fontWeight: FontWeight.w700,
                  color: isDark ? AppColors.teal : AppColors.lightTeal,
                ),
              ),
            ),
          TextField(
            key: ValueKey(
              rotateOnly
                  ? 'secret-vault-rotate-value-input'
                  : 'secret-vault-entry-value-input',
            ),
            controller: _value,
            obscureText: true,
            maxLines: 1,
            maxLength: 4000,
            decoration: _dec(
              rotateOnly
                  ? s.t('새 비밀값', 'New secret value')
                  : existing == null
                  ? s.t('비밀값', 'Secret value')
                  : s.t(
                      '새 비밀값 (비워두면 유지)',
                      'New value (leave blank to keep)',
                    ),
            ),
          ),
          if (!rotateOnly) ...[
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('secret-vault-entry-label-input'),
              controller: _label,
              maxLength: 160,
              decoration: _dec(s.t('표시 이름', 'Label')),
            ),
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('secret-vault-entry-kind-input'),
              controller: _kind,
              maxLength: 60,
              decoration: _dec(s.t('종류 (api_key 등)', 'Kind (api_key etc.)')),
            ),
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('secret-vault-entry-service-hint-input'),
              controller: _serviceHint,
              maxLength: 120,
              decoration: _dec(s.t('서비스 힌트', 'Service hint')),
            ),
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('secret-vault-entry-hint-input'),
              controller: _hint,
              maxLength: 200,
              decoration: _dec(s.t('힌트', 'Hint')),
            ),
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('secret-vault-entry-allowed-bots-input'),
              controller: _allowedBots,
              maxLength: 300,
              decoration: _dec(
                s.t(
                  '허용 봇 (쉼표로 구분, 비우면 전체)',
                  'Allowed bots (comma separated, blank = all)',
                ),
              ),
            ),
            const SizedBox(height: 4),
            Row(
              children: [
                Expanded(
                  child: Text(
                    s.t('프록시 허용', 'Allow proxy'),
                    style: const TextStyle(fontSize: 12.5),
                  ),
                ),
                Switch(
                  key: const ValueKey('secret-vault-entry-proxy-switch'),
                  value: _proxy,
                  onChanged: (value) => setState(() => _proxy = value),
                ),
              ],
            ),
            Row(
              children: [
                Expanded(
                  child: Text(
                    s.t('1회성 임대 허용', 'Allow one-time lease'),
                    style: const TextStyle(fontSize: 12.5),
                  ),
                ),
                Switch(
                  key: const ValueKey('secret-vault-entry-lease-switch'),
                  value: _lease,
                  onChanged: (value) => setState(() => _lease = value),
                ),
              ],
            ),
          ],
          if (_error != null) ...[
            const SizedBox(height: 8),
            Text(
              _error!,
              key: const ValueKey('secret-vault-entry-dialog-error'),
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w600,
                color: isDark ? AppColors.rose : AppColors.roseLightText,
              ),
            ),
          ],
        ],
      ),
      actions: [
        TextButton(
          key: const ValueKey('secret-vault-entry-cancel'),
          onPressed: () => Navigator.of(context).pop(),
          child: Text(s.t('취소', 'Cancel')),
        ),
        FilledButton(
          key: const ValueKey('secret-vault-entry-save'),
          style: FilledButton.styleFrom(
            backgroundColor: AppColors.teal,
            foregroundColor: AppColors.darkOnTeal,
            minimumSize: const Size(48, 44),
          ),
          onPressed: _submit,
          child: Text(
            existing == null
                ? s.t('추가', 'Add')
                : rotateOnly
                ? s.t('회전', 'Rotate')
                : s.t('저장', 'Save'),
          ),
        ),
      ],
    );
  }
}

class _VaultBotKeyFormResult {
  const _VaultBotKeyFormResult({required this.label, required this.botId});

  final String label;
  final String botId;
}

class _VaultBotKeyDialog extends StatefulWidget {
  const _VaultBotKeyDialog({required this.strings});

  final AppStrings strings;

  @override
  State<_VaultBotKeyDialog> createState() => _VaultBotKeyDialogState();
}

class _VaultBotKeyDialogState extends State<_VaultBotKeyDialog> {
  final TextEditingController _label = TextEditingController();
  final TextEditingController _botId = TextEditingController();

  @override
  void dispose() {
    _label.dispose();
    _botId.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.strings;
    return AlertDialog(
      key: const ValueKey('secret-vault-bot-key-dialog'),
      scrollable: true,
      insetPadding: const EdgeInsets.symmetric(horizontal: 18, vertical: 24),
      title: Text(
        s.t('봇 키 발급', 'Issue bot key'),
        style: const TextStyle(fontWeight: FontWeight.w800),
      ),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          TextField(
            key: const ValueKey('secret-vault-bot-key-label-input'),
            controller: _label,
            maxLength: 160,
            decoration: InputDecoration(
              isDense: true,
              counterText: '',
              labelText: s.t('키 이름', 'Key label'),
              border: const OutlineInputBorder(),
            ),
          ),
          const SizedBox(height: 8),
          TextField(
            key: const ValueKey('secret-vault-bot-key-bot-input'),
            controller: _botId,
            maxLength: 120,
            decoration: InputDecoration(
              isDense: true,
              counterText: '',
              labelText: s.t('봇 ID (선택)', 'Bot ID (optional)'),
              border: const OutlineInputBorder(),
            ),
          ),
        ],
      ),
      actions: [
        TextButton(
          key: const ValueKey('secret-vault-bot-key-cancel'),
          onPressed: () => Navigator.of(context).pop(),
          child: Text(s.t('취소', 'Cancel')),
        ),
        FilledButton(
          key: const ValueKey('secret-vault-bot-key-save'),
          style: FilledButton.styleFrom(
            backgroundColor: AppColors.teal,
            foregroundColor: AppColors.darkOnTeal,
            minimumSize: const Size(48, 44),
          ),
          onPressed: () => Navigator.of(context).pop(
            _VaultBotKeyFormResult(
              label: _label.text.trim(),
              botId: _botId.text.trim(),
            ),
          ),
          child: Text(s.t('발급', 'Issue')),
        ),
      ],
    );
  }
}
