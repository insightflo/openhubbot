part of '../secret_vault_sheet.dart';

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

