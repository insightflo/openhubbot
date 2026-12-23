part of '../hubbot_settings_sheet.dart';

extension _HubBotSettingsModelsPart on _HubBotSettingsSheetState {
  /// Section 1, 주 모델 (두뇌): provider (subscription AND API-key providers in
  /// one dropdown), model and reasoning effort, editable without hunting
  /// through tabs. A one-line status tells whether the picked provider is
  /// connected and opens its panel in the 제공자 card when it is not.
  Widget _buildPrimaryCard(AppStrings s, ColorScheme cs, bool isDark) {
    // Guardrails: connected-only LLM providers for the primary slot, while
    // preserving any stored/unknown provider id so the dropdown always has
    // a valid selected item.
    var options = _slotProviderOptions('primary', include: _primaryProvider);
    if (options.isEmpty) {
      options = [
        (
          id: _primaryProvider,
          label: _apiProviderSpec(_primaryProvider).displayLabel,
        ),
      ];
    }
    final selected = _safePrimaryProvider(options);
    final connection = _connectionOf(selected, s);
    final connected = connection.status == 'connected';
    final statusColor = connected
        ? (isDark ? AppColors.primaryText : AppColors.lightTeal)
        : AppColors.amberTextFor(isDark ? Brightness.dark : Brightness.light);
    final statusText = connected
        ? (connection.hint.isEmpty
              ? s.t('연결됨', 'Connected')
              : s.t('연결됨 · ${connection.hint}', 'Connected · ${connection.hint}'))
        : (connection.status == 'installed'
              ? s.t('설치됨 · 로그인이 필요합니다', 'Installed · sign-in needed')
              : s.t('연결 안 됨 · 제공자에서 연결하세요', 'Not connected · connect it below'));
    final modelHint = _isApiKeyProvider(selected)
        ? _apiProviderSpec(selected).defaultModel
        : (selected == 'ocx-proxy'
              ? _kOcxProxyDefaultModel
              : _serverDefaultModel(selected));
    final statusBadge = Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
      decoration: BoxDecoration(
        color: connected
            ? AppColors.teal.withValues(alpha: isDark ? 0.18 : 0.12)
            : cs.onSurface.withValues(alpha: 0.06),
        borderRadius: BorderRadius.circular(AppRadius.pill),
        border: Border.all(
          color: connected
              ? (isDark ? AppColors.teal : AppColors.lightTeal)
              : cs.onSurface.withValues(alpha: 0.14),
          width: 0.8,
        ),
      ),
      child: Text(
        connected ? s.t('연결됨', 'Connected') : s.t('미연결', 'Not connected'),
        style: TextStyle(
          fontSize: 10.5,
          fontWeight: FontWeight.w700,
          color: connected
              ? (isDark ? AppColors.primaryText : AppColors.lightTeal)
              : cs.onSurface.withValues(alpha: 0.64),
        ),
      ),
    );
    final manageButton = TextButton(
      key: const ValueKey('hubbot-primary-connect-btn'),
      style: TextButton.styleFrom(
        minimumSize: const Size(48, 48),
        tapTargetSize: MaterialTapTargetSize.padded,
      ),
      onPressed: _busy ? null : _goToProvidersTab,
      child: Text(s.t('제공자 관리', 'Manage')),
    );
    // At large text scales the badge and the Manage button plus the provider
    // column cannot share one line at 360dp, so they move under the status.
    final stackConnectionActions =
        MediaQuery.textScalerOf(context).scale(1) > 1.15 ||
        MediaQuery.sizeOf(context).width < 360;
    return Container(
      key: const ValueKey('hubbot-primary-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: _cardDecoration(cs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _cardTitle(
            s.t('단순·일반 작업용 모델 (기본 모델)', 'Standard model (primary)'),
            cs,
            trailing: s.t('두뇌', 'Brain'),
          ),
          const SizedBox(height: 2),
          Text(
            s.t(
              '구독 또는 API 키 제공자를 고르고 모델과 추론 수준을 정합니다.',
              'Pick a subscription or API-key provider, then the model and reasoning effort.',
            ),
            style: _noteStyle(cs),
          ),
          const SizedBox(height: 10),
          Row(
            key: const ValueKey('hubbot-primary-connection'),
            children: [
              HubBotProviderIcon(
                providerId: selected,
                size: 22,
                color: isDark ? AppColors.primaryText : AppColors.lightTeal,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      options
                          .firstWhere((option) => option.id == selected)
                          .label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    Text(
                      statusText,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w600,
                        height: 1.35,
                        color: statusColor,
                      ),
                    ),
                  ],
                ),
              ),
              if (!stackConnectionActions) ...[
                const SizedBox(width: 6),
                statusBadge,
                manageButton,
              ],
            ],
          ),
          if (stackConnectionActions) ...[
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              runSpacing: 4,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [statusBadge, manageButton],
            ),
          ],
          // 12dp keeps the provider dropdown's floating label from overlapping
          // this status row at 360dp / 1.3x text scale.
          const SizedBox(height: 12),
          // Rebuilt per selection so the field always shows the provider a
          // provider-row tap or the OpenCode preset just picked.
          KeyedSubtree(
            key: ValueKey('hubbot-primary-provider-$selected'),
            child: DropdownButtonFormField<String>(
              key: const ValueKey('hubbot-api-provider-dropdown'),
              initialValue: selected,
              isExpanded: true,
              decoration: InputDecoration(
                labelText: s.t('제공자', 'Provider'),
                isDense: true,
              ),
              items: [
                for (final option in options)
                  DropdownMenuItem<String>(
                    value: option.id,
                    child: Text(option.label, overflow: TextOverflow.ellipsis),
                  ),
              ],
              onChanged: _busy
                  ? null
                  : (value) {
                      if (value == null) return;
                      _selectPrimaryProvider(value);
                    },
            ),
          ),
          const SizedBox(height: 4),
          ModelPickerField(
            fieldKey: const ValueKey('hubbot-model-field'),
            controller: _modelCtrl,
            hubController: _controller,
            providerId: selected,
            slot: 'primary',
            labelText: s.t('모델', 'Model'),
            hintText: modelHint.trim().isEmpty ? 'gpt-5.2' : modelHint,
            enabled: !_busy,
            onChanged: (_) => _setSheetState(() {
              _markModelsDirty();
              _primaryModelDirty = true;
            }),
            onModelsLoaded: (providerId, models) =>
                _rememberPickerModels('primary', providerId, models),
          ),
          const SizedBox(height: 12),
          _buildReasoningSection(s, cs, isDark),
          if (_showOpenCodeGuide &&
              _expandedProvider != _kOpenCodeProviderId) ...[
            const SizedBox(height: 10),
            _buildOpenCodeGuideCard(s, cs),
          ],
        ],
      ),
    );
  }
  /// Resolves a frontier effort against the current provider + model levels.
  /// Keeps any supported canonical pick; otherwise defaults to `high` when
  /// supported and `auto` otherwise (never `''`, which Rust treats as high).
  String _normalizedFrontierEffort(String raw) {
    final value = raw.trim().toLowerCase();
    final levels = _reasoningLevelsForSlot(
      'frontier',
      _frontierProvider,
      _frontierModelCtrl.text.trim(),
    );
    if (levels.contains(value)) return value;
    if (levels.contains('high')) return 'high';
    if (levels.contains('auto')) return 'auto';
    return levels.isNotEmpty ? levels.first : 'auto';
  }

  /// Shared per-model reasoning resolver used by BOTH Fast (primary) and
  /// Frontier: exact fetched model `reasoning_levels` wins, then the hub's
  /// `reasoning_capabilities.levelsFor(...)` fallback. Always canonical.
  List<String> _reasoningLevelsForSlot(
    String slot,
    String providerId,
    String model,
  ) {
    final normalizedProvider = providerId.trim();
    final normalizedModel = model.trim();
    if (normalizedProvider.isNotEmpty && normalizedModel.isNotEmpty) {
      final models = _fetchedModelsForSlot(slot, normalizedProvider);
      if (models != null) {
        HubBotProviderModelOption? match;
        for (final option in models) {
          if (option.id.trim() == normalizedModel) {
            match = option;
            break;
          }
        }
        if (match == null) {
          final lower = normalizedModel.toLowerCase();
          for (final option in models) {
            if (option.id.trim().toLowerCase() == lower) {
              match = option;
              break;
            }
          }
        }
        final dynamicLevels = match?.reasoningLevels;
        if (dynamicLevels != null && dynamicLevels.isNotEmpty) {
          final canonical = <String>[];
          for (final raw in dynamicLevels) {
            final level = raw.trim().toLowerCase();
            if (kHubBotReasoningLevels.contains(level) &&
                !canonical.contains(level)) {
              canonical.add(level);
            }
          }
          if (canonical.isNotEmpty) return List.unmodifiable(canonical);
        }
      }
    }
    return _controller.hubBotConfig.reasoningCapabilities.levelsFor(
      normalizedProvider,
      model: normalizedModel,
    );
  }

  List<HubBotProviderModelOption>? _fetchedModelsForSlot(
    String slot,
    String providerId,
  ) {
    final byProvider = _fetchedModelsBySlot[slot];
    if (byProvider == null) return null;
    final exact = byProvider[providerId];
    if (exact != null) return exact;
    final lower = providerId.toLowerCase();
    for (final entry in byProvider.entries) {
      if (entry.key.toLowerCase() == lower) return entry.value;
    }
    final displayKey = hubBotProviderDisplayKey(providerId);
    for (final entry in byProvider.entries) {
      if (hubBotProviderDisplayKey(entry.key) == displayKey) {
        return entry.value;
      }
    }
    return null;
  }

  /// Stores a picker's fetched model list (with additive `reasoning_levels`)
  /// and recomputes the frontier effort against the newly available levels.
  void _rememberPickerModels(
    String slot,
    String providerId,
    List<HubBotProviderModelOption> models,
  ) {
    final slotKey = slot.trim();
    if (slotKey.isEmpty) return;
    final byProvider = _fetchedModelsBySlot.putIfAbsent(
      slotKey,
      () => <String, List<HubBotProviderModelOption>>{},
    );
    byProvider[providerId.trim()] = models;
    if (!mounted) return;
    _setSheetState(() {
      if (slotKey == 'frontier') {
        _frontierReasoningEffort = _normalizedFrontierEffort(
          _frontierReasoningEffort,
        );
      }
    });
  }

  /// Frontier slot fragment of the save body. Credentials live in the
  /// provider tab; only provider/model/effort and credential mode ship.
  Map<String, dynamic> _frontierUpdateBody() {
    final cfg = _controller.hubBotConfig;
    final provider = _frontierProvider;
    final previous = cfg.frontierProvider.trim().isEmpty
        ? 'none'
        : cfg.frontierProvider.trim();
    final providerChanged = provider != previous;
    return cfg.toFrontierUpdateJson(
      provider: provider,
      model: _frontierModelCtrl.text,
      credentialMode: providerChanged ? 'inherit' : cfg.frontierCredentialMode,
      reasoningEffort: _normalizedFrontierEffort(_frontierReasoningEffort),
    );
  }

  void _selectFrontierProvider(String id) {
    if (id == _frontierProvider) return;
    final cfg = _controller.hubBotConfig;
    _setSheetState(() {
      _frontierProvider = id;
      _modelsDirty = true;
      // Returning to the saved provider restores its saved values; any other
      // pick starts blank and shows the provider defaults as hints.
      final saved = cfg.frontierProvider.trim() == id;
      _frontierModelCtrl.text = saved ? cfg.frontierModel : '';
      _frontierReasoningEffort = _normalizedFrontierEffort(
        _frontierReasoningEffort,
      );
    });
  }

  /// Section 1.5, 심화 모델 (자동 승격): an optional frontier model that
  /// complex planning / verification turns escalate to while the decision
  /// model is on. `사용 안 함` keeps the card to one dropdown.
  Widget _buildFrontierCard(AppStrings s, ColorScheme cs, bool isDark) {
    final options = <({String id, String label})>[
      (id: 'none', label: s.t('사용 안 함', 'Off')),
      ..._slotProviderOptions(
        'frontier',
        include: _frontierProvider == 'none' ? null : _frontierProvider,
      ),
    ];
    // A provider saved from another client that this catalog lacks still
    // renders, so the dropdown never asserts on a missing value.
    if (!options.any((option) => option.id == _frontierProvider)) {
      options.add((id: _frontierProvider, label: _frontierProvider));
    }
    final selected = _frontierProvider;
    final active = selected != 'none';
    final providerLabel = options
        .firstWhere((option) => option.id == selected)
        .label;
    final model = _frontierModelCtrl.text.trim();
    final badgeText = active
        ? (model.isEmpty ? providerLabel : '$providerLabel · $model')
        : s.t('비활성', 'Off');
    final accent = isDark ? AppColors.teal : AppColors.lightTeal;
    final labelAccent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    final spec = active && _isApiKeyProvider(selected)
        ? _apiProviderSpec(selected)
        : null;
    final modelHint = spec != null
        ? spec.defaultModel
        : (selected == 'ocx-proxy'
              ? _kOcxProxyDefaultModel
              : _serverDefaultModel(selected));
    final credentialOwn =
        _controller.hubBotConfig.frontierCredentialMode == 'own';
    final frontierLevels = active
        ? _reasoningLevelsForSlot(
            'frontier',
            selected,
            _frontierModelCtrl.text.trim(),
          )
        : const <String>[];
    return Container(
      key: const ValueKey('hubbot-frontier-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: _cardDecoration(cs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                s.t('심화 모델 (자동 승격)', 'Frontier Model (Auto-Escalate)'),
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w700,
                  height: 1.25,
                ),
              ),
              ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 220),
                child: Container(
                  key: const ValueKey('hubbot-frontier-badge'),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 2,
                  ),
                  decoration: BoxDecoration(
                    color: active
                        ? AppColors.teal.withValues(alpha: isDark ? 0.18 : 0.12)
                        : null,
                    borderRadius: BorderRadius.circular(AppRadius.pill),
                    border: Border.all(
                      color: active
                          ? accent
                          : cs.onSurface.withValues(alpha: 0.14),
                      width: 0.8,
                    ),
                  ),
                  child: Text(
                    badgeText,
                    key: const ValueKey('hubbot-frontier-badge-text'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.w700,
                      color: active
                          ? labelAccent
                          : cs.onSurface.withValues(alpha: 0.70),
                    ),
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 2),
          Text(
            s.t(
              '평소 대화는 주 모델이 답합니다. 판단 모델이 켜져 있으면 복잡한 계획·검증은 이 모델로 자동 승격되고 방마다 5분간 유지됩니다.',
              'Everyday chat stays on the primary model. With the Decision Model on, complex planning and verification escalate here and stay for 5 minutes per room.',
            ),
            key: const ValueKey('hubbot-frontier-helper'),
            style: _noteStyle(cs),
          ),
          const SizedBox(height: 10),
          KeyedSubtree(
            key: ValueKey('hubbot-frontier-provider-$selected'),
            child: DropdownButtonFormField<String>(
              key: const ValueKey('hubbot-frontier-provider-dropdown'),
              initialValue: selected,
              isExpanded: true,
              decoration: InputDecoration(
                labelText: s.t('심화 모델 제공자', 'Frontier provider'),
                isDense: true,
              ),
              items: [
                for (final option in options)
                  DropdownMenuItem<String>(
                    value: option.id,
                    child: Text(option.label, overflow: TextOverflow.ellipsis),
                  ),
              ],
              onChanged: _busy
                  ? null
                  : (value) {
                      if (value == null) return;
                      _selectFrontierProvider(value);
                    },
            ),
          ),
          if (active) ...[
            const SizedBox(height: 8),
            ModelPickerField(
              fieldKey: const ValueKey('hubbot-frontier-model-field'),
              controller: _frontierModelCtrl,
              hubController: _controller,
              providerId: selected,
              slot: 'frontier',
              labelText: s.t('모델', 'Model'),
              hintText: modelHint.trim().isEmpty
                  ? s.t('모델 이름 입력', 'Enter a model name')
                  : modelHint,
              enabled: !_busy,
              onChanged: (_) => _setSheetState(() {
                _markModelsDirty();
                _frontierReasoningEffort = _normalizedFrontierEffort(
                  _frontierReasoningEffort,
                );
              }),
              onModelsLoaded: (providerId, models) =>
                  _rememberPickerModels('frontier', providerId, models),
            ),
            const SizedBox(height: 4),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text(
                  s.t(
                    '제공자 탭에 저장된 인증·주소를 자동 사용합니다.',
                    'Uses the credential and endpoint saved in the provider tab.',
                  ),
                  key: const ValueKey('hubbot-frontier-vault-helper'),
                  style: _noteStyle(cs),
                ),
                if (credentialOwn)
                  Text(
                    s.t('개별 인증 유지 중', 'Separate credential kept'),
                    key: const ValueKey('hubbot-frontier-credential-own-badge'),
                    style: TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w600,
                      color: cs.onSurface.withValues(alpha: 0.72),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 10),
            Text(
              s.t('추론 수준', 'Reasoning effort'),
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                letterSpacing: -0.1,
                color: cs.onSurface.withValues(alpha: 0.78),
              ),
            ),
            const SizedBox(height: 6),
            Wrap(
              key: const ValueKey('hubbot-frontier-reasoning-selector'),
              spacing: 6,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                for (final level in frontierLevels)
                  ChoiceChip(
                    key: ValueKey('hubbot-frontier-reasoning-chip-$level'),
                    label: Text(
                      _reasoningLevelLabel(level, s),
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: _frontierReasoningEffort == level
                            ? FontWeight.w700
                            : FontWeight.w600,
                        color: _frontierReasoningEffort == level
                            ? labelAccent
                            : null,
                      ),
                    ),
                    selected: _frontierReasoningEffort == level,
                    selectedColor: AppColors.teal.withValues(
                      alpha: isDark ? 0.18 : 0.12,
                    ),
                    side: BorderSide(
                      color: _frontierReasoningEffort == level
                          ? accent
                          : cs.onSurface.withValues(alpha: 0.14),
                      width: _frontierReasoningEffort == level ? 1.2 : 0.8,
                    ),
                    showCheckmark: false,
                    materialTapTargetSize: MaterialTapTargetSize.padded,
                    onSelected: _busy
                        ? null
                        : (_) => _setSheetState(() {
                            _frontierReasoningEffort = level;
                            _markModelsDirty();
                          }),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }
  /// Reasoning levels the currently selected main LLM provider + model
  /// support, resolved from the hub's `reasoning_capabilities`. Older hubs
  /// omit the block; the model layer then falls back to the clean client map
  /// ([kFallbackHubBotReasoningLevels] + model-prefix refinements).
  List<String> get _supportedReasoningLevels =>
      _reasoningLevelsForSlot(
        'primary',
        _primaryProvider,
        _modelCtrl.text.trim(),
      );

  /// Selected level as it is safe to persist: an unsupported pick snaps to
  /// the `auto` fallback instead of shipping a value the model rejects.
  String get _reasoningEffortForSave {
    final levels = _supportedReasoningLevels;
    return levels.contains(_reasoningEffort) ? _reasoningEffort : 'auto';
  }

  String _reasoningLevelLabel(String level, AppStrings s) => switch (level) {
    'auto' => s.t('자동', 'Auto'),
    'off' => s.t('끄기', 'Off'),
    'minimal' => s.t('최소', 'Minimal'),
    'low' => s.t('낮음', 'Low'),
    'medium' => s.t('보통', 'Medium'),
    'high' => s.t('높음', 'High'),
    'xhigh' => s.t('최고', 'Highest'),
    'max' => s.t('최대', 'Max'),
    _ => level,
  };

  /// 추론 수준 row inside the 주 모델 card.
  ///
  /// Renders a [Wrap] of [ChoiceChip]s for ONLY the levels the current
  /// provider + model supports, teal selected styling, 48dp tap targets, and
  /// a crisp one-line note when the stored level is unsupported. Everything
  /// wraps so the row never overflows at `360x640` with `1.3x` text scale.
  Widget _buildReasoningSection(AppStrings s, ColorScheme cs, bool isDark) {
    final levels = _supportedReasoningLevels;
    // Brand accent for the chip border/fill; the selected LABEL uses a
    // tone that meets WCAG AA >= 4.5:1 on the teal-tinted chip background
    // in both themes (bright mint ink on dark, deep teal on light).
    final accent = isDark ? AppColors.teal : AppColors.lightTeal;
    final labelAccent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    final selectedSupported = levels.contains(_reasoningEffort);
    return Column(
      key: const ValueKey('hubbot-reasoning-card'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          s.t('추론 수준', 'Reasoning effort'),
          style: TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w700,
            letterSpacing: -0.1,
            color: cs.onSurface.withValues(alpha: 0.78),
          ),
        ),
        const SizedBox(height: 2),
        Text(
          s.t(
            '현재 모델이 지원하는 수준만 표시됩니다.',
            'Only levels the current model supports are shown.',
          ),
          style: _noteStyle(cs),
        ),
        const SizedBox(height: 6),
        Wrap(
          key: const ValueKey('hubbot-reasoning-level-selector'),
          spacing: 6,
          runSpacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            for (final level in levels)
              ChoiceChip(
                key: ValueKey('hubbot-reasoning-chip-$level'),
                label: Text(
                  _reasoningLevelLabel(level, s),
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: _reasoningEffort == level
                        ? FontWeight.w700
                        : FontWeight.w600,
                    color: _reasoningEffort == level ? labelAccent : null,
                  ),
                ),
                selected: _reasoningEffort == level,
                selectedColor: isDark
                    ? AppColors.teal.withValues(alpha: 0.18)
                    : AppColors.teal.withValues(alpha: 0.12),
                side: BorderSide(
                  color: _reasoningEffort == level
                      ? accent
                      : cs.onSurface.withValues(alpha: 0.14),
                  width: _reasoningEffort == level ? 1.2 : 0.8,
                ),
                showCheckmark: false,
                // 48dp accessible tap target, matching the sibling chip
                // rows (standard density keeps the full 48dp height).
                materialTapTargetSize: MaterialTapTargetSize.padded,
                onSelected: _busy
                    ? null
                    : (_) => _setSheetState(() {
                        _reasoningEffort = level;
                        _markModelsDirty();
                      }),
              ),
          ],
        ),
        if (!selectedSupported) ...[
          const SizedBox(height: 6),
          Text(
            key: const ValueKey('hubbot-reasoning-note'),
            s.t(
              '이 모델은 선택한 수준을 지원하지 않습니다. 저장 시 자동으로 조정됩니다.',
              'This model does not support the selected level. It snaps to Auto on save.',
            ),
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 11,
              height: 1.35,
              color: cs.onSurface.withValues(alpha: 0.68),
            ),
          ),
        ],
      ],
    );
  }
  /// Section 2, 백업 모델 (`자동 · N`): the ordered `fallback_models` chain.
  ///
  /// Each row shows its 1-based index, model and provider plus Material
  /// [IconButton]s (with tooltips) to move it up / down or delete it. 백업
  /// 모델 추가 (and the OpenCode free quick add) opens a compact inline
  /// editor. Everything wraps or ellipsizes so the card never overflows at
  /// `360x640` with `1.3x` text scale.
  Widget _buildFallbackCard(
    AppStrings s,
    ColorScheme cs,
    BuildContext context,
  ) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final entries = _fallbackEntries;
    final canAdd = entries.length < kHubBotMaxFallbackModels;
    final hasOpenCode = entries.any(
      (entry) => entry.provider.trim() == _kOpenCodeProviderId,
    );
    return Container(
      key: const ValueKey('hubbot-fallback-card'),
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: _cardDecoration(cs),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _cardTitle(
            s.t('백업 모델', 'Backup models'),
            cs,
            trailing: s.t('자동 · ${entries.length}', 'Auto · ${entries.length}'),
            trailingKey: const ValueKey('hubbot-fallback-count'),
          ),
          const SizedBox(height: 2),
          Text(
            s.t(
              '주 모델이 실패하면 1번부터 차례로 자동 전환합니다.',
              'When the primary model fails, HubBot tries these in order from 1.',
            ),
            style: _noteStyle(cs),
          ),
          const SizedBox(height: 4),
          if (entries.isEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                s.t(
                  '백업 모델이 없습니다. 추가하면 장애 때도 답을 이어 갑니다.',
                  'No backup model yet. Add one to keep replying during outages.',
                ),
                key: const ValueKey('hubbot-fallback-empty'),
                style: _noteStyle(cs),
              ),
            ),
          for (var i = 0; i < entries.length; i++)
            _buildFallbackRow(i, entries[i], s, cs, isDark),
          if (_fallbackEditorIndex != null) ...[
            const SizedBox(height: 8),
            _buildFallbackEditor(s, cs, isDark),
          ] else if (canAdd) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                OutlinedButton.icon(
                  key: const ValueKey('hubbot-fallback-add-btn'),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                  ),
                  onPressed: _busy ? null : () => _openFallbackEditor(-1),
                  icon: const Icon(Icons.add_rounded, size: 17),
                  label: Text(s.t('백업 모델 추가', 'Add backup model')),
                ),
                if (!hasOpenCode)
                  TextButton.icon(
                    key: const ValueKey('hubbot-fallback-add-opencode'),
                    style: TextButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    onPressed: _busy ? null : _addOpenCodeBackup,
                    icon: const Icon(Icons.bolt_rounded, size: 17),
                    label: Text(s.t('OpenCode 무료', 'OpenCode free')),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  /// One ordered backup row: tabular index badge, tappable model / provider
  /// summary (opens the editor) and move up / move down / delete buttons.
  Widget _buildFallbackRow(
    int index,
    HubBotFallbackEntry entry,
    AppStrings s,
    ColorScheme cs,
    bool isDark,
  ) {
    final accent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    final preset = _fallbackProviderSpec(entry.provider);
    final model = entry.model.trim();
    final detail = <String>[
      s.t(preset.labelKo, preset.labelEn),
      if (entry.apiKey.trim().isNotEmpty)
        s.t('새 키 입력됨', 'new key')
      else if (entry.keySaved && !entry.clearApiKey)
        s.t('키 저장됨', 'key saved'),
    ].join(' · ');
    return Padding(
      key: ValueKey('hubbot-fallback-row-$index'),
      padding: const EdgeInsets.only(top: 4),
      child: Row(
        children: [
          Container(
            width: 24,
            height: 24,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: AppColors.teal.withValues(alpha: isDark ? 0.18 : 0.12),
              shape: BoxShape.circle,
            ),
            child: Text(
              '${index + 1}',
              key: ValueKey('hubbot-fallback-index-$index'),
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                color: accent,
                fontFeatures: const [FontFeature.tabularFigures()],
              ),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: InkWell(
              key: ValueKey('hubbot-fallback-edit-$index'),
              borderRadius: BorderRadius.circular(AppRadius.sm),
              onTap: _busy ? null : () => _openFallbackEditor(index),
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 48),
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.center,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      model.isEmpty ? s.t('기본 모델', 'Default model') : model,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                        height: 1.25,
                      ),
                    ),
                    Text(
                      detail,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 11,
                        color: cs.onSurface.withValues(alpha: 0.62),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
          _fallbackIconButton(
            key: ValueKey('hubbot-fallback-up-$index'),
            tooltip: s.t('위로 이동', 'Move up'),
            icon: Icons.arrow_upward_rounded,
            onPressed: index == 0 ? null : () => _moveFallback(index, -1),
          ),
          _fallbackIconButton(
            key: ValueKey('hubbot-fallback-down-$index'),
            tooltip: s.t('아래로 이동', 'Move down'),
            icon: Icons.arrow_downward_rounded,
            onPressed: index == _fallbackEntries.length - 1
                ? null
                : () => _moveFallback(index, 1),
          ),
          _fallbackIconButton(
            key: ValueKey('hubbot-fallback-delete-$index'),
            tooltip: s.t('삭제', 'Delete'),
            icon: Icons.delete_outline_rounded,
            onPressed: () => _removeFallback(index),
          ),
        ],
      ),
    );
  }

  /// Compact icon-only action; the tooltip doubles as the Semantics label.
  Widget _fallbackIconButton({
    required Key key,
    required String tooltip,
    required IconData icon,
    required VoidCallback? onPressed,
  }) {
    return IconButton(
      key: key,
      tooltip: tooltip,
      constraints: const BoxConstraints(minWidth: 44, minHeight: 48),
      padding: EdgeInsets.zero,
      iconSize: 20,
      onPressed: _busy ? null : onPressed,
      icon: Icon(icon),
    );
  }

  /// Inline add / edit form for one backup entry: provider chips, model,
  /// optional base URL and (for keyed providers) a write-only API key with
  /// the saved / not-saved badge and a clear option once a key is stored.
  Widget _buildFallbackEditor(AppStrings s, ColorScheme cs, bool isDark) {
    final index = _fallbackEditorIndex ?? -1;
    final previous = index >= 0 && index < _fallbackEntries.length
        ? _fallbackEntries[index]
        : null;
    // Same pair as the reasoning chips: bright mint chip border on dark,
    // deep teal on light; the selected LABEL keeps a >= 4.5:1 ink on the
    // teal tinted chip background in both themes.
    final accent = isDark ? AppColors.teal : AppColors.lightTeal;
    final labelAccent = isDark ? AppColors.primaryText : AppColors.lightTeal;
    final preset = _fallbackProviderSpec(_fallbackEditorProvider);
    final connected = _slotProviderOptions(
      'fallback',
      include: _fallbackEditorProvider,
    );
    final chips = <_HubBotFallbackProvider>[
      for (final option in connected)
        if (_isApiKeyProvider(option.id) ||
            option.id == 'opencode' ||
            option.id == _fallbackEditorProvider)
          _fallbackProviderSpec(option.id),
      if (!connected.any((option) => option.id == preset.id)) preset,
    ];
    final credentialOwn = previous?.credentialMode == 'own';
    return Container(
      key: _fallbackEditorKey,
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: cs.onSurface.withValues(alpha: 0.04),
        // Concentric: wraps AppRadius.sm inputs/chips at a 10dp inset.
        borderRadius: BorderRadius.circular(
          AppRadius.concentric(AppRadius.sm, padding: 10),
        ),
        border: Border.all(color: cs.onSurface.withValues(alpha: 0.12)),
      ),
      child: Column(
        key: const ValueKey('hubbot-fallback-editor'),
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            previous == null
                ? s.t('새 백업 모델', 'New backup model')
                : s.t('백업 모델 ${index + 1} 편집', 'Edit backup model ${index + 1}'),
            style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 8),
          Wrap(
            key: const ValueKey('hubbot-fallback-provider-selector'),
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
            for (final entry in chips)
              ChoiceChip(
                key: ValueKey('hubbot-fallback-chip-${entry.id}'),
                label: Text(
                  s.t(entry.labelKo, entry.labelEn),
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: _fallbackEditorProvider == entry.id
                        ? FontWeight.w700
                        : FontWeight.w600,
                    color: _fallbackEditorProvider == entry.id ? labelAccent : null,
                  ),
                ),
                selected: _fallbackEditorProvider == entry.id,
                selectedColor: isDark
                    ? AppColors.teal.withValues(alpha: 0.18)
                    : AppColors.teal.withValues(alpha: 0.12),
                side: BorderSide(
                  color: _fallbackEditorProvider == entry.id
                      ? accent
                      : cs.onSurface.withValues(alpha: 0.14),
                  width: _fallbackEditorProvider == entry.id ? 1.2 : 0.8,
                ),
                showCheckmark: false,
                // 48dp accessible tap target, matching the sibling chip
                // rows (standard density keeps the full 48dp height).
                materialTapTargetSize: MaterialTapTargetSize.padded,
                onSelected: _busy
                    ? null
                    : (_) => _selectFallbackProvider(entry),
              ),
            ],
          ),
          const SizedBox(height: 8),
          ModelPickerField(
            fieldKey: const ValueKey('hubbot-fallback-model-input'),
            controller: _fallbackModelCtrl,
            hubController: _controller,
            providerId: _fallbackEditorProvider,
            slot: 'fallback',
            labelText: s.t('모델', 'Model'),
            hintText: preset.model.trim().isEmpty
                ? s.t('모델 이름 입력', 'Enter a model name')
                : preset.model,
            enabled: !_busy,
          ),
          const SizedBox(height: 4),
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                s.t(
                  '제공자 탭에 저장된 인증·주소를 자동 사용합니다.',
                  'Uses the credential and endpoint saved in the provider tab.',
                ),
                key: const ValueKey('hubbot-fallback-vault-helper'),
                style: _noteStyle(cs),
              ),
              if (credentialOwn)
                Text(
                  s.t('개별 인증 유지 중', 'Separate credential kept'),
                  key: const ValueKey('hubbot-fallback-credential-own-badge'),
                  style: TextStyle(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w600,
                    color: cs.onSurface.withValues(alpha: 0.72),
                  ),
                ),
            ],
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            alignment: WrapAlignment.end,
            children: [
              TextButton(
                key: const ValueKey('hubbot-fallback-editor-cancel'),
                style: TextButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: _busy ? null : () => _setSheetState(_resetFallbackEditor),
                child: Text(s.t('취소', 'Cancel')),
              ),
              FilledButton(
                key: const ValueKey('hubbot-fallback-editor-apply'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                onPressed: _busy ? null : () => _commitFallbackEditor(),
                child: Text(
                  previous == null ? s.t('추가', 'Add') : s.t('적용', 'Apply'),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  /// Preset for a backup provider id. Ids outside [_kFallbackProviders] (for
  /// example a chain saved from the web dashboard) borrow the API catalog
  /// label and defaults, so they still render and edit cleanly.
  _HubBotFallbackProvider _fallbackProviderSpec(String id) {
    final wanted = id.trim();
    for (final entry in _kFallbackProviders) {
      if (entry.id == wanted) return entry;
    }
    final api = _apiProviderSpec(wanted);
    return (
      id: wanted,
      labelKo: api.displayLabel,
      labelEn: api.displayLabel,
      model: api.defaultModel,
      baseUrl: api.baseUrl,
      needsKey: true,
    );
  }

  /// Opens the inline editor: `-1` adds a new entry (OpenCode preset),
  /// otherwise edits the entry at [index]. The editor scrolls into view.
  void _openFallbackEditor(int index) {
    final editing = index >= 0 && index < _fallbackEntries.length
        ? _fallbackEntries[index]
        : null;
    final provider = editing?.provider.trim() ?? _kOpenCodeProviderId;
    final preset = _fallbackProviderSpec(provider);
    _setSheetState(() {
      _fallbackEditorIndex = editing == null ? -1 : index;
      _fallbackEditorProvider = provider;
      _fallbackModelCtrl.text = editing?.model ?? preset.model;
    });
    _revealAfterFrame(_fallbackEditorKey);
  }

  /// Closes the editor and clears its fields. Plain mutation: callers wrap it
  /// in `setState` (or run it inside [_applyConfig]).
  void _resetFallbackEditor() {
    _fallbackEditorIndex = null;
    _fallbackEditorProvider = _kOpenCodeProviderId;
    _fallbackModelCtrl.clear();
  }

  /// Applies a provider chip pick in the editor and swaps in that provider's
  /// default model / base URL, since the previous values belonged to another
  /// provider.
  void _selectFallbackProvider(_HubBotFallbackProvider entry) {
    if (_fallbackEditorProvider == entry.id) return;
    _setSheetState(() {
      _fallbackEditorProvider = entry.id;
      _fallbackModelCtrl.text = entry.model;
    });
  }

  /// Applies the open editor to the chain (no-op `true` when closed). A
  /// blank model falls back to the provider preset; with neither the hub
  /// would drop the entry, so the editor stays open with a hint and this
  /// returns `false`.
  bool _commitFallbackEditor() {
    final index = _fallbackEditorIndex;
    if (index == null) return true;
    final s = AppStrings.of(context, _controller);
    final preset = _fallbackProviderSpec(_fallbackEditorProvider);
    final typedModel = _fallbackModelCtrl.text.trim();
    final model = typedModel.isEmpty ? preset.model.trim() : typedModel;
    if (model.isEmpty) {
      _setFeedback(
        s.t('백업 모델 이름을 입력해 주세요.', 'Enter a backup model name.'),
        isError: true,
      );
      return false;
    }
    final previous = index >= 0 && index < _fallbackEntries.length
        ? _fallbackEntries[index]
        : null;
    final sameProvider =
        previous != null && previous.provider.trim() == preset.id;
    final entry = HubBotFallbackEntry(
      provider: preset.id,
      model: model,
      baseUrl: sameProvider ? previous.baseUrl : '',
      hasApiKey: sameProvider && previous.hasApiKey,
      apiKeyHint: sameProvider ? previous.apiKeyHint : '',
      // New/changed providers inherit the provider tab credential; an
      // existing entry keeps the server's credential mode on unrelated saves.
      credentialMode: sameProvider ? previous.credentialMode : 'inherit',
    );
    _setSheetState(() {
      final next = List<HubBotFallbackEntry>.of(_fallbackEntries);
      if (previous == null) {
        next.add(entry);
      } else {
        next[index] = entry;
      }
      _fallbackEntries = next;
      
      _resetFallbackEditor();
    });
    return true;
  }

  void _moveFallback(int index, int delta) {
    final target = index + delta;
    if (target < 0 || target >= _fallbackEntries.length) return;
    _setSheetState(() {
      final next = List<HubBotFallbackEntry>.of(_fallbackEntries);
      next.insert(target, next.removeAt(index));
      _fallbackEntries = next;
      
      _resetFallbackEditor();
    });
  }

  void _removeFallback(int index) {
    if (index < 0 || index >= _fallbackEntries.length) return;
    _setSheetState(() {
      _fallbackEntries = List<HubBotFallbackEntry>.of(_fallbackEntries)
        ..removeAt(index);
      
      _resetFallbackEditor();
    });
  }

  /// Quick add: appends the keyless OpenCode free preset to the chain.
  void _addOpenCodeBackup() {
    if (_fallbackEntries.length >= kHubBotMaxFallbackModels) return;
    final preset = _fallbackProviderSpec(_kOpenCodeProviderId);
    _setSheetState(() {
      _fallbackEntries = <HubBotFallbackEntry>[
        ..._fallbackEntries,
        HubBotFallbackEntry(
          provider: preset.id,
          model: preset.model,
          credentialMode: 'inherit',
        ),
      ];
      _markModelsDirty();
      
    });
  }
}
