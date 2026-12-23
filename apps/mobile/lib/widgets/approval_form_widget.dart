import 'package:flutter/material.dart';

import '../l10n/app_strings.dart';

export '../screens/secret_vault_sheet.dart' show promptVaultAdminUnlock;

import '../models/hub_models.dart';
import '../theme/app_theme.dart';

/// Callback signature used by [ApprovalFormWidget] to send a decision with
/// whichever interactive payload the user filled in.
typedef ApprovalFormDecideCallback =
    Future<void> Function({
      required String decision,
      String? note,
      String? selectedOption,
      List<String>? selectedOptions,
      String? otherText,
      Map<String, dynamic>? answers,
    });

/// Interactive approval form for Mode B (multi-select / allow-other options)
/// and Mode C (typed field schemas), plus the approved read-only summary.
///
/// The widget is intentionally compact and overflow-proof at 360x640 with a
/// 1.3x text scale. All mutable form state lives in [draft] (owned by
/// [HubController]) so live SSE/snapshot rebuilds never wipe user input.
class ApprovalFormWidget extends StatefulWidget {
  const ApprovalFormWidget({
    super.key,
    required this.approval,
    required this.draft,
    required this.onDecide,
    this.onRevise,
    this.submitting = false,
    this.onDraftChanged,
    this.strings,
    this.onRequestVaultUnlock,
  });

  final HumanApproval approval;
  final ApprovalFormDraft draft;
  final ApprovalFormDecideCallback onDecide;
  final VoidCallback? onRevise;
  final bool submitting;
  final VoidCallback? onDraftChanged;
  final AppStrings? strings;

  /// Called before deciding a vault-gated approval (`type:"secret"` fields or
  /// `vault_lease`). Returning `false` cancels submission.
  final Future<bool> Function()? onRequestVaultUnlock;

  @override
  State<ApprovalFormWidget> createState() => _ApprovalFormWidgetState();
}

class _ApprovalFormWidgetState extends State<ApprovalFormWidget> {
  final Map<String, TextEditingController> _fieldControllers =
      <String, TextEditingController>{};
  final Map<String, TextEditingController> _fieldOtherControllers =
      <String, TextEditingController>{};

  /// Transient controllers for `type:"secret"` inputs. Secret text NEVER
  /// enters the controller-owned [ApprovalFormDraft] and is cleared on submit.
  final Map<String, TextEditingController> _secretControllers =
      <String, TextEditingController>{};
  final Map<String, bool> _secretRevealed = <String, bool>{};
  final Map<String, bool> _secretPem = <String, bool>{};
  TextEditingController? _otherController;
  final Map<String, String> _errors = <String, String>{};

  String get _prefix => 'approval-form-${widget.approval.id}';

  @override
  void initState() {
    super.initState();
    _initControllers();
  }

  @override
  void didUpdateWidget(covariant ApprovalFormWidget oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.approval.id != widget.approval.id ||
        !identical(oldWidget.draft, widget.draft) ||
        oldWidget.approval.fields.length != widget.approval.fields.length) {
      _disposeControllers();
      _errors.clear();
      _initControllers();
    }
  }

  @override
  void dispose() {
    _disposeControllers();
    super.dispose();
  }

  void _disposeControllers() {
    for (final controller in _fieldControllers.values) {
      controller.dispose();
    }
    _fieldControllers.clear();
    for (final controller in _fieldOtherControllers.values) {
      controller.dispose();
    }
    _fieldOtherControllers.clear();
    for (final controller in _secretControllers.values) {
      controller.dispose();
    }
    _secretControllers.clear();
    _secretRevealed.clear();
    _secretPem.clear();
    _otherController?.dispose();
    _otherController = null;
  }

  void _initControllers() {
    final draft = widget.draft;
    // Apply defaults once for fields without a stored answer.
    for (final field in widget.approval.fields) {
      final type = field.normalizedType;
      if (type == 'secret') {
        _secretControllers[field.id] = TextEditingController();
        _secretRevealed[field.id] = false;
        _secretPem[field.id] = false;
        continue;
      }
      if (!draft.answers.containsKey(field.id)) {
        if (type == 'toggle') {
          draft.answers[field.id] = _defaultBool(field.defaultValue);
        } else if (field.defaultValue != null) {
          draft.answers[field.id] = _defaultValueFor(field);
        }
      }
      if (type == 'text' ||
          type == 'textarea' ||
          type == 'number') {
        final raw = draft.answers[field.id];
        final text = raw == null ? '' : raw.toString();
        _fieldControllers[field.id] = TextEditingController(text: text)
          ..addListener(() {
            final value = _fieldControllers[field.id]?.text ?? '';
            draft.answers[field.id] = value;
            _errors.remove(field.id);
            widget.onDraftChanged?.call();
          });
      }
    }
    if (draft.otherEnabled) {
      _otherController = TextEditingController(text: draft.otherText)
        ..addListener(() {
          draft.otherText = _otherController?.text ?? '';
          _errors.remove('__mode_b__');
          widget.onDraftChanged?.call();
        });
    } else {
      _otherController = TextEditingController(text: draft.otherText)
        ..addListener(() {
          draft.otherText = _otherController?.text ?? '';
          widget.onDraftChanged?.call();
        });
    }
    for (final field in widget.approval.fields) {
      if (!field.allowOther) continue;
      final initial = draft.fieldOtherText[field.id] ?? '';
      _fieldOtherControllers[field.id] =
          TextEditingController(text: initial)
            ..addListener(() {
              draft.fieldOtherText[field.id] =
                  _fieldOtherControllers[field.id]?.text ?? '';
              _errors.remove(field.id);
              widget.onDraftChanged?.call();
            });
    }
  }

  bool _defaultBool(Object? raw) {
    if (raw is bool) return raw;
    if (raw is num) return raw != 0;
    if (raw is String) return raw.trim().toLowerCase() == 'true';
    return false;
  }

  Object? _defaultValueFor(ApprovalField field) {
    final raw = field.defaultValue;
    switch (field.normalizedType) {
      case 'multi_select':
        if (raw is List) {
          return raw.map((e) => e.toString()).toList();
        }
        return <String>[raw.toString()];
      case 'number':
        return raw.toString();
      case 'single_select':
      case 'text':
      case 'textarea':
      case 'date':
      case 'time':
        return raw.toString();
      default:
        return raw;
    }
  }

  void _touch() {
    widget.onDraftChanged?.call();
    if (mounted) setState(() {});
  }

  bool get _canSubmitModeB {
    final multi = widget.approval.multiSelect;
    final allowOther = widget.approval.allowOther;
    final draft = widget.draft;
    if (multi) {
      if (draft.selectedOptions.isNotEmpty) return true;
      return allowOther &&
          draft.otherEnabled &&
          draft.otherText.trim().isNotEmpty;
    }
    if (allowOther && draft.otherEnabled) {
      return draft.otherText.trim().isNotEmpty;
    }
    return (draft.selectedOption?.trim() ?? '').isNotEmpty;
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.strings ?? AppStrings.of(context);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final approval = widget.approval;
    final status = approval.status.trim().toLowerCase();
    final Widget content;
    if (!approval.isPending &&
        (status == 'approved' || status == 'approve') &&
        approval.answers != null) {
      content = _buildReadOnlySummary(s, isDark);
    } else if (approval.fields.isNotEmpty) {
      content = _buildFieldsMode(s, isDark);
    } else if (approval.vaultLease != null &&
        approval.options.isEmpty &&
        !approval.multiSelect &&
        !approval.allowOther) {
      content = _buildVaultLeaseDecision(s, isDark);
    } else {
      content = _buildOptionsMode(s, isDark);
    }
    if (approval.vaultLease != null) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          _buildVaultLeaseHeader(s, isDark),
          const SizedBox(height: 9),
          content,
        ],
      );
    }
    return content;
  }

  // ---------------------------------------------------------------------------
  // Vault lease (`vault_lease`) + secret field helpers
  // ---------------------------------------------------------------------------

  Future<bool> _ensureVaultAccess() async {
    if (!widget.approval.requiresVaultAdmin) return true;
    final callback = widget.onRequestVaultUnlock;
    if (callback == null) return true;
    try {
      return await callback();
    } catch (_) {
      return false;
    }
  }

  Widget _buildVaultLeaseHeader(AppStrings s, bool isDark) {
    final meta = widget.approval.vaultLease;
    if (meta == null) return const SizedBox.shrink();
    final tealFg = isDark ? AppColors.teal : AppColors.lightTeal;
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    final ttlText = s.t('${meta.ttlSeconds}초', '${meta.ttlSeconds}s');
    final reason = meta.reason.trim().isEmpty ? '-' : meta.reason.trim();
    return Container(
      key: ValueKey('$_prefix-vault-lease'),
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: AppColors.teal.withValues(alpha: isDark ? 0.10 : 0.08),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: AppColors.teal.withValues(alpha: 0.55),
          width: 0.9,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Icon(Icons.lock_rounded, size: 16, color: tealFg),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  s.t(
                    '🔐 볼트 1회성 임대 요청',
                    '🔐 One-time vault lease request',
                  ),
                  style: TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w800,
                    height: 1.25,
                    color: tealFg,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Wrap(
            spacing: 8,
            runSpacing: 4,
            children: [
              Text(
                'vault://${meta.entryName}',
                key: ValueKey('$_prefix-vault-lease-entry'),
                style: TextStyle(
                  fontSize: 11.5,
                  fontFamily: 'monospace',
                  fontWeight: FontWeight.w700,
                  color: textColor,
                ),
              ),
              Text(
                s.t('봇 ${meta.botId}', 'bot ${meta.botId}'),
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w600,
                  color: muted,
                ),
              ),
              Text(
                'TTL $ttlText',
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w600,
                  color: muted,
                ),
              ),
            ],
          ),
          const SizedBox(height: 7),
          Container(
            key: ValueKey('$_prefix-vault-lease-reason'),
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
            decoration: BoxDecoration(
              color: isDark ? AppColors.darkPanel : Colors.white,
              borderRadius: BorderRadius.circular(8),
              border: Border.all(
                color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
              ),
            ),
            child: Text(
              s.t(
                '봇 요청 사유 (미검증): $reason',
                'Bot-provided reason (unverified): $reason',
              ),
              style: TextStyle(
                fontSize: 11,
                height: 1.3,
                fontStyle: FontStyle.italic,
                color: muted,
              ),
            ),
          ),
          const SizedBox(height: 6),
          Text(
            s.t(
              '⚠️ 승인 시 봇이 이 비밀값을 1회 평문으로 사용하며, 즉시 만료됩니다.',
              '⚠️ Approving grants one-time plaintext access to this bot and expires immediately.',
            ),
            style: TextStyle(
              fontSize: 10.5,
              height: 1.3,
              fontWeight: FontWeight.w600,
              color: muted,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildVaultLeaseDecision(AppStrings s, bool isDark) {
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(
          s.t(
            '이 임대는 잠금 해제된 Vault 관리자 세션에서만 승인할 수 있습니다.',
            'This lease can only be approved with an unlocked Vault admin session.',
          ),
          style: TextStyle(fontSize: 10.5, height: 1.3, color: muted),
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 6,
          runSpacing: 6,
          children: [
            FilledButton(
              key: ValueKey('$_prefix-approve'),
              style: FilledButton.styleFrom(
                backgroundColor: AppColors.teal,
                foregroundColor: AppColors.darkOnTeal,
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
              ),
              onPressed: widget.submitting
                  ? null
                  : () async {
                      if (!await _ensureVaultAccess()) return;
                      await widget.onDecide(decision: 'approved');
                    },
              child: Text(
                s.t('제출 / 승인', 'Submit / Approve'),
                style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
              ),
            ),
            OutlinedButton(
              key: ValueKey('$_prefix-reject'),
              style: OutlinedButton.styleFrom(
                foregroundColor: isDark
                    ? AppColors.rose
                    : AppColors.roseLightText,
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
              ),
              onPressed: widget.submitting
                  ? null
                  : () => widget.onDecide(decision: 'rejected'),
              child: Text(
                s.t('반려', 'Reject'),
                style: const TextStyle(fontSize: 12),
              ),
            ),
            OutlinedButton(
              key: ValueKey('$_prefix-revise'),
              style: OutlinedButton.styleFrom(
                foregroundColor: isDark
                    ? AppColors.teal
                    : AppColors.lightTeal,
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
              ),
              onPressed: widget.submitting
                  ? null
                  : () {
                      if (widget.onRevise != null) {
                        widget.onRevise!.call();
                      } else {
                        widget.onDecide(decision: 'revised');
                      }
                    },
              child: Text(
                s.t('수정 요청', 'Revise'),
                style: const TextStyle(fontSize: 12),
              ),
            ),
          ],
        ),
      ],
    );
  }

  Widget _buildSecretField(
    AppStrings s,
    bool isDark,
    ApprovalField field,
    Widget errorWidget,
    Widget descriptionWidget,
  ) {
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final tealFg = isDark ? AppColors.teal : AppColors.lightTeal;
    final vaultName = (field.vaultName ?? '').trim().isNotEmpty
        ? field.vaultName!.trim()
        : field.id;
    final service = (field.serviceHint ?? '').trim();
    final kind = (field.vaultKind ?? '').trim();
    final revealed = _secretRevealed[field.id] ?? false;
    final pem = _secretPem[field.id] ?? false;
    final obscure = !revealed && !pem;
    final label = field.label.trim().isEmpty ? field.id : field.label.trim();
    return Container(
      key: ValueKey('$_prefix-field-${field.id}'),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Container(
            key: ValueKey('$_prefix-secret-target-${field.id}'),
            width: double.infinity,
            padding: const EdgeInsets.all(8),
            decoration: BoxDecoration(
              color: AppColors.teal.withValues(alpha: isDark ? 0.10 : 0.08),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(
                color: AppColors.teal.withValues(alpha: 0.45),
                width: 0.9,
              ),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  crossAxisAlignment: CrossAxisAlignment.center,
                  children: [
                    Icon(Icons.lock_rounded, size: 15, color: tealFg),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        s.t(
                          '보관 대상 · vault://$vaultName',
                          'Stored at · vault://$vaultName',
                        ),
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w800,
                          height: 1.25,
                          color: tealFg,
                        ),
                      ),
                    ),
                  ],
                ),
                if (service.isNotEmpty || kind.isNotEmpty) ...[
                  const SizedBox(height: 5),
                  Wrap(
                    spacing: 6,
                    runSpacing: 4,
                    children: [
                      if (kind.isNotEmpty)
                        _SecretBadge(label: kind, isDark: isDark),
                      if (service.isNotEmpty)
                        _SecretBadge(label: service, isDark: isDark),
                    ],
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 3,
            runSpacing: 2,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                label,
                style: TextStyle(
                  fontSize: 12.5,
                  height: 1.25,
                  fontWeight: FontWeight.w700,
                  color: textColor,
                ),
              ),
              if (field.required)
                Text(
                  '*',
                  style: TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w800,
                    color: isDark ? AppColors.rose : AppColors.roseLightText,
                  ),
                ),
            ],
          ),
          descriptionWidget,
          const SizedBox(height: 5),
          TextField(
            key: ValueKey('$_prefix-field-${field.id}-input'),
            controller: _secretControllers[field.id],
            enabled: !widget.submitting,
            obscureText: obscure,
            minLines: pem ? 3 : 1,
            maxLines: pem ? 6 : 1,
            maxLength: pem ? 4000 : 400,
            autocorrect: false,
            enableSuggestions: false,
            style: TextStyle(
              fontSize: 12.5,
              color: textColor,
              fontFamily: pem ? 'monospace' : null,
            ),
            decoration: InputDecoration(
              isDense: true,
              counterText: '',
              hintText: field.placeholder.trim().isEmpty
                  ? null
                  : field.placeholder.trim(),
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(10),
              ),
              suffixIcon: IconButton(
                key: ValueKey('$_prefix-field-${field.id}-eye'),
                tooltip: revealed
                    ? s.t('숨기기', 'Hide')
                    : s.t('표시', 'Show'),
                onPressed: widget.submitting
                    ? null
                    : () => setState(
                        () => _secretRevealed[field.id] = !revealed,
                      ),
                icon: Icon(
                  obscure
                      ? Icons.visibility_outlined
                      : Icons.visibility_off_outlined,
                  size: 18,
                ),
              ),
            ),
            onChanged: (_) {
              _errors.remove(field.id);
              if (mounted) setState(() {});
            },
          ),
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              TextButton.icon(
                key: ValueKey('$_prefix-field-${field.id}-pem-toggle'),
                style: TextButton.styleFrom(
                  minimumSize: const Size(48, 40),
                  visualDensity: VisualDensity.compact,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 4,
                  ),
                ),
                onPressed: widget.submitting
                    ? null
                    : () => setState(() => _secretPem[field.id] = !pem),
                icon: Icon(
                  pem ? Icons.notes_rounded : Icons.short_text_rounded,
                  size: 15,
                ),
                label: Text(
                  s.t('PEM 여러 줄', 'Multi-line PEM'),
                  style: const TextStyle(fontSize: 11),
                ),
              ),
              Text(
                s.t(
                  '비밀값은 화면에 남지 않고 제출 시 비워집니다.',
                  'Secret text is cleared on submit.',
                ),
                style: TextStyle(fontSize: 10.5, color: muted),
              ),
            ],
          ),
          errorWidget,
        ],
      ),
    );
  }

  // ---------------------------------------------------------------------------
  // Read-only summary
  // ---------------------------------------------------------------------------

  Widget _buildReadOnlySummary(AppStrings s, bool isDark) {
    final approval = widget.approval;
    final entries = <MapEntry<String, dynamic>>[];
    final selected = approval.selectedOption?.trim() ?? '';
    final answers = approval.answers ?? const <String, dynamic>{};
    final fields = approval.fields;
    final secretFieldIds = fields
        .where((field) => field.normalizedType == 'secret')
        .map((field) => field.id)
        .toSet();
    String? vaultRefName;
    String normalizeVaultName(String raw) {
      var value = raw.trim();
      if (value.startsWith('vault://')) {
        value = value.substring('vault://'.length);
      }
      return value.trim();
    }

    final rawVaultRef = answers['vault_ref'];
    if (rawVaultRef is String && rawVaultRef.trim().isNotEmpty) {
      vaultRefName = normalizeVaultName(rawVaultRef);
    }
    if (vaultRefName == null) {
      for (final fieldId in secretFieldIds) {
        final rawAnswer = answers[fieldId];
        if (rawAnswer is Map) {
          final nested = rawAnswer['vault_ref']?.toString().trim() ?? '';
          if (nested.isNotEmpty) {
            vaultRefName = normalizeVaultName(nested);
            break;
          }
        }
      }
    }
    final hasVaultSave =
        vaultRefName != null ||
        approval.hasSecretFields ||
        answers['stored'] == true;
    if (vaultRefName == null || vaultRefName.isEmpty) {
      final secretField = fields.where((f) => f.normalizedType == 'secret');
      if (secretField.isNotEmpty) {
        final first = secretField.first;
        final candidate = (first.vaultName ?? '').trim().isNotEmpty
            ? first.vaultName!.trim()
            : first.id;
        vaultRefName = normalizeVaultName(candidate);
      } else if (answers['stored'] == true) {
        vaultRefName = 'vault';
      }
    }
    if (fields.isNotEmpty) {
      final hasSelectedOptionField =
          fields.any((field) => field.id == 'selected_option');
      if (selected.isNotEmpty &&
          !hasSelectedOptionField &&
          !answers.containsKey('selected_option')) {
        entries.add(MapEntry<String, dynamic>('__selected_option__', selected));
      }
      for (final field in fields) {
        if (secretFieldIds.contains(field.id)) continue;
        if (answers.containsKey(field.id)) {
          entries.add(MapEntry<String, dynamic>(field.id, answers[field.id]));
        }
      }
      for (final entry in answers.entries) {
        if (fields.any((field) => field.id == entry.key)) continue;
        if (entry.key == 'vault_ref' || entry.key == 'stored') continue;
        entries.add(entry);
      }
    } else {
      final hasAnswerSelection =
          answers.containsKey('selected_options') ||
          answers.containsKey('other_text');
      if (selected.isNotEmpty && !hasAnswerSelection) {
        entries.add(MapEntry<String, dynamic>('__selected_option__', selected));
      }
      for (final entry in answers.entries) {
        if (entry.key == 'selected_option') {
          final value = _formatSummaryValue(s, entry.value);
          if (selected.isNotEmpty || value == '-') continue;
          entries.add(entry);
          continue;
        }
        if (entry.key == 'selected_options') {
          final raw = entry.value;
          final values = raw is List
              ? raw
                  .map((item) => item?.toString().trim() ?? '')
                  .where((item) => item.isNotEmpty)
                  .toList()
              : const <String>[];
          if (values.isEmpty) continue;
          entries.add(MapEntry<String, dynamic>('selected_options', values));
          continue;
        }
        if (entry.key == 'other_text') {
          final value = entry.value?.toString().trim() ?? '';
          if (value.isEmpty) continue;
          entries.add(MapEntry<String, dynamic>('other_text', value));
          continue;
        }
        entries.add(entry);
      }
      entries.removeWhere(
        (entry) =>
            entry.key == 'vault_ref' ||
            entry.key == 'stored' ||
            secretFieldIds.contains(entry.key),
      );
    }
    final border = AppColors.teal.withValues(alpha: 0.50);
    final bg = isDark ? AppColors.darkCard : AppColors.lightCard;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    return Container(
      key: ValueKey('$_prefix-summary'),
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: border, width: 0.9),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            children: [
              const Icon(
                Icons.check_circle_rounded,
                size: 16,
                color: AppColors.teal,
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  s.t('제출된 답변', 'Submitted answers'),
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w800,
                    color: textColor,
                  ),
                ),
              ),
            ],
          ),
          if (hasVaultSave) ...[
            const SizedBox(height: 6),
            Container(
              key: ValueKey('$_prefix-vault-stored'),
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
              decoration: BoxDecoration(
                color: AppColors.teal.withValues(alpha: isDark ? 0.12 : 0.09),
                borderRadius: BorderRadius.circular(8),
                border: Border.all(
                  color: AppColors.teal.withValues(alpha: 0.45),
                  width: 0.8,
                ),
              ),
              child: Text(
                '🔒 볼트 저장됨 (vault://$vaultRefName)',
                style: TextStyle(
                  fontSize: 12,
                  height: 1.3,
                  fontWeight: FontWeight.w800,
                  color: isDark ? AppColors.teal : AppColors.lightTeal,
                ),
              ),
            ),
          ],
          const SizedBox(height: 6),
          for (final entry in entries) ...[
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    _labelForKey(s, entry.key),
                    style: TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w700,
                      color: muted,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    _formatSummaryValue(s, entry.value),
                    style: TextStyle(
                      fontSize: 12,
                      height: 1.3,
                      fontWeight: FontWeight.w600,
                      color: textColor,
                    ),
                  ),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  String _labelForKey(AppStrings s, String key) {
    for (final field in widget.approval.fields) {
      if (field.id == key) {
        return field.label.trim().isEmpty ? field.id : field.label.trim();
      }
    }
    if (key == '__selected_option__' || key == 'selected_option') {
      return s.t('선택 항목', 'Selected option');
    }
    if (key == 'selected_options') return s.t('선택 항목', 'Selected options');
    if (key == 'other_text') return s.t('직접 입력', 'Direct input');
    return key;
  }

  String _formatSummaryValue(AppStrings s, Object? value) {
    if (value == null) return '-';
    if (value is List) {
      final parts = value
          .map((entry) => entry.toString().trim())
          .where((entry) => entry.isNotEmpty)
          .toList();
      return parts.isEmpty ? '-' : parts.join(', ');
    }
    if (value is bool) return value ? s.t('예', 'Yes') : s.t('아니오', 'No');
    final text = value.toString().trim();
    return text.isEmpty ? '-' : text;
  }

  // ---------------------------------------------------------------------------
  // Mode B: option chips + multi-select / allow-other
  // ---------------------------------------------------------------------------

  Widget _buildOptionsMode(AppStrings s, bool isDark) {
    final approval = widget.approval;
    final draft = widget.draft;
    final multi = approval.multiSelect;
    final allowOther = approval.allowOther;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final optionItems = <Widget>[];
    for (var i = 0; i < approval.options.length; i++) {
      final option = approval.options[i];
      final selected = multi
          ? draft.selectedOptions.contains(option)
          : (draft.selectedOption ?? '') == option;
      final onSelected = widget.submitting
          ? null
          : (bool value) {
              if (multi) {
                if (value) {
                  draft.selectedOptions.add(option);
                } else {
                  draft.selectedOptions.remove(option);
                }
              } else if (value) {
                draft.selectedOption = option;
                draft.otherEnabled = false;
              } else if (draft.selectedOption == option) {
                draft.selectedOption = null;
              }
              _errors.remove('__mode_b__');
              _touch();
            };
      final label = _chipLabel(option, selected, isDark);
      optionItems.add(
        multi
            ? FilterChip(
                key: ValueKey('$_prefix-chip-$i'),
                label: label,
                selected: selected,
                selectedColor: AppColors.teal,
                checkmarkColor: AppColors.darkOnTeal,
                onSelected: onSelected,
              )
            : ChoiceChip(
                key: ValueKey('$_prefix-chip-$i'),
                label: label,
                selected: selected,
                selectedColor: AppColors.teal,
                onSelected: onSelected,
              ),
      );
    }
    if (allowOther) {
      final otherSelected = draft.otherEnabled;
      final otherOnSelected = widget.submitting
          ? null
          : (bool value) {
              if (multi) {
                draft.otherEnabled = value;
              } else {
                draft.otherEnabled = value;
                if (value) {
                  draft.selectedOption = null;
                }
              }
              _errors.remove('__mode_b__');
              _touch();
            };
      optionItems.add(
        multi
            ? FilterChip(
                key: ValueKey('$_prefix-other-chip'),
                label: _chipLabel(
                  s.t('기타 (직접 입력)', 'Other (type it)'),
                  otherSelected,
                  isDark,
                ),
                selected: otherSelected,
                selectedColor: AppColors.teal,
                checkmarkColor: AppColors.darkOnTeal,
                onSelected: otherOnSelected,
              )
            : ChoiceChip(
                key: ValueKey('$_prefix-other-chip'),
                label: _chipLabel(
                  s.t('기타 (직접 입력)', 'Other (type it)'),
                  otherSelected,
                  isDark,
                ),
                selected: otherSelected,
                selectedColor: AppColors.teal,
                onSelected: otherOnSelected,
              ),
      );
    }

    final error = _errors['__mode_b__'];
    final otherEmpty = draft.otherEnabled && draft.otherText.trim().isEmpty;
    final ready = _canSubmitModeB;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        Wrap(spacing: 6, runSpacing: 6, children: optionItems),
        if (draft.otherEnabled) ...[
          const SizedBox(height: 8),
          TextField(
            key: ValueKey('$_prefix-other-input'),
            controller: _otherController,
            enabled: !widget.submitting,
            maxLength: 400,
            maxLines: 1,
            style: TextStyle(fontSize: 12.5, color: textColor),
            decoration: InputDecoration(
              isDense: true,
              hintText: s.t('기타 내용을 직접 입력', 'Type other details'),
              helperText: otherEmpty
                  ? s.t(
                      '기타 내용을 입력하면 제출할 수 있습니다.',
                      'Enter details to enable submit.',
                    )
                  : null,
              helperMaxLines: 3,
              counterText: '',
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(10),
              ),
            ),
            onChanged: (value) {
              draft.otherText = value;
              _errors.remove('__mode_b__');
              _touch();
            },
          ),
        ],
        if (error != null) ...[
          const SizedBox(height: 6),
          Text(
            error,
            key: ValueKey('$_prefix-error'),
            style: TextStyle(
              fontSize: 11.5,
              fontWeight: FontWeight.w600,
              color: isDark ? AppColors.rose : AppColors.roseLightText,
            ),
          ),
        ],
        const SizedBox(height: 9),
        Wrap(
          spacing: 6,
          runSpacing: 6,
          children: [
            FilledButton(
              key: ValueKey('$_prefix-approve'),
              style: FilledButton.styleFrom(
                backgroundColor: AppColors.teal,
                foregroundColor: AppColors.darkOnTeal,
                disabledBackgroundColor: AppColors.teal.withValues(alpha: 0.30),
                disabledForegroundColor: AppColors.darkOnTeal.withValues(
                  alpha: 0.55,
                ),
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
              ),
              onPressed: widget.submitting || !ready
                  ? null
                  : _submitApprove,
              child: Text(
                s.t('제출 / 승인', 'Submit / Approve'),
                style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
              ),
            ),
            OutlinedButton(
              key: ValueKey('$_prefix-reject'),
              style: OutlinedButton.styleFrom(
                foregroundColor: isDark
                    ? AppColors.rose
                    : AppColors.roseLightText,
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
              ),
              onPressed: widget.submitting
                  ? null
                  : () => widget.onDecide(decision: 'rejected'),
              child: Text(
                s.t('반려', 'Reject'),
                style: const TextStyle(fontSize: 12),
              ),
            ),
            OutlinedButton(
              key: ValueKey('$_prefix-revise'),
              style: OutlinedButton.styleFrom(
                foregroundColor: isDark
                    ? AppColors.teal
                    : AppColors.lightTeal,
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
              ),
              onPressed: widget.submitting
                  ? null
                  : () {
                      if (widget.onRevise != null) {
                        widget.onRevise!.call();
                      } else {
                        widget.onDecide(decision: 'revised');
                      }
                    },
              child: Text(
                s.t('수정 요청', 'Revise'),
                style: const TextStyle(fontSize: 12),
              ),
            ),
          ],
        ),
        if (!ready && !widget.submitting)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text(
              multi
                  ? s.t(
                      '하나 이상 선택하거나 기타 내용을 입력해 주세요.',
                      'Select at least one option or enter other details.',
                    )
                  : s.t(
                      '선택지를 고르거나 기타 내용을 입력해 주세요.',
                      'Choose an option or enter other details.',
                    ),
              style: TextStyle(fontSize: 10.5, height: 1.3, color: muted),
            ),
          ),
      ],
    );
  }

  Widget _chipLabel(String text, bool selected, bool isDark) {
    return ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 230),
      child: Text(
        text,
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          fontSize: 12,
          height: 1.2,
          fontWeight: selected ? FontWeight.w700 : FontWeight.w600,
          color: selected
              ? AppColors.darkOnTeal
              : (isDark ? AppColors.darkText : AppColors.lightText),
        ),
      ),
    );
  }

  // ---------------------------------------------------------------------------
  // Mode C: structured fields
  // ---------------------------------------------------------------------------

  Widget _buildFieldsMode(AppStrings s, bool isDark) {
    final fields = widget.approval.fields;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        for (var i = 0; i < fields.length; i++) ...[
          if (i > 0) const SizedBox(height: 11),
          _buildField(s, isDark, fields[i], i),
        ],
        const SizedBox(height: 10),
        Wrap(
          spacing: 6,
          runSpacing: 6,
          children: [
            FilledButton(
              key: ValueKey('$_prefix-approve'),
              style: FilledButton.styleFrom(
                backgroundColor: AppColors.teal,
                foregroundColor: AppColors.darkOnTeal,
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
              ),
              onPressed: widget.submitting
                  ? null
                  : () => _submitFieldsDecision('approved'),
              child: Text(
                s.t('제출 / 승인', 'Submit / Approve'),
                style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
              ),
            ),
            OutlinedButton(
              key: ValueKey('$_prefix-reject'),
              style: OutlinedButton.styleFrom(
                foregroundColor: isDark
                    ? AppColors.rose
                    : AppColors.roseLightText,
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
              ),
              onPressed: widget.submitting
                  ? null
                  : () => widget.onDecide(decision: 'rejected'),
              child: Text(
                s.t('반려', 'Reject'),
                style: const TextStyle(fontSize: 12),
              ),
            ),
            OutlinedButton(
              key: ValueKey('$_prefix-revise'),
              style: OutlinedButton.styleFrom(
                foregroundColor: isDark
                    ? AppColors.teal
                    : AppColors.lightTeal,
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
              ),
              onPressed: widget.submitting
                  ? null
                  : () {
                      if (widget.onRevise != null) {
                        widget.onRevise!.call();
                      } else {
                        widget.onDecide(decision: 'revised');
                      }
                    },
              child: Text(
                s.t('수정 요청', 'Revise'),
                style: const TextStyle(fontSize: 12),
              ),
            ),
          ],
        ),
      ],
    );
  }

  Widget _buildField(
    AppStrings s,
    bool isDark,
    ApprovalField field,
    int index,
  ) {
    final draft = widget.draft;
    final type = field.normalizedType;
    final error = _errors[field.id];
    final label = field.label.trim().isEmpty ? field.id : field.label.trim();
    final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;

    Widget labelWidget({bool includeStar = true}) => Wrap(
      spacing: 3,
      runSpacing: 2,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        Text(
          label,
          style: TextStyle(
            fontSize: 12.5,
            height: 1.25,
            fontWeight: FontWeight.w700,
            color: textColor,
          ),
        ),
        if (includeStar && field.required)
          Text(
            '*',
            style: TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w800,
              color: isDark ? AppColors.rose : AppColors.roseLightText,
            ),
          ),
      ],
    );

    Widget descriptionWidget() {
      if (field.description.trim().isEmpty) return const SizedBox.shrink();
      return Padding(
        padding: const EdgeInsets.only(top: 3),
        child: Text(
          field.description.trim(),
          style: TextStyle(fontSize: 11, height: 1.3, color: muted),
        ),
      );
    }

    Widget errorWidget() {
      if (error == null || error.isEmpty) return const SizedBox.shrink();
      return Padding(
        padding: const EdgeInsets.only(top: 4),
        child: Text(
          error,
          key: ValueKey('$_prefix-field-${field.id}-error'),
          style: TextStyle(
            fontSize: 11.5,
            height: 1.3,
            fontWeight: FontWeight.w600,
            color: isDark ? AppColors.rose : AppColors.roseLightText,
          ),
        ),
      );
    }

    List<Widget> body = const [];

    if (type == 'secret') {
      return _buildSecretField(
        s,
        isDark,
        field,
        errorWidget(),
        descriptionWidget(),
      );
    }

    if (type == 'toggle') {
      final value = draft.answers[field.id] is bool
          ? draft.answers[field.id] as bool
          : false;
      return Container(
        key: ValueKey('$_prefix-field-${field.id}'),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      labelWidget(),
                      descriptionWidget(),
                    ],
                  ),
                ),
                Switch(
                  key: ValueKey('$_prefix-field-${field.id}-switch'),
                  value: value,
                  onChanged: widget.submitting
                      ? null
                      : (next) {
                          draft.answers[field.id] = next;
                          _errors.remove(field.id);
                          _touch();
                        },
                ),
              ],
            ),
            errorWidget(),
          ],
        ),
      );
    }

    if (type == 'date' || type == 'time') {
      final value = (draft.answers[field.id]?.toString() ?? '').trim();
      final isDate = type == 'date';
      final buttonKey = ValueKey(
        '$_prefix-field-${field.id}-${isDate ? 'date' : 'time'}-btn',
      );
      body = [
        Wrap(
          spacing: 6,
          runSpacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            OutlinedButton.icon(
              key: buttonKey,
              style: OutlinedButton.styleFrom(
                foregroundColor: isDark
                    ? AppColors.teal
                    : AppColors.lightTeal,
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 8,
                ),
              ),
              onPressed: widget.submitting
                  ? null
                  : () => isDate
                  ? _pickDate(field)
                  : _pickTime(field),
              icon: Icon(
                isDate
                    ? Icons.calendar_today_rounded
                    : Icons.schedule_rounded,
                size: 15,
              ),
              label: Text(
                value.isNotEmpty
                    ? value
                    : (isDate
                          ? s.t('날짜 선택', 'Pick date')
                          : s.t('시간 선택', 'Pick time')),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 12),
              ),
            ),
            if (!field.required && value.isNotEmpty)
              IconButton(
                key: ValueKey('$_prefix-field-${field.id}-clear'),
                tooltip: s.t('지우기', 'Clear'),
                onPressed: widget.submitting
                    ? null
                    : () {
                        draft.answers.remove(field.id);
                        _errors.remove(field.id);
                        _touch();
                      },
                icon: const Icon(Icons.close_rounded, size: 16),
              ),
          ],
        ),
      ];
    } else if (type == 'single_select' || type == 'multi_select') {
      final multi = type == 'multi_select';
      final quotedOtherEnabled = draft.fieldOtherEnabled[field.id] ?? false;
      final options = <Widget>[];
      for (var i = 0; i < field.options.length; i++) {
        final option = field.options[i];
        final selected = multi
            ? _fieldList(field.id).contains(option)
            : (draft.answers[field.id]?.toString() ?? '') == option &&
                  !quotedOtherEnabled;
        final onSelected = widget.submitting
            ? null
            : (bool value) {
                if (multi) {
                  final next = <String>[];
                  final existing = _fieldList(field.id).toSet();
                  if (value) {
                    existing.add(option);
                  } else {
                    existing.remove(option);
                  }
                  for (final item in field.options) {
                    if (existing.contains(item)) next.add(item);
                  }
                  draft.answers[field.id] = next;
                } else if (value) {
                  draft.answers[field.id] = option;
                  draft.fieldOtherEnabled[field.id] = false;
                } else if ((draft.answers[field.id]?.toString() ?? '') ==
                    option) {
                  draft.answers.remove(field.id);
                }
                _errors.remove(field.id);
                _touch();
              };
        options.add(
          multi
              ? FilterChip(
                  key: ValueKey('$_prefix-field-${field.id}-option-$i'),
                  label: _chipLabel(option, selected, isDark),
                  selected: selected,
                  selectedColor: AppColors.teal,
                  checkmarkColor: AppColors.darkOnTeal,
                  onSelected: onSelected,
                )
              : ChoiceChip(
                  key: ValueKey('$_prefix-field-${field.id}-option-$i'),
                  label: _chipLabel(option, selected, isDark),
                  selected: selected,
                  selectedColor: AppColors.teal,
                  onSelected: onSelected,
                ),
        );
      }
      if (field.allowOther) {
        final otherOnSelected = widget.submitting
            ? null
            : (bool value) {
                if (multi) {
                  draft.fieldOtherEnabled[field.id] = value;
                } else {
                  draft.fieldOtherEnabled[field.id] = value;
                  if (value) draft.answers.remove(field.id);
                }
                _errors.remove(field.id);
                _touch();
              };
        final otherLabel = _chipLabel(
          s.t('기타 (직접 입력)', 'Other (type it)'),
          quotedOtherEnabled,
          isDark,
        );
        options.add(
          multi
              ? FilterChip(
                  key: ValueKey(
                    '$_prefix-field-${field.id}-other-chip',
                  ),
                  label: otherLabel,
                  selected: quotedOtherEnabled,
                  selectedColor: AppColors.teal,
                  checkmarkColor: AppColors.darkOnTeal,
                  onSelected: otherOnSelected,
                )
              : ChoiceChip(
                  key: ValueKey(
                    '$_prefix-field-${field.id}-other-chip',
                  ),
                  label: otherLabel,
                  selected: quotedOtherEnabled,
                  selectedColor: AppColors.teal,
                  onSelected: otherOnSelected,
                ),
        );
      }
      body = [
        Wrap(spacing: 6, runSpacing: 6, children: options),
        if (field.allowOther && quotedOtherEnabled) ...[
          const SizedBox(height: 6),
          TextField(
            key: ValueKey('$_prefix-field-${field.id}-other-input'),
            controller: _fieldOtherControllers[field.id],
            enabled: !widget.submitting,
            maxLength: 400,
            maxLines: 1,
            style: TextStyle(fontSize: 12.5, color: textColor),
            decoration: InputDecoration(
              isDense: true,
              hintText: s.t('기타 내용을 직접 입력', 'Type other details'),
              counterText: '',
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(10),
              ),
            ),
          ),
        ],
      ];
    } else if (type == 'number') {
      body = [
        TextField(
          key: ValueKey('$_prefix-field-${field.id}-input'),
          controller: _fieldControllers[field.id],
          enabled: !widget.submitting,
          keyboardType: const TextInputType.numberWithOptions(
            decimal: true,
            signed: true,
          ),
          maxLength: 400,
          style: TextStyle(fontSize: 12.5, color: textColor),
          decoration: InputDecoration(
            isDense: true,
            hintText: field.placeholder.trim().isEmpty
                ? null
                : field.placeholder.trim(),
            counterText: '',
            border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(10),
            ),
          ),
          onChanged: (value) {
            draft.answers[field.id] = value;
            _errors.remove(field.id);
            _touch();
          },
        ),
      ];
    } else if (type == 'textarea') {
      body = [
        TextField(
          key: ValueKey('$_prefix-field-${field.id}-input'),
          controller: _fieldControllers[field.id],
          enabled: !widget.submitting,
          minLines: 2,
          maxLines: 4,
          maxLength: 2000,
          style: TextStyle(fontSize: 12.5, color: textColor),
          decoration: InputDecoration(
            isDense: true,
            hintText: field.placeholder.trim().isEmpty
                ? null
                : field.placeholder.trim(),
            counterText: '',
            border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(10),
            ),
          ),
          onChanged: (value) {
            draft.answers[field.id] = value;
            _errors.remove(field.id);
            _touch();
          },
        ),
      ];
    } else {
      body = [
        TextField(
          key: ValueKey('$_prefix-field-${field.id}-input'),
          controller: _fieldControllers[field.id],
          enabled: !widget.submitting,
          maxLength: 400,
          maxLines: 1,
          style: TextStyle(fontSize: 12.5, color: textColor),
          decoration: InputDecoration(
            isDense: true,
            hintText: field.placeholder.trim().isEmpty
                ? null
                : field.placeholder.trim(),
            counterText: '',
            border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(10),
            ),
          ),
          onChanged: (value) {
            draft.answers[field.id] = value;
            _errors.remove(field.id);
            _touch();
          },
        ),
      ];
    }

    return Container(
      key: ValueKey('$_prefix-field-${field.id}'),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          labelWidget(),
          descriptionWidget(),
          const SizedBox(height: 5),
          ...body,
          errorWidget(),
        ],
      ),
    );
  }

  List<String> _fieldList(String fieldId) {
    final raw = widget.draft.answers[fieldId];
    if (raw is List) {
      return raw.map((e) => e.toString()).toList();
    }
    return const <String>[];
  }

  Future<void> _pickDate(ApprovalField field) async {
    final raw = (widget.draft.answers[field.id]?.toString() ?? '').trim();
    final now = DateTime.now();
    var initial = DateTime.tryParse(raw) ?? DateTime(now.year, now.month, now.day);
    final first = DateTime(2000, 1, 1);
    final last = DateTime(2100, 12, 31);
    if (initial.isBefore(first)) initial = first;
    if (initial.isAfter(last)) initial = last;
    final picked = await showDatePicker(
      context: context,
      initialDate: initial,
      firstDate: first,
      lastDate: last,
    );
    if (picked == null || !mounted) return;
    final formatted =
        '${picked.year.toString().padLeft(4, '0')}-'
        '${picked.month.toString().padLeft(2, '0')}-'
        '${picked.day.toString().padLeft(2, '0')}';
    widget.draft.answers[field.id] = formatted;
    _errors.remove(field.id);
    _touch();
  }

  Future<void> _pickTime(ApprovalField field) async {
    final raw = (widget.draft.answers[field.id]?.toString() ?? '').trim();
    final parts = raw.split(':');
    var initial = TimeOfDay.now();
    if (parts.length == 2) {
      final hour = int.tryParse(parts[0]);
      final minute = int.tryParse(parts[1]);
      if (hour != null && minute != null) {
        initial = TimeOfDay(hour: hour, minute: minute);
      }
    }
    final picked = await showTimePicker(context: context, initialTime: initial);
    if (picked == null || !mounted) return;
    final formatted =
        '${picked.hour.toString().padLeft(2, '0')}:'
        '${picked.minute.toString().padLeft(2, '0')}';
    widget.draft.answers[field.id] = formatted;
    _errors.remove(field.id);
    _touch();
  }

  Future<void> _submitApprove() async {
    if (widget.approval.fields.isNotEmpty) {
      await _submitFieldsDecision('approved');
      return;
    }
    if (!await _ensureVaultAccess()) return;
    final draft = widget.draft;
    final multi = widget.approval.multiSelect;
    final allowOther = widget.approval.allowOther;
    if (multi) {
      final selected = <String>[];
      for (final option in widget.approval.options) {
        if (draft.selectedOptions.contains(option)) selected.add(option);
      }
      final otherText = allowOther && draft.otherEnabled
          ? draft.otherText.trim()
          : '';
      if (selected.isEmpty && otherText.isEmpty) {
        setState(() {
          _errors['__mode_b__'] = widget.strings?.t(
                '하나 이상 선택하거나 기타 내용을 입력해 주세요.',
                'Select at least one option or enter other details.',
              ) ??
              '하나 이상 선택하거나 기타 내용을 입력해 주세요.';
        });
        return;
      }
      await widget.onDecide(
        decision: 'approved',
        selectedOptions: selected.isEmpty ? null : selected,
        otherText: otherText.isEmpty ? null : otherText,
      );
      return;
    }
    if (allowOther && draft.otherEnabled) {
      final otherText = draft.otherText.trim();
      if (otherText.isEmpty) {
        setState(() {
          _errors['__mode_b__'] = '기타 내용을 입력해 주세요.';
        });
        return;
      }
      await widget.onDecide(
        decision: 'approved',
        otherText: otherText,
      );
      return;
    }
    final selectedOption = draft.selectedOption?.trim() ?? '';
    if (selectedOption.isEmpty) {
      setState(() {
        _errors['__mode_b__'] = '선택지를 골라 주세요.';
      });
      return;
    }
    await widget.onDecide(
      decision: 'approved',
      selectedOption: selectedOption,
    );
  }

  Future<void> _submitFieldsDecision(String decision) async {
    final draft = widget.draft;
    final errors = <String, String>{};
    final result = <String, dynamic>{};

    String requiredError(ApprovalField field) =>
        widget.strings?.t('필수 항목입니다.', 'This field is required.') ??
        '필수 항목입니다.';

    for (final field in widget.approval.fields) {
      final type = field.normalizedType;
      switch (type) {
        case 'secret':
          final raw = _secretControllers[field.id]?.text ?? '';
          final value = raw.trim();
          if (field.required && value.isEmpty) {
            errors[field.id] = requiredError(field);
            continue;
          }
          if (value.isNotEmpty) result[field.id] = raw;
        case 'single_select':
          final otherOn = draft.fieldOtherEnabled[field.id] ?? false;
          var value = '';
          if (field.allowOther && otherOn) {
            value = (draft.fieldOtherText[field.id] ?? '').trim();
            if (value.isEmpty) {
              errors[field.id] =
                  widget.strings?.t('기타 내용을 입력해 주세요.', 'Enter other details.') ??
                  '기타 내용을 입력해 주세요.';
              continue;
            }
          } else {
            value = (draft.answers[field.id]?.toString() ?? '').trim();
          }
          if (field.required && value.isEmpty) {
            errors[field.id] = requiredError(field);
            continue;
          }
          if (value.isNotEmpty) result[field.id] = value;
        case 'multi_select':
          final selected = _fieldList(field.id)
              .where((entry) => entry.trim().isNotEmpty)
              .toList();
          final otherOn = draft.fieldOtherEnabled[field.id] ?? false;
          if (field.allowOther && otherOn) {
            final other = (draft.fieldOtherText[field.id] ?? '').trim();
            if (other.isEmpty) {
              errors[field.id] =
                  widget.strings?.t('기타 내용을 입력해 주세요.', 'Enter other details.') ??
                  '기타 내용을 입력해 주세요.';
              continue;
            }
            if (!selected.contains(other)) selected.add(other);
          }
          if (field.required && selected.isEmpty) {
            errors[field.id] = requiredError(field);
            continue;
          }
          if (selected.isNotEmpty) result[field.id] = selected;
        case 'number':
          final raw =
              _fieldControllers[field.id]?.text.trim() ??
              (draft.answers[field.id]?.toString() ?? '').trim();
          if (raw.isEmpty) {
            if (field.required) {
              errors[field.id] = requiredError(field);
            }
            continue;
          }
          final parsed = num.tryParse(raw);
          if (parsed == null || !parsed.isFinite) {
            errors[field.id] =
                widget.strings?.t('숫자를 입력해 주세요.', 'Enter a valid number.') ??
                '숫자를 입력해 주세요.';
            continue;
          }
          if ((field.min != null && parsed < field.min!) ||
              (field.max != null && parsed > field.max!)) {
            errors[field.id] =
                widget.strings?.t(
                  '허용 범위를 벗어났습니다.',
                  'Value is outside the allowed range.',
                ) ??
                '허용 범위를 벗어났습니다.';
            continue;
          }
          result[field.id] = parsed;
        case 'toggle':
          final value = draft.answers[field.id] is bool
              ? draft.answers[field.id] as bool
              : false;
          result[field.id] = value;
        case 'date':
        case 'time':
          final value = (draft.answers[field.id]?.toString() ?? '').trim();
          if (field.required && value.isEmpty) {
            errors[field.id] = requiredError(field);
            continue;
          }
          if (value.isNotEmpty) result[field.id] = value;
        case 'textarea':
        case 'text':
        default:
          final raw =
              _fieldControllers[field.id]?.text ??
              (draft.answers[field.id]?.toString() ?? '');
          final value = raw.trim();
          if (field.required && value.isEmpty) {
            errors[field.id] = requiredError(field);
            continue;
          }
          if (value.isNotEmpty) result[field.id] = value;
      }
    }

    if (errors.isNotEmpty) {
      setState(() {
        _errors
          ..clear()
          ..addAll(errors);
      });
      return;
    }
    if (!await _ensureVaultAccess()) return;
    // Clear transient secret controllers immediately on submit so the value
    // never lingers in widget state after the decision is sent.
    if (widget.approval.hasSecretFields) {
      for (final field in widget.approval.fields) {
        if (field.normalizedType != 'secret') continue;
        _secretControllers[field.id]?.clear();
      }
      if (mounted) setState(() {});
    }
    setState(() => _errors.clear());
    await widget.onDecide(decision: decision, answers: result);
  }
}

class _SecretBadge extends StatelessWidget {
  const _SecretBadge({required this.label, required this.isDark});

  final String label;
  final bool isDark;

  @override
  Widget build(BuildContext context) {
    final fg = isDark ? AppColors.teal : AppColors.lightTeal;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      decoration: BoxDecoration(
        color: AppColors.teal.withValues(alpha: isDark ? 0.16 : 0.12),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: fg.withValues(alpha: 0.35)),
      ),
      child: Text(
        label,
        style: TextStyle(
          fontSize: 10.5,
          fontWeight: FontWeight.w700,
          color: fg,
        ),
      ),
    );
  }
}
